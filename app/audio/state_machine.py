"""Interaction state machine with strict interruption, poetic TTS pacing, chimes, and dialogue logs."""

from __future__ import annotations

import asyncio
import inspect
import logging
import random
import re
import secrets
import shutil
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Awaitable, Callable

import numpy as np

from app.ai.agent_tools import fetch_weather, run_opencode_task, web_search
from app.ai.asr import SenseVoiceASR, save_pcm_to_wav
from app.ai.fast_router import (
    IMMEDIATE_CONTROL_KINDS,
    FastAction,
    action_priority,
    is_playback_question_or_meta,
    route_fast_path,
)
from app.ai.llm import (
    LMStudioClient,
    is_drop_marker,
    strip_thinking_tags,
    trim_to_toddler_sentences,
)
from app.ai.speaker_age import (
    SpeakerProfile,
    classify_speaker,
    default_role_for_kind,
    estimate_median_f0_hz,
    identify_speaker,
    normalize_speaker_role,
)
from app.ai.time_context import format_now_for_prompt
from app.ai.tts.base import TTSEngine
from app.ai.voiceprint import VoiceprintEngine
from app.audio.chimes import apply_cosine_fades, generate_cue
from app.audio.echo_gate import looks_like_self_echo
from app.audio.media_playback import MediaPlaybackService
from app.audio.player import AudioPlayer, _resample_linear
from app.audio.work_queue import (
    PRIORITY_CONTROL,
    PRIORITY_DIALOGUE,
    PRIORITY_NOTIFICATION,
    BackgroundTaskRecord,
    PriorityTurnGate,
    WorkingMemory,
)
from app.config import AppConfig
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary
from app.media.lyrics import fetch_best_lyrics
from app.media.pinyin_utils import clean_text
from app.media.sfx import SfxLibrary
from app.reminders.service import ReminderService

logger = logging.getLogger(__name__)

# Single-character breath/echo filler sounds that should be silently ignored by hands-free ASR
_FILLER_NOISE_SET = {"嗯", "啊", "呃", "哦", "唔", "唉", "额", "呵", "哼", "嘿", "喂"}

# Meaningless-input gate (applied after ASR and before any LLM call)
_REPEAT_DEDUPE_WINDOW_SEC = 8.0
_REPEAT_SIMILARITY_THRESHOLD = 0.85
_MEANINGLESS_FILLER_CHARS = set(
    "嗯啊呃哦唔唉额呵哼嘿喂呀哇哈哟呦噢喔耶咿呜啦嘛呢吧呐咯嘞嗷诶欸咦嘻"
)
_MEANINGLESS_ONO_RE = re.compile(r"^(?:哈|嘿|呵|嘻|呜|嗷|喵|汪|咿|呀|啊|哦|嗯|呃|额|唔|唉|耶|哟)+$")
_MEANINGLESS_ONO_CHARS = set("哈嘿呵嘻呜嗷喵汪咿呀啊哦嗯呃额唔唉耶哟")
_TODDLER_CLARIFY_WINDOW_SEC = 20.0
_TODDLER_CLARIFY_RE = re.compile(
    r"(?:你在说什么|你说的是什么|你说什么|什么意思|没听清|没听懂|想说什么|要说什么|再说一遍|再说一次|是哪个|哪一个|哪个呀)"
)
_OPENCODE_CONFIRM_RE = re.compile(
    r"^(?:对|对的|对对|是的|是|好|好的|好吧|嗯|嗯嗯|可以|行|改吧|改一下|修吧|开始吧|确认|确认吧|执行吧|提交吧|动手吧)"
    r"(?:呀|吧|啊|了)?$"
)
_OPENCODE_CANCEL_RE = re.compile(
    r"^(?:算了|不用了|不要了|不改了|不修了|取消|取消吧|先不弄了|不用改了|别改了)(?:呀|吧|啊|了)?$"
)
_OPENCODE_RESTART_RE = re.compile(
    r"^(?:请|麻烦)?(?:帮我|给我)?(?:重新)?(?:启动|重启)(?:一下)?(?:白猫|白猫程序|白猫服务)(?:吧|呀|啊|了)?$"
)

# Random closing-hint pool used when the LLM is unavailable or misses the short wait window.
_POEM_CLOSING_FALLBACK_TEMPLATES: tuple[str, ...] = (
    "《{title}》读完啦，想再听一遍可以跟白猫说哦。",
    "《{title}》念完啦，{child}还想听哪一首呀？",
    "《{title}》听完了，宝宝真认真，要不要再听一次？",
    "好听的《{title}》结束啦，{child}想不想再来一遍？",
    "《{title}》讲完啦，{child}有什么想说的吗？",
)
_POEM_CLOSING_WAIT_TIMEOUT_SEC = 0.8
_POEM_CACHE_DIR_NAME = "tts_poems_v2"
_LEGACY_POEM_CACHE_DIR_NAME = "tts_poems"


def _consume_task_exception(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    try:
        task.exception()
    except Exception:
        pass


def _local_timestamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _transcripts_similar(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) < 2 or len(b) < 2:
        return False
    return SequenceMatcher(None, a, b).ratio() >= _REPEAT_SIMILARITY_THRESHOLD


def _is_meaningless_transcript(cleaned: str) -> bool:
    """True for pure interjections, onomatopoeia, or single-character ono noise.

    Single meaningful Han characters (e.g. 好/要/不/对) are real answers to a toddler's
    questions and must fall through to the LLM; unvoiced single-char hallucinations are
    filtered earlier by `handle_audio_utterance`.
    """
    if not cleaned:
        return True
    if all(ch in _MEANINGLESS_FILLER_CHARS for ch in cleaned):
        return True
    if _MEANINGLESS_ONO_RE.fullmatch(cleaned):
        return True
    if len(cleaned) == 1 and cleaned in _MEANINGLESS_ONO_CHARS:
        return True
    return False


def _looks_like_toddler_clarification(text: str) -> bool:
    cleaned = clean_text(text)
    if not cleaned or len(cleaned) > 24:
        return False
    return bool(_TODDLER_CLARIFY_RE.search(cleaned))

# Adaptive intermediate spoken filler heuristics for longer LLM / online search turns
_FILLER_SEARCH_RE = re.compile(
    r"(?:播放|放一|来一|听一|找一|帮我找|搜|换一首|下一首|换个版本|重新搜|换版本|天气|查一下|查一查|新闻|推荐)"
)
_FILLER_THINK_RE = re.compile(
    r"(?:为什么|怎么|如何|解释|区别|故事|介绍|原理|什么意思|帮我|能不能|可以吗|怎么办|推荐)"
)
_FILLER_SEARCH_PHRASES = (
    "我马上找，等等哦。",
    "稍等一下，我这就帮你找。",
    "好嘞，我先找找看，等等哦。",
)
_FILLER_THINK_PHRASES = (
    "嗯，我想想哦。",
    "让我想一下哈。",
    "稍等哦，我想想怎么说。",
)

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass
class AnimalGameSession:
    active: bool = False
    phase: str = "idle"  # "idle" | "intro" | "playing" | "waiting" | "done"
    selected_animals: list[dict[str, Any]] = field(default_factory=list)
    current_index: int = -1
    recent_ids: list[str] = field(default_factory=list)
    status_text: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "phase": self.phase,
            "total": len(self.selected_animals),
            "current_index": self.current_index,
            "status_text": self.status_text,
            "animals": [
                {
                    "id": a["id"],
                    "name": a["name"],
                    "emoji": a["emoji"],
                    "sound_word": a.get("sound_word", ""),
                }
                for a in self.selected_animals
            ],
        }


