"""Interaction state machine with strict interruption, poetic TTS pacing, chimes, and dialogue logs."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

import numpy as np

from app.ai.asr import SenseVoiceASR, save_pcm_to_wav
from app.ai.fast_router import FastAction, route_fast_path
from app.ai.llm import LMStudioClient
from app.ai.tts.base import TTSEngine
from app.audio.player import AudioPlayer
from app.config import AppConfig
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary

logger = logging.getLogger(__name__)

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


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
        self.on_event = on_event

        self.state: str = "IDLE"  # IDLE | LISTENING | THINKING | SPEAKING | PLAYING_MEDIA | RECORDING_CLIP
        self.is_speaking: bool = False
        self._echo_unlock_at: float = 0.0
        self._busy_lock = asyncio.Lock()

        # Manual toddler recording state
        self._recording_chunks: list[np.ndarray] = []
        self._recording_target_track: dict[str, Any] | None = None
        self._recording_target_note: str = ""
        self._recording_started_at: float = 0.0
        self._recording_silence_sec: float = 0.0

        # Wire player callbacks back into this orchestrator
        self.player.on_listen_finished = self._on_listen_finished
        self.player.on_recite_track = self.recite_track_via_tts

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
        """Speak text exclusively with IS_SPEAKING echo lock + post-speech cooldown."""
        clean = text.strip()
        if not clean:
            return 0.0
        if stop_existing_media:
            await self.player.interrupt()

        self.is_speaking = True
        await self._set_state("SPEAKING", clean)
        await self._emit("baimao_reply", {"text": clean})
        try:
            pcm, sr = await self.tts.synthesize(clean, speed=speed, poetic=poetic)
            return await self.player.play_tts_pcm(pcm, sr, stop_existing_media=False)
        finally:
            self.is_speaking = False
            self._echo_unlock_at = time.monotonic() + (self.config.audio.echo_cooldown_ms / 1000.0)
            if self.state == "SPEAKING":
                await self._set_state("IDLE")

    async def recite_track_via_tts(self, track: dict[str, Any]) -> float:
        """Recite a poem 20% slower than normal with gentle chimes, breathing pauses, and closing cue."""
        title = (track.get("title") or "").strip()
        author = (track.get("author") or "").strip()
        lyrics = (track.get("lyrics_text") or "").strip()
        imagery = (track.get("imagery_note") or "").strip()

        base_speed = float(self.config.voice_models.sherpa_tts_speed)
        poem_speed = round(max(0.60, base_speed * self.config.voice_models.poem_speed_ratio), 3)

        # Gentle prelude chime
        await self.player.play_cue("poem_start")
        if self.player._media_stop.is_set():
            return 0.0

        parts = [f"{title}。"]
        if author:
            parts.append(f"{author}。")
        if lyrics:
            parts.append(lyrics)
        if imagery:
            parts.append(imagery)
        full_text = "".join(parts)

        played_sec = await self.speak(full_text, speed=poem_speed, poetic=True)
        if self.player._media_stop.is_set():
            return played_sec

        # Soft resolving chime + short gentle completion prompt (no auto-loop!)
        await self.player.play_cue("poem_end")
        if not self.player._media_stop.is_set():
            await self.speak(
                f"{title}念完啦，想再听一遍可以对我说再听一遍。",
                speed=base_speed,
                poetic=False,
            )
        return played_sec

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
    # Unified Utterance / Command Handling
    # ------------------------------------------------------------------

    async def handle_audio_utterance(
        self,
        pcm_float32: np.ndarray,
        *,
        sample_rate: int = 16000,
        source: str = "ptt",
    ) -> dict[str, Any]:
        """Interrupt previous audio, transcribe utterance, and route via Fast-Path -> LLM."""
        if pcm_float32.size < int(sample_rate * 0.15):
            return {"status": "ignored_too_short"}

        # Stop any active speech/media immediately BEFORE waiting for _busy_lock
        await self.player.interrupt()

        async with self._busy_lock:
            t0 = time.monotonic()
            await self._set_state("THINKING", "正在识别...")
            transcript = await self.asr.transcribe(pcm_float32, sample_rate)
            logger.info("[ASR][%s] transcript=%r (%.0fms)", source, transcript, (time.monotonic() - t0) * 1000)
            await self._emit("asr_transcript", {"text": transcript, "source": source})
            if not transcript:
                await self._set_state("IDLE")
                return {"status": "empty_transcript"}
            return await self._dispatch_transcript(
                transcript, raw_pcm=pcm_float32, sample_rate=sample_rate, source=source, started_at=t0
            )

    async def handle_text_command(self, text: str) -> dict[str, Any]:
        """Interrupt previous audio and handle a text command directly."""
        clean = text.strip()
        if not clean:
            return {"status": "empty"}
        await self.player.interrupt()
        async with self._busy_lock:
            t0 = time.monotonic()
            logger.info("[TEXT] transcript=%r", clean)
            await self._set_state("THINKING", clean)
            await self._emit("asr_transcript", {"text": clean, "source": "text"})
            return await self._dispatch_transcript(
                clean, raw_pcm=None, sample_rate=self.config.audio.sample_rate, source="text", started_at=t0
            )

    async def _dispatch_transcript(
        self,
        transcript: str,
        *,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
        source: str,
        started_at: float,
    ) -> dict[str, Any]:
        tracks = await self.repo.list_tracks(include_blacklisted=False)
        fast = route_fast_path(
            transcript,
            tracks,
            role_name=self.config.companion.role_name,
            is_recording=(self.state == "RECORDING_CLIP"),
        )
        if fast is not None:
            res = await self._execute_fast_action(fast, transcript, raw_pcm=raw_pcm, sample_rate=sample_rate)
            latency_ms = int((time.monotonic() - started_at) * 1000)
            logger.info("[ROUTE=fast] action=%s latency=%dms", fast.kind, latency_ms)
            await self.repo.log_dialogue(
                source=source,
                transcript=transcript,
                route=f"fast:{fast.kind}",
                reply_text=str(res.get("reply") or res.get("title") or res.get("action") or ""),
                latency_ms=latency_ms,
            )
            return res

        # Fall through to shared local LLM (Strata Qwen4-35B-A3b) for adult & child Q&A
        llm_resp = await self.llm.chat_with_tools(transcript)
        latency_ms = int((time.monotonic() - started_at) * 1000)
        logger.info(
            "[ROUTE=llm] model=%s fallback=%s tools=%s reply=%r latency=%dms",
            llm_resp.model_id,
            llm_resp.used_fallback,
            [c.name for c in llm_resp.tool_calls],
            llm_resp.reply_text,
            latency_ms,
        )

        tool_results: list[dict[str, Any]] = []
        for call in llm_resp.tool_calls:
            res = await self._execute_llm_tool(
                call.name, call.arguments, transcript=transcript, raw_pcm=raw_pcm, sample_rate=sample_rate
            )
            tool_results.append({"tool": call.name, "result": res})

        if llm_resp.reply_text:
            await self.speak(llm_resp.reply_text)
        elif not tool_results:
            await self._set_state("IDLE")

        await self.repo.log_dialogue(
            source=source,
            transcript=transcript,
            route="llm",
            reply_text=llm_resp.reply_text,
            tool_calls=[{"name": c.name, "arguments": c.arguments} for c in llm_resp.tool_calls],
            latency_ms=latency_ms,
        )
        return {
            "route": "llm",
            "transcript": transcript,
            "reply": llm_resp.reply_text,
            "used_fallback": llm_resp.used_fallback,
            "tools": tool_results,
        }

    async def _execute_fast_action(
        self,
        action: FastAction,
        transcript: str,
        *,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
    ) -> dict[str, Any]:
        kind = action.kind
        params = action.params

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

        if kind == "playback_control":
            act = params["action"]
            await self._apply_playback_control(act)
            await self._set_state("PLAYING_MEDIA" if self.player.snapshot.status == "playing" else "IDLE")
            return {"route": "fast", "action": f"playback:{act}"}

        if kind == "play_weekly":
            weekly = await self.repo.get_weekly_playlist()
            if not weekly:
                await self.speak("本周主听清单还是空的，请先在磨耳朵页面添加几首古诗或儿歌吧。")
                return {"route": "fast", "action": kind, "count": 0}
            await self.speak(f"好的，开始播放本周磨耳朵清单，第一首是{weekly[0]['title']}。")
            await self.player.play_queue(weekly, start_index=0)
            await self._set_state("PLAYING_MEDIA")
            return {"route": "fast", "action": kind, "count": len(weekly)}

        if kind == "play_track":
            track = params["track"]
            prefer = params.get("prefer_mode", "auto")
            await self.player.play_single(track, prefer_mode=prefer)
            await self._set_state("PLAYING_MEDIA")
            return {"route": "fast", "action": kind, "track_id": track["id"], "title": track["title"]}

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

    async def _search_and_play_online(self, query: str, *, category: str = "song") -> dict[str, Any]:
        if not self.config.media.enable_bilibili_search:
            await self.speak(f"本地曲库还没有{query}，可以先上传进来哦。")
            return {"route": "fast", "action": "search_disabled", "query": query}

        await self.speak(f"马上帮你找{query}，请稍等两秒钟。")
        try:
            track = await self.fetcher.search_and_cache(query, category=category)
            if track is None:
                await self.speak(f"没有找到适合播放的{query}，我们换一首试试吧。")
                return {"route": "fast", "action": "search_not_found", "query": query}
            await self.player.play_single(track, prefer_mode="audio")
            await self._set_state("PLAYING_MEDIA")
            return {"route": "fast", "action": "search_cached_and_played", "track": track}
        except Exception as exc:
            logger.warning("Online fetch failed for '%s': %s", query, exc)
            await self.speak(f"网络有点卡顿，待会儿再帮你找{query}吧。")
            return {"route": "fast", "action": "search_error", "error": str(exc)}

    async def _apply_playback_control(self, action: str) -> None:
        if action == "pause":
            await self.player.pause()
        elif action == "resume":
            await self.player.resume()
        elif action == "stop":
            await self.player.interrupt()
        elif action == "next":
            await self.player.next_track()
        elif action == "prev":
            await self.player.prev_track()
        elif action == "replay":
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

    async def _execute_llm_tool(
        self,
        name: str,
        args: dict[str, Any],
        *,
        transcript: str,
        raw_pcm: np.ndarray | None,
        sample_rate: int,
    ) -> dict[str, Any]:
        if name == "playback_control":
            act = str(args.get("action") or "pause")
            await self._apply_playback_control(act)
            return {"ok": True, "action": act}

        if name == "play_weekly_playlist":
            weekly = await self.repo.get_weekly_playlist()
            if weekly:
                await self.player.play_queue(weekly, start_index=0)
                return {"ok": True, "count": len(weekly)}
            return {"ok": False, "reason": "empty_weekly"}

        if name == "play_track":
            query = str(args.get("query") or "").strip()
            prefer = str(args.get("prefer_mode") or "auto")
            category = str(args.get("category") or "song")
            matched = await self.library.find_best_match(query) if query else None
            if matched:
                await self.player.play_single(matched.track, prefer_mode=prefer)
                return {"ok": True, "source": "local", "title": matched.track["title"]}
            return await self._search_and_play_online(query, category=category)

        if name == "record_toddler_utterance":
            title = str(args.get("title") or "").strip()
            matched = await self.library.find_best_match(title, min_score=0.60) if title else None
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
            matched = await self.library.find_best_match(title, min_score=0.60) if title else None
            return await self.start_recording_mode(
                target_track=matched.track if matched else None,
                note=title,
                announce=False,
            )

        return {"ok": False, "reason": f"unknown_tool:{name}"}
