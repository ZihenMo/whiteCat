"""Strict local hard-command whitelist router; semantic intent understanding is LLM-led.

Only unambiguous full-sentence playback/session controls and toddler poem reverse-matching stay
deterministic. Everything else (play requests, recitation, weekly playlist, date/time, animals,
recording, chat mode, Q&A) must fall through to the LLM so natural phrasing is understood there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.media.pinyin_utils import clean_text, match_toddler_utterance

_STRIP_WAKE_RE = re.compile(r"^(?:白猫[\s，,。！!]*)+")

# Raw-transcript cues indicating a question / quotation / meta discussion instead of an imperative.
# Such turns never trigger hard playback controls and must be answered by the LLM.
_PLAYBACK_META_RE = re.compile(
    r"(?:为什么|怎么|什么|啥|意思|是不是|有没有|能不能|可不可以|你说|刚说|刚才说|刚刚说|"
    r"提到|解释|识别|听懂|说的是|代表|含义|问一下|请问)"
)

# Strict full-sentence playback controls
_PAUSE_RE = re.compile(r"^(?:暂停|停一下|先停|别放了|关掉|停止播放|停吧)$")
_STOP_RE = re.compile(r"^(?:停止|停|闭嘴|安静|别说了|结束播放)$")
_RESUME_RE = re.compile(r"^(?:继续|继续放|继续播|继续播放|继续放吧|继续播吧|接着放|接着播|接着播放|播放)$")
_RESUME_SUSPENDED_RE = re.compile(
    r"^(?:(?:继续|接着|再)(?:播放|放|听)?(?:刚才|刚刚|之前|前面|原来)(?:那首|那个|那段|的)?"
    r"(?:音乐|儿歌|歌曲|古诗|故事|歌|曲子)?|"
    r"把(?:刚才|刚刚|之前)的?(?:音乐|儿歌|歌曲|古诗|故事|歌|曲子)?(?:继续|接着)(?:播放|放|听))"
    r"(?:吧|呀|啊)?$"
)
_CONFIRM_PLAY_RE = re.compile(
    r"^(?:好|好的|好呀|好吧|嗯|嗯嗯|行|可以|要|放吧|播吧|播放吧|播放|放|开始播放|开始吧|"
    r"放出来吧|播出来吧|就这个|就它了|这首|好的放吧|好的播放|嗯放吧)(?:呀|吧|啦)?$"
)
_CANCEL_PENDING_RE = re.compile(
    r"^(?:算了|不用了|不要了|不放了|不播了|先不放了|先不播了|取消|取消吧|不用找了|不要找了)$"
)
_NEXT_RE = re.compile(r"^(?:下一首|换一首|下一个|切歌|换一个)$")
_PREV_RE = re.compile(r"^(?:上一首|上一个|前一首)$")
_REPLAY_RE = re.compile(r"^(?:再听一遍|再来一遍|重播|再放一遍|再听一次|再念一遍|再背一遍|重放)$")
_REPEAT_ONE_RE = re.compile(r"^(?:单曲循环|一直循环这首|重复这一首)$")
_LIST_LOOP_RE = re.compile(r"^(?:列表循环|顺序循环|循环播放)$")
_REPEAT_OFF_RE = re.compile(r"^(?:关闭循环|取消循环|不要循环|不循环)$")
_VOL_UP_RE = re.compile(r"^(?:声音大一点|大声点|大声一点|音量大一点|调大音量|响一点)$")
_VOL_DOWN_RE = re.compile(r"^(?:声音小一点|小声点|小声一点|音量小一点|调小音量|轻一点)$")


@dataclass(slots=True)
class FastAction:
    kind: str
    # Kinds produced by this router:
    # - "playback_control": params={"action": "pause"|"resume"|"stop"|"next"|"prev"|"replay"|"repeat_one"|"list_loop"|"volume_up"|"volume_down"|"repeat_off"}
    # - "confirm_pending_action" / "cancel_pending_action" / "resume_suspended_media": params={}
    # - "toddler_utterance": params={"track": dict, "matched_snippet": str, "score": float}
    # Legacy kinds kept for compatibility with existing dispatch/tests: play_weekly, start_recording,
    # stop_recording, play_track, play_artist_queue, search_online, datetime, conversation_*.
    params: dict[str, Any] = field(default_factory=dict)


def _strip_role_prefix(text: str, role_name: str = "白猫") -> str:
    s = text.strip()
    if role_name:
        pat = re.compile(rf"^(?:{re.escape(role_name)}[\s，,。！!]*)+")
        s = pat.sub("", s).strip()
    s = _STRIP_WAKE_RE.sub("", s).strip()
    return s


def is_playback_question_or_meta(transcript: str) -> bool:
    """True when the raw utterance is a question/quotation/discussion about playback wording.

    Used as a shared guard so "再听一遍？" / "再听一遍是什么意思" / "为什么说再听一遍" never
    trigger replay on the fast path or inside the LLM tool executor.
    """
    raw = (transcript or "").strip()
    if not raw:
        return False
    if "？" in raw or "?" in raw:
        return True
    return bool(_PLAYBACK_META_RE.search(raw))


IMMEDIATE_CONTROL_KINDS = frozenset(
    {
        "playback_control",
        "conversation_dismiss",
        "conversation_enter_chat",
        "conversation_exit_chat",
        "animal_game_stop",
        "stop_recording",
        "confirm_pending_action",
        "cancel_pending_action",
        "resume_suspended_media",
    }
)


def action_priority(action: FastAction | None) -> int:
    """Classify fast actions: P0 immediate control, P1 fast action, P2 LLM dialogue."""
    if action is None:
        return 2
    if action.kind in IMMEDIATE_CONTROL_KINDS:
        return 0
    return 1


def route_fast_path(
    transcript: str,
    tracks: list[dict[str, Any]],
    *,
    role_name: str = "白猫",
    is_recording: bool = False,
    animal_game_active: bool = False,
    animal_game_awaiting: bool = False,
    match_animal_fn: Any = None,
    speaker_kind: str = "unknown",  # "adult" | "toddler" | "unknown"
    now: Any = None,
    has_pending_action: bool = False,
    has_suspended_media: bool = False,
) -> FastAction | None:
    """Resolve only strict, unambiguous hard commands locally; return None for LLM handling."""
    text = _strip_role_prefix(transcript, role_name=role_name)
    cleaned = clean_text(text)
    if not cleaned:
        return None

    # While a manual recording is in progress only the LLM tool path may end it.
    if is_recording:
        return None

    # Questions/meta-discussion about "再听一遍/重播..." must go to the LLM, never replay.
    if is_playback_question_or_meta(transcript):
        return None

    # 1. Explicit pending confirmation / cancellation and suspended-media resume.
    if _RESUME_SUSPENDED_RE.fullmatch(cleaned):
        return FastAction(kind="resume_suspended_media")
    if has_pending_action and _CANCEL_PENDING_RE.fullmatch(cleaned):
        return FastAction(kind="cancel_pending_action")
    if has_pending_action and _CONFIRM_PLAY_RE.fullmatch(cleaned):
        return FastAction(kind="confirm_pending_action")
    if has_suspended_media and not has_pending_action and _CONFIRM_PLAY_RE.fullmatch(cleaned):
        # Only explicit playback phrasings (not plain "好") should resume suspended media.
        if cleaned in {"播放", "放吧", "播吧", "播放吧", "继续", "开始播放"}:
            return FastAction(kind="resume_suspended_media")

    # 2. High-frequency strict playback controls.
    if _PAUSE_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "pause"})
    if _STOP_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "stop"})
    if _RESUME_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "resume"})
    if _NEXT_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "next"})
    if _PREV_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "prev"})
    if _REPLAY_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "replay"})
    if _REPEAT_OFF_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "repeat_off"})
    if _REPEAT_ONE_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "repeat_one"})
    if _LIST_LOOP_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "list_loop"})
    if _VOL_UP_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "volume_up"})
    if _VOL_DOWN_RE.fullmatch(cleaned):
        return FastAction(kind="playback_control", params={"action": "volume_down"})

    # 3. Spontaneous toddler poem utterance matching (STRICT guard!)
    # NEVER trigger for adult speakers, NEVER trigger on long sentences, and ONLY match poem verses.
    if speaker_kind != "adult" and 2 <= len(cleaned) <= 10:
        poems_only = [t for t in tracks if t.get("category") == "poem" and t.get("lyrics_text")]
        utterance_match = match_toddler_utterance(text, poems_only)
        if utterance_match is not None and utterance_match.match_type in ("lyric_clause", "lyric_fuzzy"):
            return FastAction(
                kind="toddler_utterance",
                params={
                    "track": utterance_match.track,
                    "matched_snippet": utterance_match.matched_snippet,
                    "score": utterance_match.score,
                },
            )

    return None