class InteractionStateMachine:
    """Coordinates voice/text interactions, single-channel interrupt, echo lock, and moment capture."""

    def __init__(
        self,
        *,
        config: AppConfig,
        repo: Repository,
        library: MediaLibrary,
        fetcher: BilibiliFetcher,
        player: AudioPlayer,
        asr: SenseVoiceASR,
        tts: TTSEngine,
        llm: LMStudioClient,
        sfx: SfxLibrary | None = None,
        on_event: EventCallback | None = None,
    ) -> None:
        self.config = config
        self.repo = repo
        self.library = library
        self.fetcher = fetcher
        self.player = player
        self.asr = asr
        self.tts = tts
        self.llm = llm
        self.sfx = sfx or SfxLibrary(config)
        self.on_event = on_event
        self.voiceprint = VoiceprintEngine(config)
        self.last_speaker_info: dict[str, Any] = {}

        self.state: str = "IDLE"  # IDLE | LISTENING | THINKING | SPEAKING | PLAYING_MEDIA | RECORDING_CLIP
        self.follow_up_active: bool = False
        self.chat_mode_active: bool = False
        self.is_speaking: bool = False
        self._last_utterance: dict[str, tuple[str, float]] = {}
        self._last_toddler_clarification_at: float = 0.0
        self._last_toddler_clarification_key: str = ""
        self._echo_unlock_at: float = 0.0
        self._gate = PriorityTurnGate()
        self._active_turn_task: asyncio.Task[Any] | None = None
        self._active_turn_has_tool_calls: bool = False
        self._active_turn_reply_text: str | None = None
        self._pending_entries: list[dict[str, Any]] = []
        self._pending_seq: int = 0
        ttl = float(getattr(config.audio, "working_memory_ttl_sec", 900))
        self.memory = WorkingMemory(
            media_ttl_sec=ttl,
            pending_ttl_sec=min(600.0, ttl),
        )
        self._background_tasks: dict[str, asyncio.Task[None]] = {}
        self._notification_tasks: set[asyncio.Task[None]] = set()
        self._recent_tts: deque[dict[str, Any]] = deque(maxlen=6)
        self.animal_game = AnimalGameSession()
        self._animal_game_task: asyncio.Task[None] | None = None
        # Injected for tests; production runs the real local CLI runner.
        self.opencode_runner = run_opencode_task
        self.restart_callback: Callable[[], Any] | None = None
        self._opencode_active_task_id: int | None = None

        # Manual toddler recording state
        self._recording_chunks: list[np.ndarray] = []
        self._recording_target_track: dict[str, Any] | None = None
        self._recording_target_note: str = ""
        self._recording_started_at: float = 0.0
        self._recording_silence_sec: float = 0.0

        # Wire player callbacks back into this orchestrator
        self.player.on_listen_finished = self._on_listen_finished
        self.player.on_recite_track = self.recite_track_via_tts
        self.player.on_interrupt = self._on_player_interrupt
        self.player.on_ensure_lyrics = self._ensure_track_lyrics
        self.player.on_playback_idle = self._on_playback_idle
        self._lyrics_attempted_ids: set[int] = set()
        self._rejected_source_urls: set[str] = set()
        self._recent_played_track_ids: deque[int] = deque(maxlen=12)
        self.media_playback = MediaPlaybackService(self)
        self.reminders = ReminderService(repo, config)

    async def _on_playback_idle(self) -> None:
        if self.state == "PLAYING_MEDIA":
            await self._set_state("IDLE")

    def _remember_played_track(self, track: dict[str, Any] | None) -> None:
        if not isinstance(track, dict):
            return
        try:
            tid = int(track.get("id") or 0)
        except (TypeError, ValueError):
            tid = 0
        if tid > 0:
            self._recent_played_track_ids.append(tid)

    async def _ensure_track_lyrics(self, track: dict[str, Any]) -> dict[str, Any] | None:
        tid = int(track.get("id") or 0)
        if tid <= 0:
            return None
        # Always check DB first so replaying/switching a track whose queue copy lacked lyrics still restores them!
        existing = await self.repo.get_track(tid)
        if existing and (existing.get("lyrics_text") or "").strip():
            return existing
        if tid in self._lyrics_attempted_ids:
            return None
        self._lyrics_attempted_ids.add(tid)
        matched = await fetch_best_lyrics(
            str(track.get("title") or ""),
            author=str(track.get("author") or ""),
            duration_sec=float(track.get("duration_sec") or 0.0),
        )
        if not matched:
            return None
        updates: dict[str, Any] = {"lyrics_text": matched["lyrics"]}
        if not (track.get("author") or "").strip() and matched.get("matched_artist"):
            updates["author"] = matched["matched_artist"]
        return await self.repo.update_track(tid, updates)

    @staticmethod
    def _estimate_filler_plan(transcript: str) -> tuple[str | None, float]:
        """Estimate whether a turn is likely slow enough to warrant a short spoken filler.

        Short casual inputs return (None, 0.0) so BaiMao stays crisp with zero filler.
        Online search / music lookup returns ('search', 0.45); longer Q&A returns ('think', 0.90).
        """
        cleaned = clean_text(transcript)
        if not cleaned:
            return None, 0.0
        if _FILLER_SEARCH_RE.search(transcript):
            return "search", 0.45
        if len(cleaned) >= 12 or _FILLER_THINK_RE.search(transcript):
            return "think", 0.90
        return None, 0.0

    def _start_thinking_filler(
        self, kind: str, delay_sec: float
    ) -> tuple[asyncio.Task[None], threading.Event, threading.Event]:
        fade_ev = threading.Event()
        stop_ev = threading.Event()

        async def _run() -> None:
            try:
                await asyncio.sleep(delay_sec)
                if fade_ev.is_set() or stop_ev.is_set():
                    return
                # Skip filler if music or another utterance is actively occupying the speaker
                snap_status = str(getattr(self.player.snapshot, "status", "") or "")
                if snap_status in ("playing", "speaking") or self.is_speaking:
                    return
                phrases = _FILLER_SEARCH_PHRASES if kind == "search" else _FILLER_THINK_PHRASES
                phrase = random.choice(phrases)
                if not getattr(self.tts, "is_ready", True):
                    return
                stream_fn = getattr(self.tts, "stream_synthesize", None)
                checker = getattr(self.tts, "can_stream", None)
                can_stream = callable(stream_fn)
                if can_stream and callable(checker):
                    can_stream = bool(checker(poetic=False, speed=None))
                play_stream = getattr(self.player, "play_filler_stream", None)
                play_pcm = getattr(self.player, "play_filler_pcm", None)
                if can_stream and callable(play_stream):
                    await play_stream(
                        stream_fn(phrase, speed=None, poetic=False),
                        fade_event=fade_ev,
                        stop_event=stop_ev,
                    )
                elif callable(play_pcm):
                    pcm, sr = await self.tts.synthesize(phrase, speed=None, poetic=False)
                    if not fade_ev.is_set() and not stop_ev.is_set() and pcm.size > 0:
                        await play_pcm(pcm, sr, fade_event=fade_ev, stop_event=stop_ev)
            except asyncio.CancelledError:
                stop_ev.set()
            except Exception as exc:
                logger.debug("Intermediate filler skipped: %s", exc)

        task = asyncio.create_task(_run(), name="baimao-thinking-filler")
        return task, fade_ev, stop_ev

    @staticmethod
    async def _fade_out_filler(
        task: asyncio.Task[None] | None,
        fade_ev: threading.Event | None,
        stop_ev: threading.Event | None,
    ) -> None:
        if task is None:
            return
        if fade_ev is not None:
            fade_ev.set()
        if task.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=0.22)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            if stop_ev is not None:
                stop_ev.set()
            task.cancel()
            try:
                await task
            except BaseException:
                pass

    def _on_player_interrupt(self) -> None:
        if hasattr(self.tts, "cancel_pending"):
            self.tts.cancel_pending()

    @property
    def is_listening_suppressed(self) -> bool:
        """True while TTS is speaking or within post-speech echo cooldown."""
        if self.is_speaking:
            return True
        return time.monotonic() < self._echo_unlock_at

    async def _set_state(self, new_state: str, detail: str = "") -> None:
        self.state = new_state
        await self._emit("state_changed", {"state": new_state, "detail": detail})

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        if self.on_event:
            try:
                await self.on_event(event, data)
            except Exception as exc:
                logger.debug("StateMachine emit failed: %s", exc)

    def get_working_memory_state(self) -> dict[str, Any]:
        return self.memory.to_public_dict()

    def _register_tts_text(self, text: str) -> dict[str, Any] | None:
        clean = (text or "").strip()
        if not clean:
            return None
        now = time.monotonic()
        cutoff = now - 30.0
        while self._recent_tts and self._recent_tts[0]["started"] < cutoff and self._recent_tts[0]["ended"]:
            self._recent_tts.popleft()
        entry = {"text": clean, "started": now, "ended": 0.0}
        self._recent_tts.append(entry)
        return entry

    def _finish_tts_text(self, entry: dict[str, Any] | None) -> None:
        if entry is not None:
            entry["ended"] = time.monotonic()

    def _is_self_echo_transcript(self, transcript: str) -> bool:
        if not transcript.strip():
            return False
        now = time.monotonic()
        for entry in reversed(self._recent_tts):
            ended = float(entry.get("ended") or 0.0)
            if ended and now - ended > 2.5:
                continue
            if looks_like_self_echo(transcript, str(entry.get("text") or "")):
                return True
        return False

    @staticmethod
    def _dialogue_source(source: str, speaker_kind: str) -> str:
        if speaker_kind and ":" not in source:
            return f"{source}:{speaker_kind}"
        return source

    def _is_wake_only_transcript(self, transcript: str) -> bool:
        cleaned = clean_text(transcript)
        if not cleaned:
            return False
        role = clean_text(str(getattr(self.config.companion, "role_name", "白猫") or "白猫"))
        wake = clean_text(str(getattr(self.config.companion, "wake_word", "白猫白猫") or "白猫白猫"))
        tokens = sorted({t for t in (role, wake) if t}, key=len, reverse=True)
        if not tokens:
            return False
        pattern = "|".join(re.escape(t) for t in tokens)
        return bool(re.fullmatch(rf"(?:{pattern})+", cleaned))

    async def _play_ack_cue(self) -> None:
        play_cue = getattr(self.player, "play_cue", None)
        if not callable(play_cue):
            return
        try:
            await play_cue("ack")
        except Exception as exc:
            logger.debug("Ack cue playback failed: %s", exc)

    async def _log_dropped(
        self,
        *,
        transcript: str,
        source: str,
        reason: str,
        speaker_kind: str = "",
        speaker_id: int | None = None,
        speaker_role: str = "",
        speaker_name: str = "",
        route: str = "dropped",
        meta: dict[str, Any] | None = None,
    ) -> None:
        logger.info("[GATE][%s] dropped reason=%s transcript=%r", source, reason, transcript)
        if self.repo is None:
            return
        try:
            await self.repo.log_dialogue(
                source=self._dialogue_source(source, speaker_kind),
                speaker_kind=speaker_kind,
                speaker_id=speaker_id,
                speaker_role=speaker_role,
                speaker_name=speaker_name,
                transcript=transcript,
                route=route,
                reply_text="",
                status="dropped",
                reason=reason,
                meta={"reason": reason, **(meta or {})},
            )
        except Exception:
            logger.exception("Failed to persist dropped dialogue log")

    async def shutdown(self) -> None:
        tasks: list[asyncio.Task[Any]] = [
            *self._background_tasks.values(),
            *self._notification_tasks,
        ]
        if self._animal_game_task is not None:
            tasks.append(self._animal_game_task)
        for task in tasks:
            if task is not None and not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _set_duck_level(self, level: float, reason: str = "") -> None:
        setter = getattr(self.player, "set_duck", None)
        if not callable(setter):
            return
        try:
            applied = float(setter(level))
        except Exception:
            return
        snap = getattr(self.player, "snapshot", None)
        await self._emit(
            "media_ducked",
            {
                "duck": round(applied, 2),
                "reason": reason,
                "status": str(getattr(snap, "status", "") or ""),
            },
        )

    async def _ensure_music_suspended(self) -> None:
        snap = getattr(self.player, "snapshot", None)
        if snap is None:
            return
        if getattr(snap, "status", "") not in ("playing", "paused"):
            return
        if not getattr(snap, "current_track", None):
            return
        suspender = getattr(self.player, "suspend_media", None)
        if not callable(suspender):
            return
        try:
            media = await suspender()
        except Exception:
            return
        if media:
            self.memory.set_suspended_media(media)
            await self._emit("media_suspended", dict(media))

    def _player_suspended_media(self) -> dict[str, Any] | None:
        getter = getattr(self.player, "get_suspended_media", None)
        if not callable(getter):
            return None
        try:
            return getter()
        except Exception:
            return None

    async def _on_listen_finished(self, track: dict[str, Any], mode: str, listened_sec: float) -> None:
        res = await self.repo.record_play_log(
            track_id=int(track["id"]),
            mode=mode,
            listened_sec=listened_sec,
            duration_sec=float(track.get("duration_sec") or 0.0),
            min_ratio=self.config.media.effective_listen_ratio,
            min_sec=self.config.media.effective_listen_min_sec,
        )
        if res["completed"]:
            await self._emit("listen_recorded", {"track_id": track["id"], "title": track["title"], **res})

    async def speak(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
        stop_existing_media: bool = False,
    ) -> float:
        """Speak text as one continuous utterance with IS_SPEAKING echo lock and streaming first-audio."""
        clean = strip_thinking_tags(text).strip()
        if not clean:
            return 0.0
        if self._active_turn_reply_text is not None:
            self._active_turn_reply_text = clean
        if stop_existing_media:
            await self.player.interrupt()
        else:
            await self._ensure_music_suspended()
        await self._set_duck_level(1.0, "speech")

        self.is_speaking = True
        self.player._active_stop.clear()
        await self._set_state("SPEAKING", clean)
        await self._emit("baimao_reply", {"text": clean})
        tts_entry = self._register_tts_text(clean)
        try:
            stream_fn = getattr(self.tts, "stream_synthesize", None)
            checker = getattr(self.tts, "can_stream", None)
            can_stream = callable(stream_fn)
            if can_stream and callable(checker):
                can_stream = bool(checker(poetic=poetic, speed=speed))
            if can_stream:
                played = await self.player.play_tts_stream(
                    stream_fn(clean, speed=speed, poetic=poetic),
                    stop_existing_media=False,
                    lead_in_ms=380.0,
                    tail_ms=220.0,
                )
                if played > 0.0 or self.player._active_stop.is_set():
                    return played
                last_stream_err = str(getattr(self.tts, "last_stream_error", "") or "")
                if last_stream_err and any(
                    key in last_stream_err.lower()
                    for key in ("timeout", "timed out", "connect", "refused", "unreachable")
                ):
                    raise RuntimeError(last_stream_err)
                logger.warning("Streaming TTS produced no audio; falling back to full synthesis")
            pcm, sr = await self.tts.synthesize(clean, speed=speed, poetic=poetic)
            return await self.player.play_tts_pcm(pcm, sr, stop_existing_media=False)
        except Exception as exc:
            await self._report_playback_or_tts_error(exc, context="语音播报")
            return 0.0
        finally:
            self._finish_tts_text(tts_entry)
            self.is_speaking = False
            self._echo_unlock_at = time.monotonic() + (self.config.audio.echo_cooldown_ms / 1000.0)
            if self.state == "SPEAKING":
                await self._set_state("IDLE")

    async def _report_playback_or_tts_error(self, exc: Exception, *, context: str = "播报") -> None:
        """Surface TTS / audio output failures visibly to the UI (and via local system TTS when possible)."""
        raw_err = str(exc).strip()
        err_text = raw_err or type(exc).__name__
        err_low = f"{type(exc).__name__} {err_text}".lower()
        is_audio_hw = (
            "portaudio" in err_low
            or "outputstream" in err_low
            or "paerrorcode" in err_low
            or "audio unit" in err_low
        )
        is_timeout = (
            isinstance(exc, asyncio.TimeoutError)
            or "timeout" in type(exc).__name__.lower()
            or "timed out" in err_low
            or "timeout" in err_low
        )
        is_remote_tts = (
            getattr(self.tts, "name", "") == "qwen3_api"
            and (
                is_timeout
                or "connect" in err_low
                or "host is down" in err_low
                or "50080" in err_low
                or "unreachable" in err_low
            )
        )
        if is_audio_hw:
            user_msg = f"{context}失败：音频输出设备异常（请检查蓝牙/有线音箱连接或重新选择输出设备）。"
            code = "audio_output_error"
        elif is_remote_tts:
            api_url = getattr(self.config.voice_models, "qwen3_tts_api_url", "")
            if is_timeout:
                user_msg = f"{context}失败：语音合成服务超时未响应（{api_url}），请检查 Windows 算力主机状态。"
            else:
                user_msg = f"{context}失败：语音合成服务未连接（{api_url}），请检查 Windows 算力主机是否在线。"
            code = "tts_unreachable"
        else:
            short_err = err_text[:120]
            user_msg = f"{context}失败：{short_err}"
            code = "tts_or_playback_error"

        logger.warning("[ERROR-FEEDBACK] code=%s context=%s err=%s", code, context, err_text)
        await self._emit("system_error", {"code": code, "message": user_msg})

        # If remote TTS failed but local speaker is healthy, speak a brief local OS voice alert so user hears it!
        if is_remote_tts and not is_audio_hw:
            try:
                from app.ai.tts.system_tts import SystemTTSEngine

                fallback = SystemTTSEngine(self.config)
                if fallback.is_ready:
                    pcm, sr = await fallback.synthesize("语音合成服务暂时未连接，请检查电脑是否在线。")
                    if pcm.size > 0:
                        await self.player.play_tts_pcm(pcm, sr, stop_existing_media=False)
            except Exception as fb_exc:
                logger.debug("Local system TTS error alert failed: %s", fb_exc)

    @staticmethod
    def _split_poem_couplets(intro: str, lyrics: str) -> list[str]:
        """Keep short poems (<= 80 chars) as ONE continuous synthesis pass so speaking pace stays uniform.

        Splitting a 4-line poem across multiple autoregressive TTS calls causes Qwen3-TTS to re-sample
        rhythm/speed mid-poem (e.g. slow first couplet, suddenly fast second couplet). Only split genuinely
        long poems (> 80 chars) at sentence boundaries.
        """
        if not lyrics:
            return [intro]
        combined = f"{intro}{lyrics}"
        if len(combined) <= 80:
            return [combined]
        parts = [p.strip() for p in re.split(r"(?<=[。！？!?])", lyrics) if p.strip()]
        if len(parts) <= 1:
            return [combined]
        out: list[str] = []
        buf = intro
        for part in parts:
            if len(buf) + len(part) > 72 and buf != intro:
                out.append(buf)
                buf = part
            else:
                buf += part
        if buf:
            out.append(buf)
        return out or [combined]

    def _poem_closing_fallback(self, title: str) -> str:
        child = str(getattr(self.config.companion, "child_name", "") or "宝宝")
        safe_title = (title or "").strip() or "这首诗"
        template = random.choice(_POEM_CLOSING_FALLBACK_TEMPLATES)
        return template.format(title=safe_title, child=child)

    def _start_poem_closing_task(self, title: str, author: str) -> asyncio.Task[str] | None:
        gen_fn = getattr(self.llm, "generate_poem_closing_hint", None)
        if not callable(gen_fn):
            return None
        try:
            task = asyncio.create_task(gen_fn(title, author))
        except Exception:
            return None
        task.add_done_callback(_consume_task_exception)
        return task

    async def _resolve_poem_closing_text(
        self,
        task: asyncio.Task[str] | None,
        title: str,
        *,
        timeout: float | None = None,
    ) -> str:
        hint = ""
        if task is not None:
            wait_timeout = (
                _POEM_CLOSING_WAIT_TIMEOUT_SEC if timeout is None else float(timeout)
            )
            try:
                hint = await asyncio.wait_for(task, timeout=max(0.0, wait_timeout))
            except asyncio.TimeoutError:
                if not task.done():
                    task.cancel()
            except asyncio.CancelledError:
                if not task.done():
                    task.cancel()
                raise
            except Exception:
                hint = ""
        clean_hint = str(hint or "").strip()
        if clean_hint:
            return clean_hint
        return self._poem_closing_fallback(title)

    async def recite_track_via_tts(self, track: dict[str, Any]) -> float:
        """Recite a poem seamlessly: 0ms from disk cache, or pipelined couplet-by-couplet on new voice!

        Holds IS_SPEAKING across the entire sequence so echo/breath never triggers mid-poem,
        caches only static verse audio, and appends a dynamic closing hint generated in parallel.
        """
        import hashlib
        import wave

        title = (track.get("title") or "").strip()
        author = (track.get("author") or "").strip()
        lyrics = (track.get("lyrics_text") or "").strip()
        imagery = (track.get("imagery_note") or "").strip()

        poem_target_cps = round(
            max(1.40, min(2.50, float(getattr(self.config.voice_models, "poem_target_chars_per_sec", 1.85)))),
            2,
        )

        intro = f"{title}，{author}。" if author else f"{title}。"
        verse_text = f"{intro}{lyrics}" if lyrics else intro
        display_text = f"{verse_text}{imagery}" if imagery else verse_text

        closing_task = self._start_poem_closing_task(title, author)

        cache_dir = self.config.cache_dir / _POEM_CACHE_DIR_NAME
        cache_dir.mkdir(parents=True, exist_ok=True)
        legacy_cache_dir = self.config.cache_dir / _LEGACY_POEM_CACHE_DIR_NAME
        if legacy_cache_dir.exists():
            shutil.rmtree(legacy_cache_dir, ignore_errors=True)
        voice_key = getattr(self.tts, "speaker", None) or self.tts.detail
        sig_src = f"v7_qwen3|{self.tts.name}|{voice_key}|{poem_target_cps}|{verse_text}|{imagery}"
        cache_hash = hashlib.md5(sig_src.encode("utf-8")).hexdigest()[:12]
        cache_wav = cache_dir / f"poem_{track.get('id', 'x')}_{cache_hash}.wav"

        if self.player._media_task is None or self.player._media_task.done():
            self.player._media_stop.clear()
        self.is_speaking = True
        await self._set_state("SPEAKING", f"朗诵：{title}")
        resume_sec = max(0.0, float(track.get("_resume_position_sec") or 0.0))
        tts_entry = self._register_tts_text(display_text)

        async def _play_dynamic_closing(base_pos: float) -> float:
            if self.player._media_stop.is_set():
                return 0.0
            closing_text = await self._resolve_poem_closing_text(closing_task, title)
            if not closing_text or self.player._media_stop.is_set():
                return 0.0
            closing_entry = self._register_tts_text(closing_text)
            try:
                closing_pcm, closing_sr = await self.tts.synthesize(
                    closing_text, speed=1.0, poetic=False
                )
                if closing_pcm.size == 0 or self.player._media_stop.is_set():
                    return 0.0
                played = await self.player.play_tts_pcm(
                    closing_pcm,
                    closing_sr,
                    stop_existing_media=False,
                    lead_in_ms=0.0,
                    tail_ms=120.0,
                    track_position=True,
                    position_base_sec=base_pos,
                )
                end_pos = base_pos + closing_pcm.size / float(closing_sr)
                self.player.snapshot.duration_sec = max(
                    self.player.snapshot.duration_sec, end_pos
                )
                return played
            finally:
                self._finish_tts_text(closing_entry)

        try:
            # 1. Fast path: instant 0ms playback on disk cache hit (with breakpoint seek)!
            if cache_wav.exists() and cache_wav.stat().st_size > 1000:
                await self._emit("baimao_reply", {"text": display_text})
                with wave.open(str(cache_wav), "rb") as wf:
                    sr = wf.getframerate()
                    raw = wf.readframes(wf.getnframes())
                    full_pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if self.player._media_stop.is_set():
                    return 0.0
                total_sec = full_pcm.size / float(sr)
                self.player.snapshot.duration_sec = total_sec
                start_sample = min(full_pcm.size, max(0, int(round(resume_sec * sr))))
                if start_sample >= full_pcm.size:
                    return 0.0
                play_pcm = full_pcm[start_sample:]
                if resume_sec > 0.05:
                    await self.player._emit_state()
                total_dur = await self.player.play_tts_pcm(
                    play_pcm,
                    sr,
                    stop_existing_media=False,
                    track_position=True,
                    position_base_sec=start_sample / float(sr),
                )
                if not self.player._media_stop.is_set():
                    total_dur += await _play_dynamic_closing(total_sec)
                return total_dur

            # 2. Cache miss (e.g. newly switched voice): play start chime immediately & pipeline couplets!
            couplets = self._split_poem_couplets(intro, lyrics)
            stages: list[tuple[str, float, bool]] = [(c, poem_target_cps, True) for c in couplets]
            if imagery:
                stages.append((imagery, 1.0, False))
            last_verse_idx = max(i for i, (_, _, is_poetic) in enumerate(stages) if is_poetic)

            def _build_static_pcm(
                stage_sr: int, stage_verses: list[np.ndarray], stage_imagery: np.ndarray
            ) -> np.ndarray:
                start_cue, sc_sr = generate_cue("poem_start", sample_rate=stage_sr)
                end_cue, ec_sr = generate_cue("poem_end", sample_rate=stage_sr)
                if sc_sr != stage_sr:
                    start_cue = _resample_linear(start_cue, sc_sr, stage_sr)
                if ec_sr != stage_sr:
                    end_cue = _resample_linear(end_cue, ec_sr, stage_sr)
                interleaved_verses: list[np.ndarray] = []
                for v_i, v_pcm in enumerate(stage_verses):
                    interleaved_verses.append(v_pcm)
                    if v_i < len(stage_verses) - 1:
                        interleaved_verses.append(np.zeros(int(stage_sr * 0.22), dtype=np.float32))
                segments = [
                    start_cue,
                    np.zeros(int(stage_sr * 0.20), dtype=np.float32),
                    *interleaved_verses,
                    np.zeros(int(stage_sr * 0.45), dtype=np.float32),
                    end_cue,
                ]
                if stage_imagery.size > 0:
                    segments.extend(
                        [np.zeros(int(stage_sr * 0.25), dtype=np.float32), stage_imagery]
                    )
                return apply_cosine_fades(
                    np.concatenate(segments), stage_sr, fade_in_ms=20.0, fade_out_ms=240.0
                )

            def _write_static_cache(full_pcm: np.ndarray, stage_sr: int) -> None:
                if full_pcm.size > stage_sr and float(np.max(np.abs(full_pcm))) > 0.005:
                    pcm_i16 = (np.clip(full_pcm, -1.0, 1.0) * 32767.0).astype(np.int16)
                    with wave.open(str(cache_wav), "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(stage_sr)
                        wf.writeframes(pcm_i16.tobytes())

            if resume_sec > 0.05:
                # Rare uncached-resume path: build the static cached poem once, then seek.
                await self._emit("baimao_reply", {"text": f"继续朗诵《{title}》… {display_text}"})
                sr = 24000
                verse_pcms_resume: list[np.ndarray] = []
                imagery_pcm_resume = np.zeros(0, dtype=np.float32)
                for idx, (stage_text, stage_speed, stage_poetic) in enumerate(stages):
                    seg_pcm, seg_sr = await self.tts.synthesize(
                        stage_text, speed=stage_speed, poetic=stage_poetic
                    )
                    if idx == 0:
                        sr = seg_sr
                    elif seg_sr != sr:
                        seg_pcm = _resample_linear(seg_pcm, seg_sr, sr)
                    if stage_poetic:
                        verse_pcms_resume.append(seg_pcm)
                    else:
                        imagery_pcm_resume = seg_pcm
                full_pcm = _build_static_pcm(sr, verse_pcms_resume, imagery_pcm_resume)
                _write_static_cache(full_pcm, sr)
                total_sec = full_pcm.size / float(sr)
                self.player.snapshot.duration_sec = total_sec
                start_sample = min(full_pcm.size, max(0, int(round(resume_sec * sr))))
                if start_sample >= full_pcm.size:
                    return 0.0
                await self._emit("baimao_reply", {"text": display_text})
                total_dur = await self.player.play_tts_pcm(
                    full_pcm[start_sample:],
                    sr,
                    stop_existing_media=False,
                    track_position=True,
                    position_base_sec=start_sample / float(sr),
                )
                if not self.player._media_stop.is_set():
                    total_dur += await _play_dynamic_closing(total_sec)
                return total_dur

            await self._emit("baimao_reply", {"text": f"正在用当前音色准备《{title}》… {display_text}"})

            # Kick off Stage 0 synthesis right away while playing the warm poem_start chime
            next_task: asyncio.Task[tuple[np.ndarray, int]] | None = asyncio.create_task(
                self.tts.synthesize(stages[0][0], speed=stages[0][1], poetic=stages[0][2])
            )
            start_cue_24k, cue_sr = generate_cue("poem_start", sample_rate=24000)
            total_dur = 0.0
            sr = 24000
            track_pos = 0.0
            verse_pcms: list[np.ndarray] = []
            imagery_pcm = np.zeros(0, dtype=np.float32)
            completed_all = True

            try:
                if not self.player._media_stop.is_set():
                    cue_with_gap = np.concatenate(
                        [start_cue_24k, np.zeros(int(cue_sr * 0.18), dtype=np.float32)]
                    )
                    total_dur += await self.player.play_tts_pcm(
                        cue_with_gap,
                        cue_sr,
                        stop_existing_media=False,
                        lead_in_ms=380.0,
                        tail_ms=0.0,
                        track_position=True,
                        position_base_sec=track_pos,
                    )
                    track_pos += cue_with_gap.size / float(cue_sr)
                    self.player.snapshot.duration_sec = max(
                        self.player.snapshot.duration_sec, track_pos
                    )

                for idx, (_, _, is_poetic) in enumerate(stages):
                    assert next_task is not None
                    pcm, seg_sr = await next_task
                    next_task = None
                    if self.player._media_stop.is_set() or pcm.size == 0:
                        completed_all = False
                        break
                    if idx == 0:
                        sr = seg_sr
                        await self._emit("baimao_reply", {"text": display_text})
                    elif seg_sr != sr:
                        pcm = _resample_linear(pcm, seg_sr, sr)

                    is_last_stage = idx == len(stages) - 1
                    if not is_last_stage:
                        n_text, n_spd, n_poetic = stages[idx + 1]
                        next_task = asyncio.create_task(
                            self.tts.synthesize(n_text, speed=n_spd, poetic=n_poetic)
                        )

                    if is_poetic:
                        verse_pcms.append(pcm)
                        if idx == last_verse_idx:
                            end_cue, ec_sr = generate_cue("poem_end", sample_rate=sr)
                            if ec_sr != sr:
                                end_cue = _resample_linear(end_cue, ec_sr, sr)
                            play_seg = np.concatenate(
                                [
                                    pcm,
                                    np.zeros(int(sr * 0.45), dtype=np.float32),
                                    end_cue,
                                    np.zeros(int(sr * 0.25), dtype=np.float32),
                                ]
                            )
                        else:
                            play_seg = np.concatenate([pcm, np.zeros(int(sr * 0.22), dtype=np.float32)])
                        total_dur += await self.player.play_tts_pcm(
                            play_seg,
                            sr,
                            stop_existing_media=False,
                            lead_in_ms=0.0,
                            tail_ms=0.0,
                            track_position=True,
                            position_base_sec=track_pos,
                        )
                        track_pos += play_seg.size / float(sr)
                        self.player.snapshot.duration_sec = max(
                            self.player.snapshot.duration_sec, track_pos
                        )
                    else:
                        imagery_pcm = pcm
                        total_dur += await self.player.play_tts_pcm(
                            pcm,
                            sr,
                            stop_existing_media=False,
                            lead_in_ms=0.0,
                            tail_ms=220.0,
                            track_position=True,
                            position_base_sec=track_pos,
                        )
                        track_pos += pcm.size / float(sr)
                        self.player.snapshot.duration_sec = max(
                            self.player.snapshot.duration_sec, track_pos
                        )

                    if self.player._media_stop.is_set():
                        completed_all = False
                        break
            finally:
                if next_task is not None and not next_task.done():
                    next_task.cancel()

            # Persist static verse audio (start cue + verses + end cue + static imagery) only.
            if completed_all and verse_pcms and not self.player._media_stop.is_set():
                full_pcm = _build_static_pcm(sr, verse_pcms, imagery_pcm)
                _write_static_cache(full_pcm, sr)

            if not self.player._media_stop.is_set():
                total_dur += await _play_dynamic_closing(track_pos)

            return total_dur
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._report_playback_or_tts_error(exc, context=f"朗诵《{title}》")
            return 0.0
        finally:
            if closing_task is not None and not closing_task.done():
                closing_task.cancel()
            self._finish_tts_text(tts_entry)
            self.is_speaking = False
            self._echo_unlock_at = time.monotonic() + max(0.50, self.config.audio.echo_cooldown_ms / 1000.0)
            if self.state == "SPEAKING":
                await self._set_state("IDLE")

    # ------------------------------------------------------------------
    # Manual Toddler Recording Mode
    # ------------------------------------------------------------------

    async def start_recording_mode(
        self,
        *,
        track_id: int | None = None,
        target_track: dict[str, Any] | None = None,
        note: str = "",
        announce: bool = True,
    ) -> dict[str, Any]:
        await self.player.interrupt()
        if target_track is None and track_id is not None:
            target_track = await self.repo.get_track(track_id)
        self._recording_chunks.clear()
        self._recording_target_track = target_track
        self._recording_target_note = note
        self._recording_started_at = time.monotonic()
        self._recording_silence_sec = 0.0
        if announce:
            label = f"{target_track['title']}" if target_track else (note or "宝宝的声音")
            await self.speak(f"好的，开始录制{label}，请开始吧。")
            await self.player.play_cue("rec_start")
        await self._set_state("RECORDING_CLIP", target_track["title"] if target_track else note)
        return {
            "recording": True,
            "track_id": target_track["id"] if target_track else None,
            "track_title": target_track["title"] if target_track else "",
        }

    def append_recording_pcm(self, pcm_float32: np.ndarray, sample_rate: int = 16000) -> bool:
        """Append incoming mic samples during RECORDING_CLIP. Returns True if auto-stop silence reached."""
        if self.state != "RECORDING_CLIP" or pcm_float32.size == 0:
            return False
        self._recording_chunks.append(pcm_float32.copy())
        rms = float(np.sqrt(np.mean(np.square(pcm_float32))))
        chunk_sec = pcm_float32.size / float(sample_rate)
        if rms < 0.012:
            self._recording_silence_sec += chunk_sec
        else:
            self._recording_silence_sec = 0.0
        total_sec = time.monotonic() - self._recording_started_at
        return (total_sec >= 2.0 and self._recording_silence_sec >= 4.5) or total_sec >= 90.0

    async def stop_recording_mode(self, *, announce: bool = True) -> dict[str, Any] | None:
        if self.state != "RECORDING_CLIP":
            return None
        chunks = list(self._recording_chunks)
        target = self._recording_target_track
        note = self._recording_target_note
        self._recording_chunks.clear()
        self._recording_target_track = None
        self._recording_target_note = ""
        await self._set_state("IDLE")

        clip_path: str | None = None
        duration = 0.0
        transcript = ""
        sr = self.config.audio.sample_rate
        if chunks:
            full_pcm = np.concatenate(chunks)
            saved_path, duration = save_pcm_to_wav(
                full_pcm, sr, self.config.recordings_dir, prefix="manual"
            )
            clip_path = str(saved_path)
            if self.asr.is_ready:
                transcript = await self.asr.transcribe(full_pcm, sr)
            if target is None and transcript:
                matched = await self.library.match_spontaneous_utterance(transcript)
                if matched:
                    target = matched.track

        moment = await self.repo.create_moment(
            moment_type="manual_recording",
            transcript=transcript or note or (target["title"] if target else "宝宝录音"),
            track_id=int(target["id"]) if target else None,
            audio_clip_path=clip_path,
            duration_sec=duration,
            note=note,
        )
        await self._emit("moment_captured", moment)
        if announce:
            await self.player.play_cue("rec_stop")
            await self.speak("录好啦，已经保存下来了。")
        return moment

    # ------------------------------------------------------------------
    # Animal Sound Effects & Simple Guess-the-Animal Sequence (2-3 sounds, 5s gap)
    # ------------------------------------------------------------------

    def get_animal_game_state(self) -> dict[str, Any]:
        return self.animal_game.to_public_dict()

    async def _emit_animal_game(self) -> None:
        await self._emit("animal_game_state", self.animal_game.to_public_dict())

    async def _cancel_animal_game_task(self) -> None:
        task = self._animal_game_task
        self._animal_game_task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if self.animal_game.active:
            self.animal_game.active = False
            self.animal_game.phase = "idle"
            self.animal_game.status_text = ""
            await self._emit_animal_game()

    async def play_animal_sfx(self, animal: dict[str, Any], *, announce: bool = True) -> dict[str, Any]:
        """Play a smooth 6-8s local animal sound clip once (never loops, never abrupt)."""
        await self._cancel_animal_game_task()
        await self._set_state("THINKING", f"收到：{animal['name']}")
        await self.player.interrupt()
        if not animal.get("available") or not animal.get("audio_path"):
            await self.speak(f"本地还没有下载{animal['name']}的原声文件哦。")
            return {"ok": False, "animal": animal["id"], "reason": "file_missing"}

        await self.player.play_cue("poem_start")
        if announce:
            await self.speak(f"听听{animal['name']}的声音。")
        await self._set_state("PLAYING_MEDIA", f"{animal['emoji']} {animal['name']}")
        played_sec = await self.player.play_sfx_file(Path(animal["audio_path"]), stop_existing=False)
        await self._set_state("IDLE")
        return {"ok": True, "animal": animal["id"], "name": animal["name"], "played_sec": round(played_sec, 2)}

    async def start_animal_game(
        self,
        *,
        count: int | None = None,
        gap_sec: float = 5.0,
    ) -> dict[str, Any]:
        """Randomly play 2-3 animal sounds with a 5-second pause between them, then stop cleanly."""
        await self._cancel_animal_game_task()
        await self._set_state("THINKING", "已收到猜动物请求")
        await self.player.interrupt()

        available = self.sfx.list_animals(only_available=True)
        if not available:
            await self.speak("本地还没有准备好动物原声文件，请先下载动物音效包哦。")
            return {"ok": False, "reason": "no_animal_sfx"}

        n_pick = max(1, min(len(available), count if count in (2, 3) else random.choice([2, 3])))
        recent = set(self.animal_game.recent_ids[-4:])
        fresh_pool = [a for a in available if a["id"] not in recent]
        if len(fresh_pool) >= n_pick:
            picked = random.sample(fresh_pool, n_pick)
        else:
            picked = random.sample(available, n_pick)

        self.animal_game.active = True
        self.animal_game.phase = "intro"
        self.animal_game.selected_animals = picked
        self.animal_game.current_index = 0
        self.animal_game.recent_ids = (self.animal_game.recent_ids + [a["id"] for a in picked])[-6:]
        self.animal_game.status_text = f"准备播放 {n_pick} 种动物声音，中间间隔 {int(round(gap_sec))} 秒..."
        await self._emit_animal_game()

        self._animal_game_task = asyncio.create_task(self._run_animal_sequence(picked, gap_sec=gap_sec))
        return {"ok": True, "game": self.animal_game.to_public_dict()}

    async def _run_animal_sequence(self, picked: list[dict[str, Any]], *, gap_sec: float = 5.0) -> None:
        ordinals = ["第一个", "第二个", "第三个"]
        total = len(picked)
        try:
            await self.player.play_cue("poem_start")
            await self.speak(f"来听声音猜动物吧，一共播放{total}种动物的声音，仔细听第一个。")

            for idx, animal in enumerate(picked):
                self.animal_game.current_index = idx
                self.animal_game.phase = "playing"
                self.animal_game.status_text = f"正在播放第 {idx + 1} / {total} 种动物声音..."
                await self._emit_animal_game()
                await self._set_state("PLAYING_MEDIA", f"猜动物 {idx + 1}/{total}")

                await self.player.play_sfx_file(Path(animal["audio_path"]), stop_existing=False)

                if idx < total - 1:
                    self.animal_game.phase = "waiting"
                    self.animal_game.status_text = f"第 {idx + 1} 种播完啦，留出 {int(round(gap_sec))} 秒猜一猜..."
                    await self._emit_animal_game()
                    await self._set_state("IDLE")
                    await asyncio.sleep(gap_sec)
                    await self.player.play_cue("poem_start")
                    label = ordinals[idx + 1] if idx + 1 < len(ordinals) else f"第{idx + 2}个"
                    await self.speak(f"接下来听{label}动物的声音。")

            # Brief calm pause after the last animal, then gently announce the answers and stop!
            await asyncio.sleep(min(3.0, gap_sec))
            await self.player.play_cue("poem_end")
            names_str = "、".join(a["name"] for a in picked)
            self.animal_game.active = False
            self.animal_game.phase = "done"
            self.animal_game.status_text = f"播放完成！刚才依次是：{names_str}"
            await self._emit_animal_game()
            await self.speak(f"猜动物声音结束啦，刚才依次是{names_str}，都猜出来了吗？")
            await self._set_state("IDLE")
        except asyncio.CancelledError:
            await self.player.interrupt()
            raise
        finally:
            if self.animal_game.active:
                self.animal_game.active = False
                if self.animal_game.phase != "done":
                    self.animal_game.phase = "idle"
                await self._emit_animal_game()

    async def stop_animal_game(self) -> dict[str, Any]:
        await self._cancel_animal_game_task()
        await self.player.interrupt()
        await self._set_state("IDLE")
        return {"ok": True, "game": self.animal_game.to_public_dict()}

    # ------------------------------------------------------------------
    # Unified Utterance / Command Handling
    # ------------------------------------------------------------------

    async def _set_idle_if_free(self) -> None:
        if self.is_speaking:
            return
        snap = getattr(self.player, "snapshot", None)
        if getattr(snap, "status", "") in ("playing", "speaking"):
            return
        active = self._active_turn_task
        if active is not None and not active.done() and active is not asyncio.current_task():
            return
        await self._set_state("IDLE")

    async def handle_audio_utterance(
        self,
        pcm_float32: np.ndarray,
        *,
        sample_rate: int = 16000,
        source: str = "ptt",
    ) -> dict[str, Any]:
        """Transcribe immediately (full-duplex), then queue/execute via priority gate."""
        if pcm_float32.size < int(sample_rate * 0.15):
            await self._set_idle_if_free()
            return {"status": "ignored_too_short"}
        rms = float(np.sqrt(np.mean(np.square(pcm_float32))))
        peak = float(np.max(np.abs(pcm_float32)))
        if rms < 0.0025 and peak < 0.015:
            logger.info(
                "[ASR][%s] ignored silent audio rms=%.4f peak=%.4f", source, rms, peak
            )
            await self._set_idle_if_free()
            return {"status": "ignored_silence"}

        t0 = time.monotonic()
        transcript = await self.asr.transcribe(pcm_float32, sample_rate)
        logger.info("[ASR][%s] transcript=%r (%.0fms)", source, transcript, (time.monotonic() - t0) * 1000)
        cleaned_tr = clean_text(transcript)
        if not cleaned_tr or cleaned_tr in _FILLER_NOISE_SET:
            logger.info("[ASR][%s] ignored empty/filler transcript=%r", source, transcript)
            await self._log_dropped(
                transcript=transcript, source=source, reason="meaningless"
            )
            await self._set_idle_if_free()
            return {"status": "ignored_filler", "dropped": True, "reason": "meaningless", "conversation_continue": True}
        if len(cleaned_tr) == 1:
            _, voiced_frames = estimate_median_f0_hz(pcm_float32, sample_rate)
            if voiced_frames < 3:
                logger.info(
                    "[ASR][%s] ignored unvoiced single-char transcript=%r voiced_frames=%d",
                    source,
                    transcript,
                    voiced_frames,
                )
                await self._log_dropped(
                    transcript=transcript, source=source, reason="meaningless"
                )
                await self._set_idle_if_free()
                return {"status": "ignored_filler", "dropped": True, "reason": "meaningless", "conversation_continue": True}
        if source != "text" and self._is_self_echo_transcript(transcript):
            logger.info("[ASR][%s] ignored self-echo transcript=%r", source, transcript)
            await self._emit("echo_filtered", {"text": transcript, "source": source})
            await self._set_idle_if_free()
            return {"status": "ignored_self_echo"}
        await self._emit("asr_transcript", {"text": transcript, "source": source})
        return await self._handle_transcript(
            transcript, raw_pcm=pcm_float32, sample_rate=sample_rate, source=source, started_at=t0
        )

    async def handle_text_command(self, text: str) -> dict[str, Any]:
        """Handle a text command through the same priority queue without truncating unrelated media."""
        clean = text.strip()
        if not clean:
            return {"status": "empty"}
        t0 = time.monotonic()
        logger.info("[TEXT] transcript=%r", clean)
        await self._emit("asr_transcript", {"text": clean, "source": "text"})
        return await self._handle_transcript(
            clean, raw_pcm=None, sample_rate=self.config.audio.sample_rate, source="text", started_at=t0
        )

    async def _resolve_speaker(
        self,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
        transcript: str,
    ) -> SpeakerProfile:
        """Resolve speaker identity via enrolled voiceprints, falling back to F0/text cues."""
        profiles: list[dict[str, Any]] = []
        if self.repo is not None:
            try:
                profiles = await self.repo.list_speakers()
            except Exception:
                logger.warning(
                    "Failed to load enrolled speaker profiles; degrading to F0 classifier",
                    exc_info=True,
                )
                profiles = []
        threshold = float(getattr(getattr(self.config, "voiceprint", None), "match_threshold", 0.60))
        return identify_speaker(
            raw_pcm,
            sample_rate,
            transcript,
            profiles=profiles,
            engine=getattr(self, "voiceprint", None),
            threshold=threshold,
            fallback=classify_speaker,
        )

    def _llm_accepts_kwarg(self, name: str) -> bool:
        """True when the configured LLM client accepts an optional role keyword."""
        try:
            params = inspect.signature(self.llm.chat_with_tools).parameters
        except (TypeError, ValueError):
            return True
        if name in params:
            return True
        return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())

    @staticmethod
    def _build_speaker_hint(speaker: SpeakerProfile) -> str:
        if speaker.source == "voiceprint" and speaker.speaker_id is not None:
            identity = (
                f"家庭成员“{speaker.name or '未知'}”（角色 {speaker.role or speaker.kind}，"
                f"声纹置信度 {speaker.confidence:.2f}）"
            )
            if normalize_speaker_role(speaker.role) == "elderly":
                return f"声纹说话人识别：{identity}，请放慢语速、尊重清楚地回应"
            if speaker.is_toddler:
                return f"声纹说话人识别：{identity}，请用温和简短的1到2句童语回应"
            return f"声纹说话人识别：{identity}，请以自然简洁的成年人口语回应"
        if speaker.is_adult:
            f0_note = f"，声学基频约{speaker.median_f0_hz:.0f}Hz" if speaker.median_f0_hz else ""
            return f"声学说话人识别：成年人（{speaker.reason}{f0_note}），请以正常成年人口语自然回应"
        if speaker.is_toddler:
            f0_note = f"（基频约{speaker.median_f0_hz:.0f}Hz）" if speaker.median_f0_hz else ""
            return f"声学说话人识别：约2岁幼儿{f0_note}，请用温柔简短童语回应"
        return "声学说话人识别：未知（默认按正常自然口语回应，除非明显是2岁幼儿叠词）"

    async def _handle_transcript(
        self,
        transcript: str,
        *,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
        source: str,
        started_at: float,
    ) -> dict[str, Any]:
        tracks = await self.repo.list_tracks(include_blacklisted=False)
        speaker: SpeakerProfile = await self._resolve_speaker(raw_pcm, sample_rate, transcript)
        logger.info(
            "[SPEAKER] kind=%s role=%s name=%s id=%s confidence=%.2f source=%s f0=%sHz frames=%d reason=%s",
            speaker.kind,
            speaker.role,
            speaker.name,
            speaker.speaker_id,
            float(speaker.confidence or 0.0),
            speaker.source,
            speaker.median_f0_hz,
            speaker.voiced_frames,
            speaker.reason,
        )
        self.last_speaker_info = {
            "speaker_id": speaker.speaker_id,
            "name": speaker.name,
            "role": speaker.role,
            "kind": speaker.kind,
            "confidence": round(float(speaker.confidence or 0.0), 4),
            "source": speaker.source,
            "reason": speaker.reason,
        }
        if self._is_wake_only_transcript(transcript):
            await self._log_dropped(
                transcript=transcript,
                source=source,
                speaker_kind=speaker.kind,
                speaker_id=speaker.speaker_id,
                speaker_role=speaker.role,
                speaker_name=speaker.name,
                reason="wake_only",
            )
            await self._play_ack_cue()
            return {
                "status": "ignored_wake_only",
                "dropped": True,
                "reason": "wake_only",
                "route": "dropped",
                "conversation_continue": True,
            }
        await self._expire_opencode_pending_action()
        opencode_action = self._match_opencode_control_action(transcript)
        fast: FastAction | None = None
        if opencode_action is not None and opencode_action.kind == "restart_baimao":
            fast = opencode_action
        if fast is None:
            fast = route_fast_path(
                transcript,
                tracks,
                role_name=self.config.companion.role_name,
                is_recording=(self.state == "RECORDING_CLIP"),
                animal_game_active=self.animal_game.active,
                match_animal_fn=self.sfx.match_animal,
                speaker_kind=speaker.kind,
                has_pending_action=bool(self.memory.get_pending_action()),
                has_suspended_media=bool(
                    self.memory.get_suspended_media() or self._player_suspended_media()
                ),
            )
        if fast is None:
            fast = opencode_action
        cleaned_norm = clean_text(transcript)
        if fast is None and _is_meaningless_transcript(cleaned_norm):
            await self._log_dropped(
                transcript=transcript,
                source=source,
                speaker_kind=speaker.kind,
                speaker_id=speaker.speaker_id,
                speaker_role=speaker.role,
                speaker_name=speaker.name,
                reason="meaningless",
            )
            return {
                "status": "ignored_meaningless",
                "dropped": True,
                "reason": "meaningless",
                "route": "dropped",
                "conversation_continue": True,
            }
        skip_dedupe = fast is not None and (
            fast.kind in IMMEDIATE_CONTROL_KINDS or fast.kind == "restart_baimao"
        )
        if not skip_dedupe:
            if speaker.source == "voiceprint":
                dedupe_key = f"{source}:{speaker.identity_key}"
            else:
                dedupe_key = source
            now_mono = time.monotonic()
            last = self._last_utterance.get(dedupe_key)
            if last is not None:
                last_text, last_at = last
                if now_mono - last_at <= _REPEAT_DEDUPE_WINDOW_SEC and _transcripts_similar(
                    cleaned_norm, last_text
                ):
                    await self._log_dropped(
                        transcript=transcript,
                        source=source,
                        speaker_kind=speaker.kind,
                        speaker_id=speaker.speaker_id,
                        speaker_role=speaker.role,
                        speaker_name=speaker.name,
                        reason="noise_repeat",
                        meta={"similar_to": last_text},
                    )
                    return {
                        "status": "ignored_repeat",
                        "dropped": True,
                        "reason": "noise_repeat",
                        "route": "dropped",
                        "conversation_continue": True,
                    }
            self._last_utterance[dedupe_key] = (cleaned_norm, now_mono)
        plan = {
            "transcript": transcript,
            "raw_pcm": raw_pcm,
            "sample_rate": sample_rate,
            "source": source,
            "started_at": started_at,
            "speaker": speaker,
            "fast": fast,
        }
        priority = action_priority(fast) if fast is not None else PRIORITY_DIALOGUE
        return await self._run_gated_turn(plan, priority)

    def _publish_queue(self) -> None:
        ordered = sorted(self._pending_entries, key=lambda item: (item["priority"], item["id"]))
        self.memory.set_pending_turns(ordered)

    async def _cancel_queued_turns(self, reason: str) -> int:
        cancelled = self._gate.cancel_waiters()
        had_entries = bool(self._pending_entries)
        self._pending_entries.clear()
        if had_entries or cancelled:
            self._publish_queue()
            await self._emit("queue_cleared", {"reason": reason, "cancelled": cancelled})
        return cancelled

    async def interrupt_for_barge_in(self) -> None:
        """Wake-word barge-in: mute everything now but keep the song breakpoint resumable."""
        await self._cancel_queued_turns("barge_in")
        # Save the breakpoint first: straight interrupt() would lose a still-playing song.
        await self._ensure_music_suspended()
        try:
            await self.player.interrupt(drop_suspended=False)
        except Exception:
            logger.warning("Barge-in interrupt failed", exc_info=True)
        try:
            await self._cancel_animal_game_task()
        except Exception:
            pass
        task = self._active_turn_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
            await asyncio.sleep(0)
        self.is_speaking = False
        self._echo_unlock_at = time.monotonic() + 0.1

    async def interrupt_all(self) -> None:
        """Hard stop: cancel active/queued turns, stop all audio and return to IDLE."""
        await self._cancel_queued_turns("hard_stop")
        for notify_task in list(self._notification_tasks):
            if notify_task is not None and not notify_task.done():
                notify_task.cancel()
        task = self._active_turn_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=1.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
            except Exception:
                pass
        try:
            await self._cancel_animal_game_task()
        except Exception:
            pass
        try:
            await self.player.interrupt()
        except Exception:
            logger.warning("Hard stop interrupt failed", exc_info=True)
        self.is_speaking = False
        self.follow_up_active = False
        self.chat_mode_active = False
        self._echo_unlock_at = 0.0
        if self.state != "RECORDING_CLIP":
            await self._set_state("IDLE", "已停止")

    async def _preempt_active_turn(self) -> None:
        await self._cancel_queued_turns("control_preempt")
        snap = getattr(self.player, "snapshot", None)
        status = str(getattr(snap, "status", "") or "")
        if self.is_speaking or status == "speaking":
            try:
                await self.player.interrupt()
            except Exception:
                pass
        try:
            await self._cancel_animal_game_task()
        except Exception:
            pass
        task = self._active_turn_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
            await asyncio.sleep(0)

    async def _run_gated_turn(self, plan: dict[str, Any], priority: int) -> dict[str, Any]:
        if priority == PRIORITY_CONTROL:
            await self._preempt_active_turn()
        entry: dict[str, Any] | None = None
        needs_wait = self._gate.locked or self._gate.pending_count > 0
        if needs_wait:
            self._pending_seq += 1
            entry = {
                "id": self._pending_seq,
                "priority": int(priority),
                "transcript": plan["transcript"],
                "source": plan["source"],
                "created_at": time.monotonic(),
            }
            self._pending_entries.append(entry)
            self._publish_queue()
            await self._emit(
                "task_queued",
                {
                    "id": entry["id"],
                    "priority": entry["priority"],
                    "transcript": entry["transcript"],
                    "pending": len(self._pending_entries),
                },
            )
        try:
            await self._gate.acquire(priority)
        except asyncio.CancelledError:
            if entry is not None:
                self._pending_entries = [e for e in self._pending_entries if e["id"] != entry["id"]]
                self._publish_queue()
            raise
        if entry is not None:
            self._pending_entries = [e for e in self._pending_entries if e["id"] != entry["id"]]
            self._publish_queue()
            await self._emit(
                "task_started",
                {
                    "id": entry["id"],
                    "priority": entry["priority"],
                    "transcript": entry["transcript"],
                    "pending": len(self._pending_entries),
                },
            )
        task = asyncio.current_task()
        self._active_turn_task = task
        try:
            if priority > PRIORITY_CONTROL:
                await self._duck_for_barge_in()
            return await self._dispatch_plan(plan)
        finally:
            if self._active_turn_task is task:
                self._active_turn_task = None
            await self._gate.release()
            await self._set_duck_level(1.0, "turn_done")

    async def _duck_for_barge_in(self) -> None:
        snap = getattr(self.player, "snapshot", None)
        status = str(getattr(snap, "status", "") or "")
        if status == "playing":
            ratio = float(getattr(self.config.audio, "activation_duck_ratio", 0.28))
        elif status == "speaking":
            ratio = float(getattr(self.config.audio, "barge_in_duck_ratio", 0.35))
        else:
            return
        await self._set_duck_level(ratio, "barge_in")

    async def _dispatch_plan(self, plan: dict[str, Any]) -> dict[str, Any]:
        transcript: str = plan["transcript"]
        raw_pcm: np.ndarray | None = plan["raw_pcm"]
        sample_rate: int = plan["sample_rate"]
        source: str = plan["source"]
        started_at: float = plan["started_at"]
        speaker: SpeakerProfile = plan["speaker"]
        fast: FastAction | None = plan["fast"]

        await self._deliver_due_reminders(speaker)

        extra_context_hint = ""
        if fast is not None:
            self._active_turn_reply_text = ""
            try:
                res = await self._execute_fast_action(
                    fast,
                    transcript,
                    raw_pcm=raw_pcm,
                    sample_rate=sample_rate,
                    speaker=speaker,
                )
            except asyncio.CancelledError:
                reply_text = str(self._active_turn_reply_text or fast.params.get("reply") or "")
                if reply_text:
                    latency_ms = int((time.monotonic() - started_at) * 1000)
                    try:
                        await self.repo.log_dialogue(
                            source=f"{source}:{speaker.kind}",
                            speaker_kind=speaker.kind,
                            speaker_id=speaker.speaker_id,
                            speaker_role=speaker.role,
                            speaker_name=speaker.name,
                            transcript=transcript,
                            route=f"fast:{fast.kind}",
                            reply_text=reply_text,
                            latency_ms=latency_ms,
                            meta={"action": fast.kind, "interrupted": True},
                        )
                        self.memory.remember_turn(transcript, reply_text, source=source)
                    except Exception:
                        logger.exception("Failed to persist interrupted fast turn")
                raise
            finally:
                self._active_turn_reply_text = None
            if res.get("handoff_to_llm"):
                extra_context_hint = str(res.get("context_hint") or "")
            else:
                res.setdefault("conversation_continue", self._should_continue_conversation(res))
                latency_ms = int((time.monotonic() - started_at) * 1000)
                logger.info(
                    "[ROUTE=fast] action=%s speaker=%s latency=%dms",
                    fast.kind,
                    speaker.kind,
                    latency_ms,
                )
                reply_text = str(
                    res.get("reply") or res.get("title") or res.get("action") or ""
                )
                await self.repo.log_dialogue(
                    source=f"{source}:{speaker.kind}",
                    speaker_kind=speaker.kind,
                    speaker_id=speaker.speaker_id,
                    speaker_role=speaker.role,
                    speaker_name=speaker.name,
                    transcript=transcript,
                    route=f"fast:{fast.kind}",
                    reply_text=reply_text,
                    latency_ms=latency_ms,
                    meta={"action": fast.kind},
                )
                self.memory.remember_turn(transcript, reply_text, source=source)
                return res

        self._active_turn_has_tool_calls = False
        await self._set_state("THINKING", "正在思考...")
        speaker_hint = self._build_speaker_hint(speaker)

        # Always share recent room dialogue history regardless of acoustic speaker_kind
        # so F0 pitch jitter (e.g. adult follow-up "随便一首吧" misread as high pitch)
        # NEVER wipes out the LLM's short-term conversation memory!
        history: list[dict[str, Any]] = []
        if self.config.llm.history_turns > 0:
            history = await self.repo.list_dialogue_history(
                speaker_kind=None,
                limit_turns=self.config.llm.history_turns,
                max_age_hours=self.config.llm.history_max_age_hours,
            )

        filler_task: asyncio.Task[None] | None = None
        filler_fade_ev: threading.Event | None = None
        filler_stop_ev: threading.Event | None = None
        filler_kind, filler_delay = self._estimate_filler_plan(transcript)
        if extra_context_hint and not filler_kind:
            filler_kind, filler_delay = "search", 0.45
        if filler_kind is not None:
            filler_task, filler_fade_ev, filler_stop_ev = self._start_thinking_filler(
                filler_kind, filler_delay
            )

        async def _stop_filler() -> None:
            nonlocal filler_task, filler_fade_ev, filler_stop_ev
            if filler_task is not None:
                await self._fade_out_filler(filler_task, filler_fade_ev, filler_stop_ev)
                filler_task = None
                filler_fade_ev = None
                filler_stop_ev = None

        async def _tool_executor(name: str, args: dict[str, Any]) -> dict[str, Any]:
            self._active_turn_has_tool_calls = True
            if name in {
                "play_track",
                "play_weekly_playlist",
                "play_background_music",
                "playback_control",
                "play_animal_sfx",
                "start_animal_game",
                "stop_animal_game",
                "start_recording_mode",
                "stop_recording_mode",
                "conversation_control",
            }:
                # Keep filler running during online search; fade it out right before playback/control starts
                if name != "play_track":
                    await _stop_filler()
            res = await self._execute_llm_tool(
                name,
                args,
                transcript=transcript,
                raw_pcm=raw_pcm,
                sample_rate=sample_rate,
                speaker=speaker,
                before_play=_stop_filler,
            )
            return res

        context_parts: list[str] = []
        if extra_context_hint:
            context_parts.append(extra_context_hint)
        cur_track = getattr(self.player.snapshot, "current_track", None)
        if not cur_track:
            susp = self.memory.get_suspended_media() or self._player_suspended_media()
            if isinstance(susp, dict):
                cur_track = susp.get("current_track")
        if isinstance(cur_track, dict) and cur_track.get("id"):
            context_parts.append(
                f"当前/最近播放曲目：id={cur_track['id']} 歌名=《{cur_track.get('title', '')}》 "
                f"歌手={cur_track.get('author') or '未知'} 分类={cur_track.get('category', '')} "
                f"来源={cur_track.get('source_type', '')}"
            )
        context_hint = "；".join(context_parts)

        llm_call_kwargs: dict[str, Any] = {
            "speaker_hint": speaker_hint,
            "speaker_kind": speaker.kind,
            "history": history,
            "tool_executor": _tool_executor,
        }
        if self._llm_accepts_kwarg("speaker_role"):
            llm_call_kwargs["speaker_role"] = speaker.role or default_role_for_kind(speaker.kind)
            llm_call_kwargs["speaker_name"] = speaker.name
        if context_hint:
            llm_call_kwargs["context_hint"] = context_hint

        try:
            llm_resp = await self.llm.chat_with_tools(transcript, **llm_call_kwargs)
        finally:
            await _stop_filler()
        latency_ms = int((time.monotonic() - started_at) * 1000)
        tool_calls_log = [
            {
                "name": c.name,
                "arguments": c.arguments,
                "result": c.result,
                "round": c.round_index,
                "elapsed_ms": c.elapsed_ms,
            }
            for c in llm_resp.tool_calls
        ]
        logger.info(
            "[ROUTE=llm] speaker=%s model=%s fallback=%s rounds=%s history=%d tools=%s reply=%r latency=%dms",
            speaker.kind,
            llm_resp.model_id,
            llm_resp.used_fallback,
            llm_resp.tool_rounds,
            llm_resp.history_turns,
            [c.name for c in llm_resp.tool_calls],
            llm_resp.reply_text,
            latency_ms,
        )

        playback_started = any(
            (
                c.name in {"play_track", "play_weekly_playlist", "play_background_music"}
                or (c.name == "manage_track" and str(c.arguments.get("action") or "") == "switch_version")
            )
            and isinstance(c.result, dict)
            and bool(c.result.get("ok"))
            for c in llm_resp.tool_calls
        )
        final_reply_text = llm_resp.reply_text
        if playback_started and llm_resp.used_fallback:
            # Do not pollute dialogue history with fallback text when playback already succeeded
            played_title = ""
            for c in reversed(llm_resp.tool_calls):
                if isinstance(c.result, dict) and c.result.get("title"):
                    played_title = str(c.result["title"])
                    break
            final_reply_text = f"已为你播放《{played_title}》。" if played_title else ""
        if not playback_started and not final_reply_text:
            reminder_speech = ""
            for call in reversed(llm_resp.tool_calls):
                if call.name not in {"create_reminder", "manage_reminder"}:
                    continue
                if isinstance(call.result, dict) and call.result.get("speak_text"):
                    reminder_speech = str(call.result["speak_text"])
                    break
            if reminder_speech:
                final_reply_text = reminder_speech
            else:
                failed_tool = next(
                    (
                        c
                        for c in llm_resp.tool_calls
                        if isinstance(c.result, dict) and c.result.get("ok") is False
                    ),
                    None,
                )
                if failed_tool is not None:
                    final_reply_text = self._build_tool_failure_reply(
                        failed_tool.name,
                        failed_tool.arguments,
                        failed_tool.result or {},
                    )
        opencode_call = next(
            (
                c
                for c in reversed(llm_resp.tool_calls)
                if c.name == "delegate_to_opencode_task" and isinstance(c.result, dict)
            ),
            None,
        )
        if opencode_call is not None:
            opencode_speech = str(opencode_call.result.get("speak_text") or "").strip()
            if opencode_speech and (
                opencode_call.result.get("ok") is False
                or opencode_call.result.get("needs_confirmation")
            ):
                final_reply_text = opencode_speech

        drop_marker = is_drop_marker(final_reply_text)
        drop_reason = "llm_drop"
        if speaker.is_toddler and final_reply_text and not drop_marker:
            max_sentences = max(
                1, int(getattr(self.config.companion, "max_reply_sentences", 2))
            )
            if _looks_like_toddler_clarification(final_reply_text):
                now_clar = time.monotonic()
                if (
                    self._last_toddler_clarification_key == source
                    and now_clar - self._last_toddler_clarification_at
                    <= _TODDLER_CLARIFY_WINDOW_SEC
                ):
                    drop_marker = True
                else:
                    final_reply_text = trim_to_toddler_sentences(
                        final_reply_text, max_sentences=1
                    )
                    self._last_toddler_clarification_key = source
                    self._last_toddler_clarification_at = now_clar
            else:
                final_reply_text = trim_to_toddler_sentences(
                    final_reply_text, max_sentences=max_sentences
                )
                if self._last_toddler_clarification_key == source:
                    self._last_toddler_clarification_at = 0.0
        if drop_marker:
            final_reply_text = ""
        if drop_marker and not playback_started:
            await self._log_dropped(
                transcript=transcript,
                source=source,
                speaker_kind=speaker.kind,
                speaker_id=speaker.speaker_id,
                speaker_role=speaker.role,
                speaker_name=speaker.name,
                reason=drop_reason,
                route="llm",
                meta={
                    "model_id": llm_resp.model_id,
                    "history_turns": llm_resp.history_turns,
                    "tool_rounds": llm_resp.tool_rounds,
                },
            )
            await self._set_state(
                "LISTENING"
                if (self.follow_up_active or self.chat_mode_active)
                else "IDLE",
                "已忽略无意义输入",
            )
            return {
                "route": "llm",
                "speaker": speaker.kind,
                "transcript": transcript,
                "reply": "",
                "used_fallback": llm_resp.used_fallback,
                "tools": [],
                "dropped": True,
                "status": "dropped",
                "reason": drop_reason,
                "conversation_continue": True,
            }

        # Persist dialogue and working memory before any playback/speech await so a barge-in
        # or interruption during TTS never drops the turn from short-term conversation history.
        await self.repo.log_dialogue(
            source=f"{source}:{speaker.kind}",
            speaker_kind=speaker.kind,
            speaker_id=speaker.speaker_id,
            speaker_role=speaker.role,
            speaker_name=speaker.name,
            transcript=transcript,
            route="llm",
            reply_text=final_reply_text,
            tool_calls=tool_calls_log,
            latency_ms=latency_ms,
            model_id=llm_resp.model_id,
            used_fallback=llm_resp.used_fallback,
            error=llm_resp.error,
            meta={
                "history_turns": llm_resp.history_turns,
                "tool_rounds": llm_resp.tool_rounds,
                "source": source,
            },
        )
        self.memory.remember_turn(transcript, final_reply_text, source=source)

        if playback_started:
            # Tool already started playback; ensure state is PLAYING_MEDIA (never stuck in THINKING!)
            if self.state != "PLAYING_MEDIA":
                await self._set_state("PLAYING_MEDIA")
        elif final_reply_text:
            await self.speak(final_reply_text)
        elif self.state == "THINKING":
            await self._set_state(
                "PLAYING_MEDIA"
                if self.player.snapshot.status in ("playing", "paused")
                else "IDLE"
            )

        tool_results = [
            {"tool": c.name, "arguments": c.arguments, "result": c.result}
            for c in llm_resp.tool_calls
        ]
        llm_result = {
            "route": "llm",
            "speaker": speaker.kind,
            "speaker_id": speaker.speaker_id,
            "speaker_name": speaker.name,
            "speaker_role": speaker.role,
            "speaker_confidence": round(float(speaker.confidence or 0.0), 4),
            "transcript": transcript,
            "reply": final_reply_text,
            "used_fallback": llm_resp.used_fallback,
            "tools": tool_results,
        }
        for call in llm_resp.tool_calls:
            if not isinstance(call.result, dict):
                continue
            for flag_key in (
                "dismissed",
                "conversation_exit",
                "chat_mode",
                "conversation_mode",
                "entered_chat",
                "continuous_conversation_enabled",
            ):
                if flag_key in call.result:
                    llm_result[flag_key] = call.result[flag_key]
        llm_result["conversation_continue"] = self._should_continue_conversation(llm_result)
        return llm_result

    @staticmethod
    def _build_tool_failure_reply(
        tool_name: str,
        arguments: dict[str, Any],
        result: dict[str, Any],
    ) -> str:
        """Return a short randomized spoken fallback when an action tool fails so the turn never stalls."""
        query = str(result.get("query") or arguments.get("query") or "").strip()
        if tool_name in {"play_background_music", "play_track", "play_weekly_playlist"}:
            target = f"“{query}”" if query else "这首音乐"
            options = [
                f"不好意思，刚才没找到{target}，换个歌名再试试吧。",
                f"没能搜到{target}，可能是音乐源暂时限流了，要不换一首？",
                f"{target}这会儿没找着，换首别的听听吧。",
                f"刚才找{target}没成功，稍后再试或者换一首吧。",
            ]
            return random.choice(options)
        options = [
            "不好意思，刚才这个操作没执行成功，稍后再试试吧。",
            "这个任务刚才没办成，换个说法再让我试试吧。",
            "刚才处理失败了，待会儿再试一次吧。",
        ]
        return random.choice(options)

    def _should_continue_conversation(self, result: dict[str, Any]) -> bool:
        """Return True when a completed turn should re-enter continuous listening."""
        if result.get("dismissed"):
            return False
        if result.get("dropped"):
            return True
        if result.get("chat_mode") or result.get("conversation_mode") == "chat":
            return True
        action = str(result.get("action") or "")
        if action in {
            "start_animal_game",
            "animal_game_stop",
            "play_animal_sfx",
            "stop_recording",
            "start_recording",
            "stop_recording_mode",
            "play_weekly",
            "play_track",
            "play_artist_queue",
            "search_online",
            "toddler_utterance",
            "conversation_dismiss",
            "conversation_exit_chat",
            "conversation_control",
        }:
            if action == "conversation_control" and result.get("chat_mode"):
                return True
            return False
        if self.state in ("PLAYING_MEDIA", "RECORDING_CLIP"):
            return False
        if self.player.snapshot.status in ("playing", "paused"):
            return False
        tools = result.get("tools") or []
        for tool in tools:
            name = str(tool.get("tool") or "")
            if name in {
                "play_weekly_playlist",
                "play_background_music",
                "play_track",
                "start_recording_mode",
                "stop_recording_mode",
                "start_animal_game",
                "stop_animal_game",
                "play_animal_sfx",
            }:
                return False
            if name == "conversation_control":
                tool_res = tool.get("result") if isinstance(tool.get("result"), dict) else {}
                if tool_res.get("dismissed") or tool_res.get("conversation_exit"):
                    return False
                if tool_res.get("chat_mode") or tool_res.get("conversation_mode") == "chat":
                    return True
                tool_action = str(tool_res.get("action") or "")
                if tool_action in ("exit_chat", "dismiss"):
                    return False
                if tool_action == "enter_chat":
                    return True
        if result.get("route") == "llm":
            return bool(result.get("reply"))
        return True

    async def _set_conversation_state(
        self, action: str, *, announce_enter: bool = True
    ) -> dict[str, Any]:
        """Apply enter_chat/exit_chat/dismiss transitions shared by fast path and LLM tools."""
        if action == "enter_chat":
            already_chat = bool(self.chat_mode_active)
            reply = ""
            if not already_chat and announce_enter:
                reply = "好，我在听。"
                await self.speak(reply)
            self.chat_mode_active = True
            self.follow_up_active = True
            return {
                "reply": reply,
                "chat_mode": True,
                "conversation_mode": "chat",
                "conversation_continue": True,
                "entered_chat": True,
            }
        if action == "exit_chat":
            self.chat_mode_active = False
            self.follow_up_active = False
            return {
                "reply": "",
                "dismissed": True,
                "conversation_exit": True,
                "conversation_continue": False,
            }
        if action == "dismiss":
            self.follow_up_active = False
            self.chat_mode_active = False
            if self.config.companion.continuous_conversation_enabled:
                self.config.companion.continuous_conversation_enabled = False
                if self.repo is not None:
                    try:
                        await self.repo.set_settings({"continuous_conversation_enabled": False})
                    except Exception:
                        logger.exception("Failed to persist continuous conversation off")
                await self._emit(
                    "settings_updated",
                    {"settings": {"continuous_conversation_enabled": False}},
                )
            return {
                "reply": "",
                "dismissed": True,
                "conversation_continue": False,
                "continuous_conversation_enabled": False,
            }
        return {"reply": "", "reason": f"unknown_conversation_action:{action}"}

    async def _execute_fast_action(
        self,
        action: FastAction,
        transcript: str,
        *,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
        speaker: SpeakerProfile | None = None,
    ) -> dict[str, Any]:
        kind = action.kind
        params = action.params

        if kind == "conversation_dismiss":
            state_res = await self._set_conversation_state("dismiss")
            reply = random.choice([None, "是！", "喵呜～"])
            if reply:
                await self.speak(reply)
            else:
                await self._set_state("IDLE", "白猫已退下，等待唤醒")
            state_res.pop("reply", None)
            return {
                "route": "fast",
                "action": kind,
                "reply": reply or "",
                **state_res,
            }

        if kind == "conversation_enter_chat":
            state_res = await self._set_conversation_state("enter_chat", announce_enter=True)
            return {
                "route": "fast",
                "action": kind,
                **state_res,
            }

        if kind == "conversation_exit_chat":
            state_res = await self._set_conversation_state("exit_chat")
            return {
                "route": "fast",
                "action": kind,
                **state_res,
            }

        if kind == "start_animal_game":
            res = await self.start_animal_game()
            return {"route": "fast", "action": kind, **res}

        if kind == "animal_game_stop":
            res = await self.stop_animal_game()
            return {"route": "fast", "action": kind, **res}

        if kind == "play_animal_sfx":
            animal = params["animal"]
            res = await self.play_animal_sfx(animal, announce=True)
            return {"route": "fast", "action": kind, **res}

        if kind == "stop_recording":
            moment = await self.stop_recording_mode(announce=True)
            return {"route": "fast", "action": kind, "moment": moment}

        if kind == "start_recording":
            res = await self.start_recording_mode(
                target_track=params.get("matched_track"),
                note=params.get("target_query", ""),
                announce=True,
            )
            return {"route": "fast", "action": kind, **res}

        if kind == "datetime":
            reply = str(params.get("reply") or "")
            if reply:
                await self.speak(reply)
            return {"route": "fast", "action": kind, "reply": reply}

        if kind == "confirm_pending_action":
            return await self._confirm_pending_action(speaker=speaker)

        if kind == "cancel_pending_action":
            pending = self.memory.get_pending_action()
            self.memory.clear_pending_action()
            cancelled_opencode = False
            if pending and pending.get("kind") == "opencode_task":
                task_id = int(pending.get("task_id") or 0)
                if task_id and self.repo is not None:
                    await self.repo.update_opencode_task(
                        task_id,
                        status="cancelled",
                        result_summary="用户取消",
                        finished_at=_local_timestamp(),
                    )
                cancelled_opencode = True
            await self._emit("working_memory", self.memory.to_public_dict())
            reply = "好的，已取消 opencode 任务。" if cancelled_opencode else "好的，先不放了。"
            await self.speak(reply)
            return {
                "route": "fast",
                "action": kind,
                "reply": reply,
                "cancelled": True,
                "opencode": cancelled_opencode,
            }

        if kind == "restart_baimao":
            return await self._trigger_baimao_restart()

        if kind == "resume_suspended_media":
            return await self._resume_suspended_media_action()

        if kind == "playback_control":
            act = params["action"]
            await self._set_duck_level(1.0, "playback_control")
            ctrl_res = await self._apply_playback_control(act)
            if act == "next" and isinstance(ctrl_res, dict) and ctrl_res.get("needs_llm_next"):
                author = str(ctrl_res.get("current_author") or "").strip()
                title = str(ctrl_res.get("current_title") or "").strip()
                hint = (
                    f"用户说“下一首”，但当前队列只有《{title}》一首（歌手：{author or '未知'}），"
                    f"且本地曲库没有该歌手的其他未播歌曲。请勿调用 playback_control(next)，"
                    f"请直接调用 play_track 搜索并播放{author + '的' if author else ''}另一首不同的歌。"
                )
                return {"handoff_to_llm": True, "context_hint": hint}
            await self._set_state(
                "PLAYING_MEDIA"
                if self.player.snapshot.status in ("playing", "paused")
                else "IDLE"
            )
            return {"route": "fast", "action": f"playback:{act}"}

        if kind == "play_weekly":
            weekly = await self.repo.get_weekly_playlist()
            if not weekly:
                await self.speak("本周主听清单还是空的，请先在磨耳朵页面添加几首古诗或儿歌吧。")
                return {"route": "fast", "action": kind, "count": 0}
            await self.speak(f"好的，开始播放本周磨耳朵清单，第一首是{weekly[0]['title']}。")
            self.memory.clear_pending_action()
            await self._clear_suspended_memory()
            await self._set_duck_level(1.0, "play_media")
            await self.player.play_queue(weekly, start_index=0)
            await self._set_state("PLAYING_MEDIA")
            return {"route": "fast", "action": kind, "count": len(weekly)}

        if kind == "play_track":
            track = params["track"]
            prefer = params.get("prefer_mode", "auto")
            res = await self.media_playback.play_track_object(
                track,
                source="local",
                prefer_mode=prefer,
            )
            return {
                "route": "fast",
                "action": kind,
                "track_id": track["id"],
                "title": track["title"],
                "category": res.get("category", ""),
                "source": "local",
            }

        if kind == "play_artist_queue":
            artist_tracks: list[dict[str, Any]] = list(params.get("tracks") or [])
            prefer = params.get("prefer_mode", "auto")
            artist = str(params.get("artist") or "")
            if not artist_tracks:
                await self._set_state("IDLE")
                return {"route": "fast", "action": kind, "count": 0}
            recent_ids = set(self._recent_played_track_ids)
            unplayed = [t for t in artist_tracks if int(t.get("id") or 0) not in recent_ids]
            ordered = unplayed + [t for t in artist_tracks if t not in unplayed]
            self.memory.clear_pending_action()
            await self._clear_suspended_memory()
            await self._set_duck_level(1.0, "play_media")
            self._remember_played_track(ordered[0])
            await self.player.play_queue(ordered, start_index=0, prefer_mode=prefer)
            await self._set_state("PLAYING_MEDIA")
            await self._emit("working_memory", self.memory.to_public_dict())
            return {
                "route": "fast",
                "action": kind,
                "artist": artist,
                "count": len(ordered),
                "track_id": ordered[0].get("id"),
                "title": ordered[0].get("title", ""),
            }

        if kind == "search_online":
            query = params["query"]
            category = params.get("category", "song")
            return await self._search_and_play_online(query, category=category)

        if kind == "toddler_utterance":
            track = params["track"]
            moment = await self._capture_auto_utterance(track, transcript, raw_pcm=raw_pcm, sample_rate=sample_rate)
            child = self.config.companion.child_name
            praise = f"哇，{child}会念{track['title']}啦，真棒！"
            await self.speak(praise)
            self.memory.clear_pending_action()
            await self._clear_suspended_memory()
            await self._set_duck_level(1.0, "play_media")
            await self.player.play_single(track, prefer_mode="auto")
            await self._set_state("PLAYING_MEDIA")
            return {
                "route": "fast",
                "action": kind,
                "track_id": track["id"],
                "title": track["title"],
                "reply": praise,
                "moment": moment,
            }

        await self._set_state("IDLE")
        return {"route": "fast", "action": kind}

    async def _capture_auto_utterance(
        self,
        track: dict[str, Any],
        transcript: str,
        *,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
    ) -> dict[str, Any]:
        clip_path: str | None = None
        duration = 0.0
        if raw_pcm is not None and raw_pcm.size > 0 and self.config.companion.auto_save_utterance_clips:
            saved_path, duration = save_pcm_to_wav(
                raw_pcm, sample_rate, self.config.recordings_dir, prefix=f"utter_{track['id']}"
            )
            clip_path = str(saved_path)

        moment = await self.repo.create_moment(
            moment_type="auto_utterance",
            transcript=transcript,
            track_id=int(track["id"]),
            audio_clip_path=clip_path,
            duration_sec=duration,
            note=f"自动识别宝宝开口：{track['title']}",
        )
        await self._emit("moment_captured", moment)
        return moment

    async def _clear_suspended_memory(self) -> None:
        self.memory.clear_suspended_media()
        restore = getattr(self.player, "restore_suspended_media", None)
        if callable(restore):
            try:
                restore(None)
            except Exception:
                pass

    async def _confirm_pending_action(
        self, speaker: SpeakerProfile | None = None
    ) -> dict[str, Any]:
        pending = self.memory.get_pending_action()
        self.memory.clear_pending_action()
        await self._emit("working_memory", self.memory.to_public_dict())
        if not pending:
            await self._set_state("IDLE")
            return {"route": "fast", "action": "confirm_pending_action", "ok": False}
        if pending.get("kind") == "opencode_task":
            return await self._confirm_opencode_task(pending, speaker=speaker)
        if pending.get("kind") == "play_track":
            track = pending.get("track") or {}
            if not track:
                await self._set_state("IDLE")
                return {"route": "fast", "action": "confirm_pending_action", "ok": False}
            await self._clear_suspended_memory()
            await self._set_duck_level(1.0, "play_media")
            prefer = str(pending.get("prefer_mode") or "auto")
            await self.player.play_single(track, prefer_mode=prefer)
            await self._set_state("PLAYING_MEDIA")
            return {
                "route": "fast",
                "action": "confirm_pending_action",
                "ok": True,
                "track_id": track.get("id"),
                "title": track.get("title", ""),
                "track": track,
            }
        await self._set_state("IDLE")
        return {"route": "fast", "action": "confirm_pending_action", "ok": False}

    # ------------------------------------------------------------------
    # Guarded opencode voice bridge (admin gate + read-back confirmation)
    # ------------------------------------------------------------------

    def _opencode_bridge_cfg(self) -> Any:
        companion = getattr(self.config, "companion", None)
        return getattr(companion, "opencode_bridge", None)

    @staticmethod
    def _opencode_confirm_sentence(
        repo_key: str, task: str, diagnosis_only: bool, no_commit: bool
    ) -> str:
        if diagnosis_only:
            mode = "只诊断、不修改代码"
        elif no_commit:
            mode = "修改代码但不提交 git"
        else:
            mode = "修复代码并本地提交"
        return f"我理解你要修的是：{task}（仓库：{repo_key}，模式：{mode}），对吗？"

    def _check_opencode_admin(
        self,
        speaker: SpeakerProfile | None,
        args: dict[str, Any],
        transcript: str,
    ) -> tuple[bool, str]:
        cfg = self._opencode_bridge_cfg()
        configured_pass = str(getattr(cfg, "passphrase", "") or "")
        provided_pass = str(args.get("passphrase") or "").strip()
        if configured_pass:
            if provided_pass and secrets.compare_digest(
                provided_pass.encode("utf-8"), configured_pass.encode("utf-8")
            ):
                return True, "passphrase"
            if not provided_pass and transcript:
                if configured_pass in transcript and (
                    "口令" in transcript or "暗号" in transcript
                ):
                    return True, "passphrase"
        if speaker is None:
            return False, "no_speaker"
        role_cat = normalize_speaker_role(speaker.role) or normalize_speaker_role(speaker.kind)
        if speaker.is_toddler or role_cat == "child":
            return False, "child_speaker"
        admin_ids: set[int] = set()
        for raw_id in getattr(cfg, "admin_speaker_ids", []) or []:
            try:
                admin_ids.add(int(raw_id))
            except (TypeError, ValueError):
                continue
        if admin_ids:
            if speaker.speaker_id is not None and int(speaker.speaker_id) in admin_ids:
                return True, "admin_speaker_id"
            return False, "not_admin_speaker"
        allowed_roles: set[str] = set()
        for raw_role in getattr(cfg, "admin_roles", []) or []:
            mapped = normalize_speaker_role(str(raw_role))
            if mapped:
                allowed_roles.add(mapped)
        if role_cat and role_cat in allowed_roles:
            return True, f"admin_role:{role_cat}"
        return False, "not_admin_role"

    async def _opencode_is_busy(self) -> bool:
        if self._opencode_active_task_id is not None:
            return True
        if self.repo is None:
            return False
        try:
            active = await self.repo.get_active_opencode_task()
        except Exception:
            active = None
        return active is not None

    def _match_opencode_control_action(self, transcript: str) -> FastAction | None:
        cleaned = clean_text(transcript)
        if not cleaned:
            return None
        pending = self.memory.get_pending_action()
        if pending and pending.get("kind") == "opencode_task":
            if _OPENCODE_CANCEL_RE.match(cleaned):
                return FastAction(kind="cancel_pending_action")
            if _OPENCODE_CONFIRM_RE.match(cleaned):
                return FastAction(kind="confirm_pending_action")
        if _OPENCODE_RESTART_RE.match(cleaned):
            return FastAction(kind="restart_baimao")
        return None

    async def _expire_opencode_pending_action(self) -> bool:
        cfg = self._opencode_bridge_cfg()
        timeout_sec = float(getattr(cfg, "confirm_timeout_sec", 60.0))
        expired = False
        pending = self.memory.get_pending_action()
        if pending and pending.get("kind") == "opencode_task":
            created = float(pending.get("created_monotonic") or 0.0)
            if created <= 0.0 or time.monotonic() - created > timeout_sec:
                self.memory.clear_pending_action()
                task_id = int(pending.get("task_id") or 0)
                if task_id and self.repo is not None:
                    await self.repo.update_opencode_task(
                        task_id,
                        status="cancelled",
                        result_summary="确认超时，已自动取消",
                        finished_at=_local_timestamp(),
                    )
                expired = True
                await self._emit("working_memory", self.memory.to_public_dict())
        if self.repo is not None:
            try:
                rows = await self.repo.list_opencode_tasks(
                    limit=20, status="pending_confirmation"
                )
            except Exception:
                rows = []
            for row in rows:
                created_at = str(row.get("created_at") or "").strip()
                if not created_at:
                    continue
                try:
                    created_dt = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
                if (datetime.now() - created_dt).total_seconds() > timeout_sec:
                    await self.repo.update_opencode_task(
                        int(row["id"]),
                        status="cancelled",
                        result_summary="确认超时，已自动取消",
                        finished_at=_local_timestamp(),
                    )
                    expired = True
        return expired

    async def _handle_delegate_opencode_task(
        self,
        args: dict[str, Any],
        speaker: SpeakerProfile | None,
        transcript: str,
    ) -> dict[str, Any]:
        cfg = self._opencode_bridge_cfg()
        if cfg is None or not bool(getattr(cfg, "enabled", False)):
            return {
                "ok": False,
                "error": "opencode_bridge_disabled",
                "speak_text": "opencode 语音桥没有开启，暂时不能改代码。",
            }
        repo_key = str(args.get("repo") or "").strip()
        repos = dict(getattr(cfg, "repos", {}) or {})
        repo_path_raw = str(repos.get(repo_key) or "").strip() if repo_key else ""
        if not repo_key or not repo_path_raw:
            return {
                "ok": False,
                "error": "repo_not_allowed",
                "repo": repo_key,
                "speak_text": f"仓库“{repo_key or '未指定'}”不在允许列表里，不能执行。",
            }
        allowed, admin_reason = self._check_opencode_admin(speaker, args, transcript)
        if not allowed:
            logger.info(
                "[OPENCODE] rejected non-admin request reason=%s speaker_id=%s role=%s",
                admin_reason,
                getattr(speaker, "speaker_id", None),
                getattr(speaker, "role", ""),
            )
            return {
                "ok": False,
                "error": "not_admin",
                "reason": admin_reason,
                "speak_text": "只有管理员经过确认后，才能让 opencode 修改代码。",
            }
        if await self._opencode_is_busy():
            return {
                "ok": False,
                "error": "opencode_busy",
                "speak_text": "opencode 正在执行上一个任务，请等它完成后再试。",
            }
        task = str(args.get("task") or args.get("description") or "").strip()
        if not task:
            return {
                "ok": False,
                "error": "empty_task",
                "speak_text": "要修什么还没说清楚，请再说一次。",
            }
        task = task[:1000]
        diagnosis_only = bool(args.get("diagnosis_only", False))
        no_commit = bool(args.get("no_commit", False))

        existing_pending = self.memory.get_pending_action()
        if existing_pending and existing_pending.get("kind") == "opencode_task":
            old_id = int(existing_pending.get("task_id") or 0)
            if old_id and self.repo is not None:
                await self.repo.update_opencode_task(
                    old_id,
                    status="cancelled",
                    result_summary="被新的 opencode 请求覆盖",
                    finished_at=_local_timestamp(),
                )

        repo_path = str(self.config.resolve_path(repo_path_raw))
        confirm_text = self._opencode_confirm_sentence(
            repo_key, task, diagnosis_only, no_commit
        )
        task_id = await self.repo.create_opencode_task(
            requester_speaker_id=speaker.speaker_id if speaker else None,
            requester_role=speaker.role if speaker else "",
            requester_name=speaker.name if speaker else "",
            requester_kind=speaker.kind if speaker else "",
            transcript=transcript or "",
            task=task,
            confirmation_text=confirm_text,
            repo_key=repo_key,
            repo_path=repo_path,
            diagnosis_only=diagnosis_only,
            no_commit=no_commit,
            status="pending_confirmation",
        )
        self.memory.set_pending_action(
            {
                "kind": "opencode_task",
                "task_id": task_id,
                "repo": repo_key,
                "repo_path": repo_path,
                "task": task,
                "diagnosis_only": diagnosis_only,
                "no_commit": no_commit,
                "transcript": transcript,
                "speaker_id": speaker.speaker_id if speaker else None,
                "speaker_role": speaker.role if speaker else "",
                "speaker_name": speaker.name if speaker else "",
                "created_monotonic": time.monotonic(),
            }
        )
        await self._emit("working_memory", self.memory.to_public_dict())
        await self._emit(
            "opencode_task_pending",
            {
                "task_id": task_id,
                "repo": repo_key,
                "task": task,
                "diagnosis_only": diagnosis_only,
                "no_commit": no_commit,
                "confirmation_text": confirm_text,
            },
        )
        return {
            "ok": True,
            "status": "pending_confirmation",
            "needs_confirmation": True,
            "task_id": task_id,
            "repo": repo_key,
            "task": task,
            "diagnosis_only": diagnosis_only,
            "no_commit": no_commit,
            "confirmation_text": confirm_text,
            "speak_text": confirm_text,
        }

    async def _confirm_opencode_task(
        self,
        pending: dict[str, Any],
        *,
        speaker: SpeakerProfile | None = None,
    ) -> dict[str, Any]:
        task_id = int(pending.get("task_id") or 0)
        repo_key = str(pending.get("repo") or "")
        task = str(pending.get("task") or "")

        async def _reject(reason: str, reply: str, error: str) -> dict[str, Any]:
            if task_id and self.repo is not None:
                await self.repo.update_opencode_task(
                    task_id,
                    status="cancelled",
                    result_summary=reason,
                    finished_at=_local_timestamp(),
                )
            await self.speak(reply)
            return {
                "route": "fast",
                "action": "confirm_pending_action",
                "ok": False,
                "task_id": task_id,
                "error": error,
                "reply": reply,
            }

        if speaker is not None:
            role_cat = normalize_speaker_role(speaker.role) or normalize_speaker_role(
                speaker.kind
            )
            if speaker.is_toddler or role_cat == "child":
                return await _reject(
                    "儿童确认被拒绝",
                    "opencode 任务只能由家里的大人确认。",
                    "child_confirm_rejected",
                )

        cfg = self._opencode_bridge_cfg()
        if cfg is None or not bool(getattr(cfg, "enabled", False)):
            return await _reject(
                "opencode 语音桥已关闭",
                "opencode 语音桥没有开启，任务已取消。",
                "opencode_bridge_disabled",
            )
        repos = dict(getattr(cfg, "repos", {}) or {})
        repo_path_raw = str(repos.get(repo_key) or "").strip() if repo_key else ""
        if not repo_key or not repo_path_raw:
            return await _reject(
                f"仓库 {repo_key} 已不在允许列表",
                f"仓库“{repo_key}”不在允许列表里，任务已取消。",
                "repo_not_allowed",
            )
        if await self._opencode_is_busy():
            return await _reject(
                "已有任务在运行，确认被拒绝",
                "opencode 正在执行上一个任务，请等它完成后再试。",
                "opencode_busy",
            )
        repo_path = str(pending.get("repo_path") or self.config.resolve_path(repo_path_raw))
        if self.repo is not None:
            await self.repo.update_opencode_task(
                task_id,
                status="running",
                repo_path=repo_path,
                confirmed_at=_local_timestamp(),
            )
        self._opencode_active_task_id = task_id
        task_key = f"opencode:{task_id}"
        run_pending = dict(pending)
        run_pending["repo_path"] = repo_path
        handle = asyncio.create_task(
            self._run_opencode_task_bg(task_id, run_pending),
            name=f"baimao-opencode-{task_id}",
        )
        self._background_tasks[task_key] = handle
        handle.add_done_callback(lambda _t, key=task_key: self._background_tasks.pop(key, None))
        self.memory.background_tasks[task_key] = BackgroundTaskRecord(
            id=task_key,
            label=f"opencode：{task[:24]}",
            status="running",
        )
        await self._emit("working_memory", self.memory.to_public_dict())
        await self._emit(
            "opencode_task_started",
            {"task_id": task_id, "repo": repo_key, "task": task},
        )
        reply = "好的，已交给 opencode 处理，完成后我会告诉你。"
        await self.speak(reply)
        return {
            "route": "fast",
            "action": "confirm_pending_action",
            "ok": True,
            "task_id": task_id,
            "status": "running",
            "reply": reply,
        }

    @staticmethod
    def _format_opencode_completion_speech(
        *,
        status: str,
        summary: str,
        repo_key: str,
        task: str,
        changed_files: list[str],
        tests_passed: bool | None,
    ) -> str:
        if status == "succeeded":
            detail = summary or "任务已完成"
            if tests_passed is True and "测试通过" not in detail:
                detail += "，测试通过"
            elif tests_passed is False and "测试未通过" not in detail:
                detail += "，测试未通过"
            return f"opencode 任务完成了：{detail}。需要重启白猫的话，请明确说“重启白猫”。"
        if status == "timeout":
            return f"opencode 任务超时了：{summary or '执行超时'}。"
        return f"opencode 任务失败：{summary or task or repo_key}。"

    async def _run_opencode_task_bg(self, task_id: int, pending: dict[str, Any]) -> None:
        cfg = self._opencode_bridge_cfg()
        repo_key = str(pending.get("repo") or "")
        repo_path = str(pending.get("repo_path") or "")
        task = str(pending.get("task") or "")
        diagnosis_only = bool(pending.get("diagnosis_only", False))
        no_commit = bool(pending.get("no_commit", False))
        log_path = self.config.data_path / "logs" / f"opencode_task_{task_id}.log"
        try:
            raw_result = await self.opencode_runner(
                repo_path=repo_path,
                task=task,
                repo_key=repo_key,
                diagnosis_only=diagnosis_only,
                no_commit=no_commit,
                command=str(getattr(cfg, "command", "opencode") or "opencode"),
                timeout_sec=float(getattr(cfg, "timeout_sec", 300.0)),
                log_path=str(log_path),
                worktree_root=str(self.config.data_path / "opencode_worktrees"),
                branch_prefix=str(
                    getattr(cfg, "branch_prefix", "baimao/opencode") or "baimao/opencode"
                ),
            )
            result = (
                raw_result
                if isinstance(raw_result, dict)
                else {
                    "ok": False,
                    "status": "failed",
                    "summary": "opencode 返回了无法解析的结果",
                }
            )
        except asyncio.CancelledError:
            if task_id and self.repo is not None:
                try:
                    await self.repo.update_opencode_task(
                        task_id,
                        status="cancelled",
                        result_summary="任务被中断",
                        finished_at=_local_timestamp(),
                    )
                except Exception:
                    pass
            self._opencode_active_task_id = None
            raise
        except Exception as exc:
            logger.warning("opencode task runner failed: %s", exc)
            result = {
                "ok": False,
                "status": "failed",
                "summary": f"opencode 任务执行异常：{exc}",
                "error": type(exc).__name__,
                "changed_files": [],
                "tests_passed": None,
                "log_path": str(log_path),
            }

        status = str(result.get("status") or ("succeeded" if result.get("ok") else "failed"))
        if status not in ("succeeded", "failed", "timeout"):
            status = "succeeded" if result.get("ok") else "failed"
        summary = str(result.get("summary") or "").strip()
        if not summary:
            summary = "任务已完成" if status == "succeeded" else "opencode 任务失败"
        error = str(result.get("error") or "")
        changed_files = [str(f) for f in (result.get("changed_files") or [])]
        tests_passed = result.get("tests_passed")
        if tests_passed is not None:
            tests_passed = bool(tests_passed)
        log_path_str = str(result.get("log_path") or log_path)
        finished_at = _local_timestamp()
        if task_id and self.repo is not None:
            try:
                await self.repo.update_opencode_task(
                    task_id,
                    status=status,
                    result_summary=summary,
                    error=error,
                    changed_files=changed_files,
                    tests_passed=tests_passed,
                    log_path=log_path_str,
                    finished_at=finished_at,
                )
            except Exception:
                logger.exception("Failed to persist opencode task result")
        task_key = f"opencode:{task_id}"
        self.memory.background_tasks[task_key] = BackgroundTaskRecord(
            id=task_key,
            label=f"opencode：{task[:24]}",
            status="done" if status == "succeeded" else "failed",
            result={"status": status, "summary": summary},
            error=error,
        )
        notify_text = self._format_opencode_completion_speech(
            status=status,
            summary=summary,
            repo_key=repo_key,
            task=task,
            changed_files=changed_files,
            tests_passed=tests_passed,
        )
        self.memory.add_notification(
            {
                "type": "opencode_task",
                "task_id": task_id,
                "status": status,
                "summary": summary,
                "ok": status == "succeeded",
                "speak_text": notify_text,
                "at": time.time(),
            }
        )
        await self._emit(
            "opencode_task_finished",
            {
                "task_id": task_id,
                "ok": status == "succeeded",
                "status": status,
                "repo": repo_key,
                "task": task,
                "summary": summary,
                "changed_files": changed_files,
                "tests_passed": tests_passed,
                "log_path": log_path_str,
                "speak_text": notify_text,
            },
        )
        self._schedule_notification_speech(notify_text)
        self._opencode_active_task_id = None
        await self._emit("working_memory", self.memory.to_public_dict())

    def _find_restart_script(self) -> Path | None:
        root = getattr(self.config, "project_root", None)
        if root is None:
            return None
        candidates = [
            Path(root) / "scripts" / "restart.sh",
            Path(root) / "restart.sh",
            Path(root) / "scripts" / "restart.bat",
            Path(root) / "restart.bat",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return None

    async def _trigger_baimao_restart(self) -> dict[str, Any]:
        await self._emit("restart_requested", {"source": "voice_explicit"})
        invoked = False
        error = ""
        callback = self.restart_callback
        if callable(callback):
            try:
                outcome = callback()
                if inspect.isawaitable(outcome):
                    await outcome
                invoked = True
            except Exception as exc:
                error = str(exc)
                logger.warning("Restart callback failed: %s", exc)
        else:
            script = self._find_restart_script()
            if script is not None:
                try:
                    argv = (
                        ("bash", str(script))
                        if script.suffix.lower() == ".sh"
                        else (str(script),)
                    )
                    await asyncio.create_subprocess_exec(
                        *argv,
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    invoked = True
                except Exception as exc:
                    error = str(exc)
                    logger.warning("Failed to launch restart script: %s", exc)
            else:
                error = "restart_script_not_found"
        if invoked:
            reply = "好的，正在重启白猫，请稍等。"
        else:
            reply = "没找到可用的重启流程，无法重启白猫。"
            await self._emit(
                "system_error", {"code": "restart_unavailable", "message": reply}
            )
        await self.speak(reply)
        return {
            "route": "fast",
            "action": "restart_baimao",
            "ok": invoked,
            "reply": reply,
            "error": error,
        }

    async def wait_for_opencode_tasks(self, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            bg = [t for t in self._background_tasks.values() if not t.done()]
            notif = [t for t in self._notification_tasks if not t.done()]
            if bg or notif or self._opencode_active_task_id is not None:
                pending = [*bg, *notif]
                if pending:
                    await asyncio.wait(
                        pending, timeout=max(0.01, deadline - time.monotonic())
                    )
                else:
                    await asyncio.sleep(0.01)
                continue
            return

    async def _resume_suspended_media_action(self) -> dict[str, Any]:
        media = self.memory.get_suspended_media()
        player_media = self._player_suspended_media()
        restore = getattr(self.player, "restore_suspended_media", None)
        if not player_media and media and callable(restore):
            try:
                restore(media)
            except Exception:
                pass
        resume = getattr(self.player, "resume_suspended", None)
        res = None
        if callable(resume):
            try:
                res = await resume()
            except Exception:
                res = None
        if not res:
            await self.speak("刚才没有暂停的音乐哦。")
            return {
                "route": "fast",
                "action": "resume_suspended_media",
                "ok": False,
                "reply": "刚才没有暂停的音乐哦。",
            }
        self.memory.clear_suspended_media()
        await self._set_duck_level(1.0, "resume_media")
        await self._emit("working_memory", self.memory.to_public_dict())
        await self._set_state("PLAYING_MEDIA")
        track = res.get("track") or {}
        return {
            "route": "fast",
            "action": "resume_suspended_media",
            "ok": True,
            "resumed": True,
            "track_id": track.get("id"),
            "title": track.get("title", ""),
            "position_sec": res.get("position_sec", 0.0),
            "track": track,
        }

    async def _search_and_play_online(
        self,
        query: str,
        *,
        author: str = "",
        category: str = "song",
        announce: bool = True,
        exclude_urls: set[str] | None = None,
        before_play: Callable[[], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Fast-path online search wrapper: delegate acquisition/playback to MediaPlaybackService."""
        if not self.config.media.enable_bilibili_search:
            if before_play is not None:
                await before_play()
            await self.speak(f"本地曲库还没有{query}，可以先上传进来哦。")
            return {"ok": False, "route": "fast", "action": "search_disabled", "query": query}

        if announce:
            await self.speak(f"马上帮你找{query}，请稍等两秒钟。")
        result = await self.media_playback.play_track(
            query=query,
            author=author,
            category=category,
            prefer_mode="audio",
            allow_local=False,
            exclude_urls=exclude_urls,
            before_play=before_play,
        )
        if result.get("ok"):
            result.setdefault("route", "fast")
            result.setdefault("action", "search_cached_and_played")
            result.setdefault("query", query)
            return result
        if before_play is not None:
            await before_play()
        reason = str(result.get("reason") or "")
        if reason == "search_error":
            await self.speak(f"网络有点卡顿，待会儿再帮你找{query}吧。")
            action = "search_error"
        elif reason == "search_disabled":
            await self.speak(f"本地曲库还没有{query}，可以先上传进来哦。")
            action = "search_disabled"
        else:
            await self.speak(f"没有找到其他合适版本的{query}，我们换一首试试吧。")
            action = "search_not_found"
        failure = {
            "ok": False,
            "route": "fast",
            "action": action,
            "query": query,
            "category": category,
            "reason": reason,
        }
        if result.get("error"):
            failure["error"] = result["error"]
        return failure

    def _schedule_notification_speech(
        self, text: str, *, pending_task_id: str | None = None
    ) -> None:
        if not text:
            return

        async def _deliver() -> None:
            await self._gate.acquire(PRIORITY_NOTIFICATION)
            task = asyncio.current_task()
            self._active_turn_task = task
            try:
                if pending_task_id is not None:
                    pending = self.memory.get_pending_action()
                    if not pending or pending.get("task_id") != pending_task_id:
                        return
                await self.speak(text)
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.debug("Notification speech failed: %s", exc)
            finally:
                if self._active_turn_task is task:
                    self._active_turn_task = None
                await self._gate.release()

        task = asyncio.create_task(_deliver(), name="baimao-notify")
        self._notification_tasks.add(task)
        task.add_done_callback(self._notification_tasks.discard)

    async def _smart_next_track(self) -> dict[str, Any]:
        """Advance to next track without looping a 1-track queue onto itself.

        If the queue has >1 track, advance normally. If it has <=1 track, look for other
        local tracks by the same author (building a multi-track queue), or signal needs_llm_next
        so the LLM can fetch another song by the same artist instead of replaying the same song.
        """
        snap = self.player.snapshot
        if len(snap.queue) > 1:
            nxt = await self.player.next_track()
            self._remember_played_track(nxt)
            return {
                "ok": True,
                "switched": True,
                "title": str((nxt or {}).get("title") or ""),
            }

        cur_track = snap.current_track
        if not cur_track:
            susp = self.memory.get_suspended_media() or self._player_suspended_media()
            if isinstance(susp, dict):
                cur_track = susp.get("current_track")

        if not isinstance(cur_track, dict):
            return {"ok": False, "needs_llm_next": True, "current_title": "", "current_author": ""}

        try:
            cur_id = int(cur_track.get("id") or 0)
        except (TypeError, ValueError):
            cur_id = 0
        cur_author = str(cur_track.get("author") or "").strip()
        cur_title = str(cur_track.get("title") or "").strip()
        cur_cat = str(cur_track.get("category") or "").strip()

        all_tracks = await self.repo.list_tracks()
        recent_ids = set(self._recent_played_track_ids)

        def _is_playable_other(t: dict[str, Any]) -> bool:
            try:
                tid = int(t.get("id") or 0)
            except (TypeError, ValueError):
                return False
            if tid <= 0 or tid == cur_id:
                return False
            if t.get("audio_path"):
                p = self.config.resolve_data_file(t.get("audio_path"))
                return p is not None and p.exists()
            return t.get("category") == "poem" and bool(t.get("lyrics_text"))

        # Priority 1: same author in local library
        if cur_author:
            author_low = cur_author.lower()
            same_author = [
                t
                for t in all_tracks
                if _is_playable_other(t)
                and (
                    author_low in str(t.get("author") or "").strip().lower()
                    or str(t.get("author") or "").strip().lower() in author_low
                )
                and str(t.get("author") or "").strip() != ""
            ]
            if same_author:
                unplayed = [t for t in same_author if int(t.get("id") or 0) not in recent_ids]
                ordered = unplayed + [t for t in same_author if t not in unplayed]
                queue_tracks = ordered + [cur_track]
                nxt = await self.player.play_queue(queue_tracks, start_index=0, prefer_mode="auto")
                self._remember_played_track(nxt)
                return {
                    "ok": True,
                    "switched": True,
                    "source": "same_author_local",
                    "title": str((nxt or {}).get("title") or ""),
                    "author": cur_author,
                }
            # Same author has no other local songs -> hand off to LLM to fetch another song by this author!
            return {
                "ok": False,
                "needs_llm_next": True,
                "current_title": cur_title,
                "current_author": cur_author,
            }

        # Priority 2: no author specified -> another local track in the same category
        same_cat = [
            t
            for t in all_tracks
            if _is_playable_other(t) and (not cur_cat or t.get("category") == cur_cat)
        ]
        if same_cat:
            unplayed = [t for t in same_cat if int(t.get("id") or 0) not in recent_ids]
            ordered = unplayed + [t for t in same_cat if t not in unplayed]
            queue_tracks = ordered + [cur_track]
            nxt = await self.player.play_queue(queue_tracks, start_index=0, prefer_mode="auto")
            self._remember_played_track(nxt)
            return {
                "ok": True,
                "switched": True,
                "source": "same_category_local",
                "title": str((nxt or {}).get("title") or ""),
            }

        return {
            "ok": False,
            "needs_llm_next": True,
            "current_title": cur_title,
            "current_author": cur_author,
        }

    async def _apply_playback_control(self, action: str) -> dict[str, Any] | None:
        if action in ("stop", "next", "prev", "replay"):
            self.memory.clear_pending_action()
        if action == "pause":
            await self.player.pause()
        elif action == "resume":
            snap = getattr(self.player, "snapshot", None)
            if getattr(snap, "status", "") == "suspended" or (
                self.memory.get_suspended_media()
                and getattr(snap, "status", "") != "paused"
            ):
                await self._resume_suspended_media_action()
            else:
                await self.player.resume()
        elif action == "stop":
            self.memory.clear_suspended_media()
            await self.player.interrupt()
        elif action == "next":
            await self._clear_suspended_memory()
            return await self._smart_next_track()
        elif action == "prev":
            await self._clear_suspended_memory()
            await self.player.prev_track()
        elif action == "replay":
            await self._clear_suspended_memory()
            await self.player.replay_current()
        elif action == "repeat_one":
            self.player.set_repeat_mode("repeat_one")
            await self.speak("已开启单曲循环。")
        elif action == "list_loop":
            self.player.set_repeat_mode("list_loop")
            await self.speak("已开启列表循环。")
        elif action == "repeat_off":
            self.player.set_repeat_mode("off")
            await self.speak("已关闭循环播放。")
        elif action == "volume_up":
            self.player.adjust_volume(+0.10)
        elif action == "volume_down":
            self.player.adjust_volume(-0.10)
        return None

    async def _execute_llm_tool(
        self,
        name: str,
        args: dict[str, Any],
        *,
        transcript: str,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
        speaker: SpeakerProfile | None = None,
        before_play: Callable[[], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        if name == "playback_control":
            act = str(args.get("action") or "pause")
            if is_playback_question_or_meta(transcript):
                return {
                    "ok": False,
                    "action": act,
                    "reason": "not_explicit_playback_command",
                    "hint": "用户在提问/讨论，不要调用播放控制，请直接用中文口语回答",
                }
            await self._set_duck_level(1.0, "playback_control")
            ctrl_res = await self._apply_playback_control(act)
            if act == "next" and isinstance(ctrl_res, dict) and ctrl_res.get("needs_llm_next"):
                return {
                    "ok": False,
                    "action": "next",
                    "reason": "single_track_queue_no_other_local",
                    "current_title": ctrl_res.get("current_title", ""),
                    "current_author": ctrl_res.get("current_author", ""),
                    "hint": "当前队列只有这一首且本地没有该歌手的其他未播歌曲，请直接调用 play_track 播放另一首不同的歌。",
                }
            await self._set_state(
                "PLAYING_MEDIA"
                if self.player.snapshot.status in ("playing", "paused")
                else "IDLE"
            )
            return {"ok": True, "action": act, **(ctrl_res if isinstance(ctrl_res, dict) else {})}

        if name == "play_background_music":
            query = str(args.get("query") or "").strip()
            return await self.media_playback.play_background_music(
                query,
                before_play=before_play,
            )

        if name == "play_weekly_playlist":
            weekly = await self.repo.get_weekly_playlist()
            if weekly:
                if before_play is not None:
                    await before_play()
                self.memory.clear_pending_action()
                await self._clear_suspended_memory()
                await self._set_duck_level(1.0, "play_media")
                self._remember_played_track(weekly[0])
                await self.player.play_queue(weekly, start_index=0)
                await self._set_state("PLAYING_MEDIA")
                return {"ok": True, "count": len(weekly)}
            return {"ok": False, "reason": "empty_weekly"}

        if name == "play_track":
            query = str(args.get("query") or "").strip()
            author = str(args.get("author") or "").strip()
            prefer = str(args.get("prefer_mode") or "auto")
            category = str(args.get("category") or "").strip().lower()
            return await self.media_playback.play_track(
                query=query,
                author=author,
                category=category,
                prefer_mode=prefer,
                before_play=before_play,
            )

        if name == "manage_track":
            return await self._handle_manage_track_tool(args, before_play=before_play)

        if name == "delegate_to_opencode_task":
            return await self._handle_delegate_opencode_task(args, speaker, transcript)

        if name == "create_reminder":
            return await self._handle_create_reminder_tool(args, speaker)

        if name == "manage_reminder":
            return await self._handle_manage_reminder_tool(args, speaker)

        if name == "record_toddler_utterance":
            if speaker and speaker.is_adult:
                return {"ok": False, "reason": "ignored_adult_speaker"}
            title = str(args.get("title") or "").strip()
            matched = (
                await self.library.find_best_match(title, min_score=0.72, intent="recite_match")
                if title
                else None
            )
            if matched:
                moment = await self._capture_auto_utterance(
                    matched.track,
                    str(args.get("transcript") or transcript),
                    raw_pcm=raw_pcm,
                    sample_rate=sample_rate,
                )
                return {"ok": True, "moment_id": moment["id"], "title": matched.track["title"]}
            return {"ok": False, "reason": "track_not_found"}

        if name == "start_recording_mode":
            title = str(args.get("target_title") or "").strip()
            matched = (
                await self.library.find_best_match(title, min_score=0.60, intent="named_play")
                if title
                else None
            )
            await self._clear_suspended_memory()
            return await self.start_recording_mode(
                target_track=matched.track if matched else None,
                note=title,
                announce=False,
            )

        if name == "play_animal_sfx":
            animal_q = str(args.get("animal") or "").strip()
            matched_animal = self.sfx.match_animal(animal_q)
            if matched_animal:
                return await self.play_animal_sfx(matched_animal, announce=False)
            return {"ok": False, "reason": "animal_not_found"}

        if name == "start_animal_game":
            return await self.start_animal_game()

        if name == "stop_animal_game":
            res = await self.stop_animal_game()
            return {"action": "animal_game_stop", **res}

        if name == "stop_recording_mode":
            moment = await self.stop_recording_mode(announce=False)
            return {
                "ok": moment is not None,
                "action": "stop_recording",
                "saved": moment is not None,
                "moment": moment,
            }

        if name == "conversation_control":
            control_action = str(args.get("action") or "").strip().lower()
            if control_action not in {"enter_chat", "exit_chat", "dismiss"}:
                return {"ok": False, "reason": f"unknown_conversation_action:{control_action}"}
            state_res = await self._set_conversation_state(
                control_action, announce_enter=False
            )
            return {"ok": True, "action": control_action, **state_res}

        if name == "get_weather":
            city = str(args.get("city") or "").strip()
            days = args.get("days", 1)
            return await fetch_weather(
                city,
                default_city=self.config.llm.default_city,
                days=days,
                timeout=self.config.llm.search_timeout_sec,
            )

        if name == "web_search":
            if not self.config.llm.web_search_enabled:
                return {"ok": False, "error": "web_search_disabled"}
            return await web_search(
                str(args.get("query") or ""),
                max_results=args.get("max_results", 4),
                provider=self.config.llm.search_provider,
                tavily_api_key=self.config.llm.tavily_api_key,
                timeout=self.config.llm.search_timeout_sec,
            )

        if name == "get_local_status":
            snap = self.player.snapshot
            track = snap.current_track or {}
            weekly = await self.repo.get_weekly_playlist()
            stats = await self.repo.get_stats_summary(days=1)
            return {
                "ok": True,
                "now": format_now_for_prompt(),
                "playback": {
                    "status": snap.status,
                    "mode": snap.mode,
                    "current_title": str(track.get("title") or ""),
                    "current_category": str(track.get("category") or ""),
                    "queue_length": len(snap.queue),
                    "repeat_mode": snap.repeat_mode,
                    "volume": round(self.player.volume, 2),
                },
                "weekly_playlist": {
                    "count": len(weekly),
                    "titles": [str(t.get("title") or "") for t in weekly[:30]],
                },
                "today": {
                    "effective_plays": int(stats.get("recent_effective_plays") or 0),
                    "listened_minutes": float(stats.get("recent_listened_minutes") or 0.0),
                    "toddler_moments": int(stats.get("recent_moments") or 0),
                },
            }

        return {"ok": False, "reason": f"unknown_tool:{name}"}


    async def _deliver_due_reminders(self, speaker: SpeakerProfile | None) -> list[dict[str, Any]]:
        """Announce due/overdue reminders once per adult day before handling the turn."""
        if speaker is None or not speaker.is_adult:
            return []
        cfg = getattr(self.config, "reminders", None)
        if cfg is not None and not getattr(cfg, "enabled", True):
            return []
        service = getattr(self, "reminders", None)
        if service is None or self.repo is None:
            return []
        now = service.now()
        try:
            claims = await service.claim_due_reminders_for_adult_turn(
                now=now,
                today_key=now.strftime("%Y-%m-%d"),
            )
        except Exception:
            logger.exception("Failed to claim due reminders")
            return []
        if not claims:
            return []
        text = service.format_claims_text(claims, now=now)
        try:
            await self.speak(text)
        except asyncio.CancelledError:
            await self._rollback_reminder_claims(claims)
            raise
        except Exception:
            logger.warning("Reminder delivery failed; rolling back sent markers", exc_info=True)
            await self._rollback_reminder_claims(claims)
            return []
        reminder_ids = [int(c["reminder"]["id"]) for c in claims]
        self.memory.set_last_reminded_reminders(reminder_ids)
        await self._emit(
            "reminders_delivered",
            {
                "text": text,
                "reminder_ids": reminder_ids,
                "items": [
                    {
                        "id": int(c["reminder"]["id"]),
                        "title": str(c["reminder"].get("title") or ""),
                        "due_date": str(c["reminder"].get("due_date") or ""),
                        "kind": str(c.get("kind") or ""),
                    }
                    for c in claims
                ],
            },
        )
        logger.info(
            "[REMINDER] delivered ids=%s text=%r",
            reminder_ids,
            text,
        )
        return claims

    async def _rollback_reminder_claims(self, claims: list[dict[str, Any]]) -> None:
        service = getattr(self, "reminders", None)
        if service is None:
            return
        try:
            await service.rollback_reminder_claims(claims)
        except Exception:
            logger.exception("Failed to rollback reminder claims")

    async def _resolve_reminder_id(self, action: str, args: dict[str, Any]) -> int | None:
        raw_id = args.get("reminder_id")
        if raw_id is not None:
            try:
                return int(raw_id)
            except (TypeError, ValueError):
                return None
        pending_id = self.memory.get_pending_reminder()
        if pending_id is not None:
            pending = await self.repo.get_reminder(pending_id)
            if pending and pending.get("status") == "pending_confirmation":
                return pending_id
            self.memory.clear_pending_reminder()
        for rid in reversed(self.memory.get_last_reminded_reminder_ids()):
            reminder = await self.repo.get_reminder(rid)
            if reminder and reminder.get("status") == "active":
                return rid
        if action in ("confirm", "update", "cancel"):
            latest = await self.repo.get_latest_pending_reminder()
            if latest:
                return int(latest["id"])
        active = await self.repo.list_reminders(status="active", limit=10)
        if len(active) == 1:
            return int(active[0]["id"])
        return None

    async def _handle_create_reminder_tool(
        self,
        args: dict[str, Any],
        speaker: SpeakerProfile | None,
    ) -> dict[str, Any]:
        if speaker is not None and speaker.is_toddler:
            return {
                "ok": False,
                "error": "not_adult",
                "missing_fields": [],
                "needs_confirmation": False,
                "speak_text": "提醒的事情让家里的大人来跟我说吧。",
            }
        result = await self.reminders.create_reminder(
            title=args.get("title", ""),
            due_date=args.get("due_date", ""),
            due_time=args.get("due_time", "") or "",
            location=args.get("location", "") or "",
            notes=args.get("notes", "") or "",
            importance=args.get("importance", "normal") or "normal",
            source="voice",
            activate=False,
        )
        if result.get("ok"):
            reminder_id = int(result["reminder_id"])
            self.memory.set_pending_reminder(reminder_id)
            result["needs_confirmation"] = True
        elif not result.get("speak_text"):
            result["speak_text"] = result.get("message") or "提醒还没记好，请再说清楚一点。"
        result.setdefault("missing_fields", [])
        if not result.get("ok"):
            result.setdefault("needs_confirmation", False)
        return result

    async def _handle_manage_reminder_tool(
        self,
        args: dict[str, Any],
        speaker: SpeakerProfile | None,
    ) -> dict[str, Any]:
        if speaker is not None and speaker.is_toddler:
            return {
                "ok": False,
                "error": "not_adult",
                "speak_text": "提醒的事情让家里的大人来跟我说吧。",
            }
        action = str(args.get("action") or "").strip().lower()
        valid_actions = ("confirm", "update", "cancel", "complete", "snooze", "list")
        if action not in valid_actions:
            msg = "不支持的提醒操作。"
            return {"ok": False, "error": f"unknown_action:{action}", "message": msg, "speak_text": msg}

        if action == "list":
            items = await self.reminders.list_reminders()
            if not items:
                speak_text = "现在还没有设置任何提醒。"
            else:
                parts = []
                for item in items[:6]:
                    due = str(item.get("due_date") or "")
                    at = str(item.get("due_time") or "")
                    parts.append(f"{due} {at} {item.get('title', '')}".strip())
                speak_text = "目前的提醒有：" + "；".join(parts) + "。"
            return {
                "ok": True,
                "action": "list",
                "reminders": items,
                "count": len(items),
                "speak_text": speak_text,
            }

        reminder_id = await self._resolve_reminder_id(action, args)
        if reminder_id is None:
            msg = "现在没有等你确认的提醒哦。" if action == "confirm" else "没有找到要处理的提醒。"
            return {"ok": False, "error": "reminder_not_found", "message": msg, "speak_text": msg}

        if action == "confirm":
            result = await self.reminders.confirm_reminder(reminder_id)
        elif action == "update":
            updates: dict[str, Any] = {}
            for key in ("title", "due_date", "due_time", "location", "notes", "importance"):
                if key in args and args.get(key) is not None:
                    updates[key] = args.get(key)
            result = await self.reminders.update_reminder(reminder_id, **updates)
        elif action == "cancel":
            result = await self.reminders.cancel_reminder(reminder_id)
        elif action == "complete":
            result = await self.reminders.complete_reminder(reminder_id)
        else:  # snooze
            until = args.get("snooze_until") or args.get("until") or ""
            result = await self.reminders.snooze_reminder(reminder_id, until)

        result.setdefault("action", action)
        if "reminder_id" not in result:
            result["reminder_id"] = reminder_id
        if result.get("ok"):
            if self.memory.get_pending_reminder() == reminder_id and action in (
                "confirm",
                "cancel",
                "complete",
            ):
                self.memory.clear_pending_reminder()
        if not result.get("speak_text"):
            result["speak_text"] = result.get("message") or "好的。"
        return result

    async def _handle_manage_track_tool(
        self,
        args: dict[str, Any],
        *,
        before_play: Callable[[], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Self-healing track management: switch_version (skip bad URL & replay), rename, or delete."""
        action = str(args.get("action") or "").strip().lower()
        track_id = args.get("track_id")
        target: dict[str, Any] | None = None
        if track_id is not None:
            try:
                target = await self.repo.get_track(int(track_id))
            except (TypeError, ValueError):
                target = None
        if target is None:
            cur = getattr(self.player.snapshot, "current_track", None)
            if not cur:
                susp = self.memory.get_suspended_media() or self._player_suspended_media()
                if isinstance(susp, dict):
                    cur = susp.get("current_track")
            if isinstance(cur, dict) and cur.get("id"):
                target = await self.repo.get_track(int(cur["id"]))

        if action == "rename":
            if not target:
                return {"ok": False, "reason": "no_target_track"}
            updates: dict[str, Any] = {}
            if args.get("new_title"):
                updates["title"] = str(args["new_title"]).strip()
            if args.get("new_author") is not None and str(args["new_author"]).strip():
                updates["author"] = str(args["new_author"]).strip()
            if args.get("new_category") in ("song", "music", "poem", "story"):
                updates["category"] = str(args["new_category"])
            if not updates:
                return {"ok": False, "reason": "no_updates"}
            tid = int(target["id"])
            self._lyrics_attempted_ids.discard(tid)
            updated = await self.repo.update_track(tid, updates)
            if updated:
                for idx, item in enumerate(self.player.snapshot.queue):
                    if isinstance(item, dict) and int(item.get("id") or -1) == tid:
                        self.player.snapshot.queue[idx] = dict(updated)
                if self.player.snapshot.current_track and int(self.player.snapshot.current_track.get("id") or -1) == tid:
                    self.player.snapshot.current_track = dict(updated)
                    await self.player._emit_state()
            return {"ok": True, "action": "rename", "track": updated}

        if action == "delete":
            if not target:
                return {"ok": False, "reason": "no_target_track"}
            if target.get("source_type") == "tts_only":
                return {"ok": False, "reason": "cannot_delete_seeded_poem"}
            if target.get("source_url"):
                self._rejected_source_urls.add(str(target["source_url"]).strip())
            await self.player.interrupt()
            await self.repo.delete_track(int(target["id"]))
            if target.get("audio_path"):
                p = self.config.resolve_data_file(target["audio_path"])
                try:
                    if p is not None and p.exists() and self.config.assets_dir in p.resolve().parents:
                        p.unlink()
                except Exception:
                    pass
            return {"ok": True, "action": "delete", "deleted_title": target.get("title", "")}

        if action == "switch_version":
            new_title = str(args.get("new_title") or (target.get("title") if target else "") or "").strip()
            new_author = str(args.get("new_author") or (target.get("author") if target else "") or "").strip()
            new_category = str(args.get("new_category") or (target.get("category") if target else "music") or "music")
            if new_category not in ("song", "music", "poem", "story"):
                new_category = "music"
            delete_old = bool(args.get("delete_old", True))

            if target:
                if target.get("source_url"):
                    self._rejected_source_urls.add(str(target["source_url"]).strip())
                if delete_old and target.get("source_type") == "bilibili_cache":
                    await self.player.interrupt()
                    await self.repo.delete_track(int(target["id"]))
                    if target.get("audio_path"):
                        p = self.config.resolve_data_file(target["audio_path"])
                        try:
                            if p is not None and p.exists() and self.config.assets_dir in p.resolve().parents:
                                p.unlink()
                        except Exception:
                            pass

            if not new_title:
                return {"ok": False, "reason": "missing_title"}
            result = await self.media_playback.play_track(
                query=new_title,
                author=new_author,
                category=new_category,
                prefer_mode="auto",
                allow_local=False,
                exclude_urls=self._rejected_source_urls,
                before_play=before_play,
            )
            if result.get("ok"):
                result.setdefault("action", "switch_version")
            return result

        return {"ok": False, "reason": f"unknown_manage_action:{action}"}
