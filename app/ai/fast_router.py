"""Deterministic local fast-path router that resolves 80%+ commands with ZERO LLM calls.

Protects OpenCode's warm KV cache on the shared Qwen4-35B-A3b LM Studio instance and keeps
everyday playback, poem matching, and recording responses under ~0.5s.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.ai.time_context import (
    format_date_reply,
    format_lunar_reply,
    format_month_reply,
    format_time_reply,
    format_year_reply,
    format_zodiac_reply,
)
from app.media.pinyin_utils import authors_match, clean_text, match_toddler_utterance
from app.media.resolver import resolve_tracks

_STRIP_WAKE_RE = re.compile(r"^(?:白猫[\s，,。！!]*)+")

# Explicit dismissal commands that end continuous conversation without calling the LLM.
_DISMISS_RE = re.compile(
    r"^(?:[嗯啊哎诶哦]+)?(?:(?:小)?白猫)?(?:你)?(?:先|可以|就)?"
    r"(?:退下(?:去)?|退一下|退一退|退吧|休息)(?:一下)?(?:吧|了|啦)?(?:(?:小)?白猫)?$"
)

# Companion chat mode entry/exit phrases (strict full-sentence matching so questions like
# "聊天机器人是什么" still fall through to the LLM).
_CHAT_ENTER_RE = re.compile(
    r"^(?:"
    r"(?:开启|打开|进入|开始)(?:一下)?(?:陪聊模式|陪聊|聊天模式)"
    r"|聊(?:一会(?:儿)?|会儿?天|聊天)"
    r"|陪我(?:聊(?:聊天|一会(?:儿)?|会儿?天|天)?|说说话|玩会儿?)"
    r"|(?:我)?(?:想)?问(?:你)?(?:一些|几个|一个|个)?问题"
    r")(?:吧|呀|啊|呢|哦|啦|好不好|可以吗)?$"
)
_CHAT_EXIT_RE = re.compile(
    r"^(?:[嗯啊哎诶哦]+)?(?:(?:小)?白猫)?(?:我们)?"
    r"(?:不聊了|不聊天了|别聊了|结束陪聊|结束聊天|退出陪聊|退出聊天|停止陪聊|停止聊天|睡觉吧)"
    r"(?:模式)?(?:吧|了|啦|呀|啊|哦)?(?:(?:小)?白猫)?$"
)

# Playback control patterns
_PAUSE_RE = re.compile(r"^(?:暂停|停一下|先停|别放了|关掉|停止播放|停吧)$")
_STOP_RE = re.compile(r"^(?:停止|停|闭嘴|安静|别说了|结束播放)$")
_RESUME_RE = re.compile(r"^(?:继续|继续放|继续播|继续播放|继续放吧|继续播吧|接着放|接着播|接着播放|播放)$")
_RESUME_SUSPENDED_RE = re.compile(
    r"(?:(?:继续|接着|再)(?:播放|放|听)?(?:刚才|刚刚|之前|前面|原来)(?:那首|那个|那段|的)?"
    r"(?:音乐|儿歌|歌曲|古诗|故事|歌|曲子)?|"
    r"把(?:刚才|刚刚|之前)的?(?:音乐|儿歌|歌曲|古诗|故事|歌|曲子)?(?:继续|接着)(?:播放|放|听))"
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
_REPLAY_RE = re.compile(r"^(?:再听一遍|再来一遍|重播|再放一遍|再听一次|重放)$")
_REPEAT_ONE_RE = re.compile(r"(?:单曲循环|一直循环这首|重复这一首)")
_LIST_LOOP_RE = re.compile(r"(?:列表循环|顺序循环|循环播放)")
_REPEAT_OFF_RE = re.compile(r"(?:关闭循环|取消循环|不要循环|不循环)")
_VOL_UP_RE = re.compile(r"(?:声音大一点|大声点|大声一点|音量大一点|调大音量|响一点)")
_VOL_DOWN_RE = re.compile(r"(?:声音小一点|小声点|小声一点|音量小一点|调小音量|轻一点)")

# Weekly ear-training playlist
_WEEKLY_RE = re.compile(r"(?:本周歌单|磨耳朵|主听清单|放本周|播本周|听本周|放歌单|开始磨耳朵)")

# Manual recording commands
_START_REC_RE = re.compile(
    r"(?:开始录音|录一下(?:宝宝)?(?:背|唱)?|下面(?:我们)?(?:背|唱)一下|给宝宝录(?:一下)?)(.*)"
)
_STOP_REC_RE = re.compile(r"^(?:录完了|停止录音|结束录音|不用录了|保存录音)$")

# Animal SFX & Guess-the-Animal game triggers
_START_ANIMAL_GAME_RE = re.compile(
    r"(?:猜动物|猜声音|猜猜我是谁|听声辨物|听声音猜动物|玩动物游戏|猜小动物|动物猜谜)"
)
_GAME_NEXT_RE = re.compile(r"^(?:再来一个|下一题|下一个|换一个|继续猜|再来一题|再来一次)$")
_GAME_REPLAY_RE = re.compile(r"^(?:再听一遍|再放一遍|再听一次|重放|没听清|再来一遍)$")
_GAME_REVEAL_RE = re.compile(r"(?:不知道|猜不出来|猜不到|告诉我答案|揭晓答案|是谁呀|是什么动物)")
_GAME_STOP_RE = re.compile(r"(?:不玩了|退出游戏|结束游戏|停止游戏|不想玩了)")
_ANIMAL_SFX_RE = re.compile(
    r"(?:学(.+?)叫|(.+?)怎么叫|(.+?)的声音|听一?[下个]?(.+?)(?:叫|声音)|放一?[个段]?(.+?)(?:叫声?|的声音)|模仿(.+?)叫)"
)

# Explicit play or recite commands
_RECITE_RE = re.compile(r"(?:(?:念|背|读)(?:一[首遍下])?|朗诵)(.+)")
_PLAY_RE = re.compile(r"(?:播放|放一[首段个]|放个|放|听一[首段个]|我想听|我要听|给宝宝放|给宝宝听|来一[首段个])(.+)")

# Local clock / calendar questions (answered instantly with 0 LLM calls)
_ASK_TIME_RE = re.compile(
    r"^(?:请问)?(?:现在|当前|目前)(?:是)?"
    r"(?:几点(?:钟)?(?:几分)?|多少点|几时|什么时间|啥时间|什么时刻|时间(?:是)?(?:多少|几点)?)"
    r"(?:了|呢|啊|呀|吗|啦)*$"
)
_ASK_DATE_RE = re.compile(
    r"^(?:请问)?(?:(?:现在|当前|目前)(?:是)?)?"
    r"(?:(今天|今日|明天|明日|后天|昨天|昨日|前天)(?:是)?)?"
    r"(?:(?:什么|啥)(?:日子|日期)|几月几[号日]|几号|星期几|周几|礼拜几|哪一天|日期)"
    r"(?:了|呢|啊|呀|吗|啦)*$"
)
_ASK_YEAR_RE = re.compile(
    r"^(?:请问)?(?:今年|现在|当前|目前)(?:是)?(?:哪一年|哪年|几几年|什么年份|多少年)(?:了|呢|啊|呀|吗|啦)*$"
)
_ASK_MONTH_RE = re.compile(
    r"^(?:请问)?(?:现在|当前|目前|这个月|本月)(?:是)?(?:几月|几月份|哪个月)(?:了|呢|啊|呀|吗|啦)*$"
)
_ASK_LUNAR_RE = re.compile(
    r"^(?:请问)?(?:今年(?:的)?)?(?:(今天|今日|明天|明日|后天|昨天|昨日|前天)(?:的)?)?"
    r"(?:农历|阴历)(?:是)?(?:几月几[号日]|几号|多少号?|什么日子|日期)(?:了|呢|啊|呀|吗|啦)*$"
)
_ASK_ZODIAC_RE = re.compile(
    r"^(?:请问)?(?:今年|现在)?(?:是)?(?:什么生肖|属什么|什么年|农历什么年)(?:了|呢|啊|呀|吗|啦)*$"
)
_DAY_PREFIX_OFFSETS = {
    "今天": 0,
    "今日": 0,
    "明天": 1,
    "明日": 1,
    "后天": 2,
    "昨天": -1,
    "昨日": -1,
    "前天": -2,
}


@dataclass(slots=True)
class FastAction:
    kind: str
    # Kinds:
    # - "playback_control": params={"action": "pause"|"resume"|"stop"|"next"|"prev"|"replay"|"repeat_one"|"list_loop"|"volume_up"|"volume_down"}
    # - "play_weekly": params={}
    # - "start_recording": params={"target_query": str, "matched_track": dict|None}
    # - "stop_recording": params={}
    # - "play_track": params={"track": dict, "prefer_mode": "auto"|"audio"|"tts"}
    # - "search_online": params={"query": str, "category": "song"|"poem"|"story"}
    # - "toddler_utterance": params={"track": dict, "matched_snippet": str, "score": float}
    # - "datetime": params={"reply": str}
    # - "conversation_dismiss"/"conversation_exit_chat": params={}
    # - "conversation_enter_chat": params={}
    params: dict[str, Any] = field(default_factory=dict)


def _strip_role_prefix(text: str, role_name: str = "白猫") -> str:
    s = text.strip()
    if role_name:
        pat = re.compile(rf"^(?:{re.escape(role_name)}[\s，,。！!]*)+")
        s = pat.sub("", s).strip()
    s = _STRIP_WAKE_RE.sub("", s).strip()
    return s


def _clean_extracted_target(raw: str) -> str:
    s = raw.strip(" ，。！？《》【】“”\"'吧呢呀啊哦的")
    # Strip trailing filler words like "吧", "好不好", "这首歌"
    s = re.sub(r"(?:这首(?:歌|诗)?|好不好|可以吗|吧|呀|哦|呢)$", "", s).strip(" 《》")
    return s


# Words indicating a descriptive/explanatory/corrective request that MUST go to the LLM for smart understanding
_DESCRIPTIVE_PLAY_RE = re.compile(r"(?:台词|就是|那首|里面|唱的|什么|叫什么|不是|找一首|关于|那个|其他|别的)")

# Artist/author work-collection pattern: "五月天的歌", "周杰伦的歌曲", "李白的诗", "凯叔的故事"
# In Chinese, "的歌/的诗/的故事" is the head noun (works BY that creator), NEVER a single song titled "<artist>".
_ARTIST_WORKS_RE = re.compile(
    r"^(.+?)(?:的)(?:一些|几首|一首|所有|全部)?(歌|歌曲|音乐|曲子|儿歌|诗|古诗|故事)$"
)


def _match_tracks_by_author(
    artist: str,
    tracks: list[dict[str, Any]],
    *,
    work_kind: str = "歌",
) -> list[dict[str, Any]]:
    artist_norm = clean_text(artist).lower()
    if not artist_norm:
        return []
    if work_kind in ("诗", "古诗"):
        allowed_cats = {"poem"}
    elif work_kind == "故事":
        allowed_cats = {"story"}
    elif work_kind == "儿歌":
        allowed_cats = {"song"}
    else:
        allowed_cats = {"music", "song"}

    matched: list[dict[str, Any]] = []
    for t in tracks:
        if t.get("is_blacklisted"):
            continue
        if allowed_cats and t.get("category") not in allowed_cats:
            continue
        author_norm = clean_text(str(t.get("author") or "")).lower()
        if not author_norm:
            continue
        if authors_match(artist_norm, author_norm):
            matched.append(t)
    return matched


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
    now: datetime | None = None,
    has_pending_action: bool = False,
    has_suspended_media: bool = False,
) -> FastAction | None:
    """Attempt to resolve unambiguous local commands without hitting the LLM.

    Anything requiring ASR typo correction, descriptive song search (e.g. '亲气歌，爸爸的爸爸叫什么'),
    or open-ended Q&A intentionally returns None so Qwen4-35B-A3b handles it intelligently!
    """
    raw_cleaned = clean_text(transcript)
    if _DISMISS_RE.match(raw_cleaned):
        return FastAction(kind="conversation_dismiss")

    text = _strip_role_prefix(transcript, role_name=role_name)
    cleaned = clean_text(text)
    if not cleaned:
        return None

    # 1. Recording stop/start has highest priority
    if _STOP_REC_RE.match(cleaned):
        return FastAction(kind="stop_recording")

    if is_recording:
        return None

    # 1.0 Companion chat mode enter/exit (zero LLM, P0 control priority)
    if _CHAT_EXIT_RE.match(cleaned):
        return FastAction(kind="conversation_exit_chat")
    if _CHAT_ENTER_RE.match(cleaned):
        return FastAction(kind="conversation_enter_chat")

    # 1.1 Pending background action confirmation / cancellation and explicit media resume
    if _RESUME_SUSPENDED_RE.search(cleaned):
        return FastAction(kind="resume_suspended_media")
    if has_pending_action and _CANCEL_PENDING_RE.match(cleaned):
        return FastAction(kind="cancel_pending_action")
    if has_pending_action and _CONFIRM_PLAY_RE.match(cleaned):
        return FastAction(kind="confirm_pending_action")
    if has_suspended_media and has_pending_action is False and _CONFIRM_PLAY_RE.match(cleaned):
        # Only explicit playback phrasings (not plain "好") should resume suspended media.
        if cleaned in {"播放", "放吧", "播吧", "播放吧", "继续", "开始播放"}:
            return FastAction(kind="resume_suspended_media")

    # 1.2 Local date / weekday / clock questions (instant, no LLM)
    clock_now = now or datetime.now()
    if _ASK_TIME_RE.match(cleaned):
        return FastAction(kind="datetime", params={"reply": format_time_reply(clock_now)})
    if _ASK_YEAR_RE.match(cleaned):
        return FastAction(kind="datetime", params={"reply": format_year_reply(clock_now)})
    if _ASK_MONTH_RE.match(cleaned):
        return FastAction(kind="datetime", params={"reply": format_month_reply(clock_now)})
    ask_lunar = _ASK_LUNAR_RE.match(cleaned)
    if ask_lunar:
        day_word = ask_lunar.group(1) or "今天"
        offset = _DAY_PREFIX_OFFSETS.get(day_word, 0)
        lunar_reply = format_lunar_reply(clock_now, offset_days=offset)
        if lunar_reply:
            return FastAction(kind="datetime", params={"reply": lunar_reply})
    if _ASK_ZODIAC_RE.match(cleaned):
        zodiac_reply = format_zodiac_reply(clock_now)
        if zodiac_reply:
            return FastAction(kind="datetime", params={"reply": zodiac_reply})
    ask_date = _ASK_DATE_RE.match(cleaned)
    if ask_date:
        day_word = ask_date.group(1) or "今天"
        offset = _DAY_PREFIX_OFFSETS.get(day_word, 0)
        return FastAction(
            kind="datetime",
            params={"reply": format_date_reply(clock_now, offset_days=offset)},
        )

    # 1.5 Simple Guess-the-Animal sequence (plays 2-3 random animals with 5s pause, no answer waiting)
    if _START_ANIMAL_GAME_RE.search(cleaned):
        return FastAction(kind="start_animal_game")

    if animal_game_active and _GAME_STOP_RE.search(cleaned):
        return FastAction(kind="animal_game_stop")

    # 1.8 Direct real animal SFX requests (e.g. "学大象叫", "小狗怎么叫", "放小猫的声音")
    if match_animal_fn is not None:
        m_sfx = _ANIMAL_SFX_RE.search(text)
        if m_sfx:
            raw_animal = next((g for g in m_sfx.groups() if g), "")
            matched_animal = match_animal_fn(raw_animal) or match_animal_fn(text)
            if matched_animal is not None:
                return FastAction(kind="play_animal_sfx", params={"animal": matched_animal})

    m_rec = _START_REC_RE.search(text)
    if m_rec:
        target = _clean_extracted_target(m_rec.group(1) or "")
        matched = (
            resolve_tracks(target, tracks, intent="play", min_score=0.72).best
            if target
            else None
        )
        return FastAction(
            kind="start_recording",
            params={
                "target_query": target,
                "matched_track": matched.track if matched else None,
            },
        )

    # 2. High-frequency playback controls
    if _PAUSE_RE.match(cleaned):
        return FastAction(kind="playback_control", params={"action": "pause"})
    if _STOP_RE.match(cleaned):
        return FastAction(kind="playback_control", params={"action": "stop"})
    if _RESUME_RE.match(cleaned):
        return FastAction(kind="playback_control", params={"action": "resume"})
    if _NEXT_RE.match(cleaned):
        return FastAction(kind="playback_control", params={"action": "next"})
    if _PREV_RE.match(cleaned):
        return FastAction(kind="playback_control", params={"action": "prev"})
    if _REPLAY_RE.match(cleaned):
        return FastAction(kind="playback_control", params={"action": "replay"})
    if _REPEAT_OFF_RE.search(cleaned):
        return FastAction(kind="playback_control", params={"action": "repeat_off"})
    if _REPEAT_ONE_RE.search(cleaned):
        return FastAction(kind="playback_control", params={"action": "repeat_one"})
    if _LIST_LOOP_RE.search(cleaned):
        return FastAction(kind="playback_control", params={"action": "list_loop"})
    if _VOL_UP_RE.search(cleaned):
        return FastAction(kind="playback_control", params={"action": "volume_up"})
    if _VOL_DOWN_RE.search(cleaned):
        return FastAction(kind="playback_control", params={"action": "volume_down"})

    # 3. Weekly ear-training playlist
    if _WEEKLY_RE.search(cleaned):
        return FastAction(kind="play_weekly")

    # 4. Explicit TTS recitation request for an existing short local poem title (e.g. "念咏鹅")
    m_recite = _RECITE_RE.search(text)
    if m_recite and not _DESCRIPTIVE_PLAY_RE.search(text):
        target = _clean_extracted_target(m_recite.group(1))
        m_aw = _ARTIST_WORKS_RE.match(target)
        if m_aw:
            artist = m_aw.group(1).strip()
            work_kind = m_aw.group(2)
            by_author = _match_tracks_by_author(artist, tracks, work_kind=work_kind)
            if by_author:
                return FastAction(
                    kind="play_artist_queue",
                    params={"artist": artist, "tracks": by_author, "prefer_mode": "tts"},
                )
            return None
        if target and len(clean_text(target)) <= 8:
            matched = resolve_tracks(target, tracks, intent="play", min_score=0.82).best
            if matched:
                return FastAction(
                    kind="play_track",
                    params={"track": matched.track, "prefer_mode": "tts"},
                )

    # 5. Direct play request ONLY for short, unambiguous LOCAL library hits!
    # Unmatched online searches or descriptive requests ("放亲气歌，爸爸的爸爸叫什么") go to LLM for smart correction!
    m_play = _PLAY_RE.search(text)
    if m_play and not _DESCRIPTIVE_PLAY_RE.search(text):
        target = _clean_extracted_target(m_play.group(1))
        # "<artist>的歌/的歌曲/的诗/的故事" means works BY that artist, NEVER a song titled "<artist>"!
        m_aw = _ARTIST_WORKS_RE.match(target)
        if m_aw:
            artist = m_aw.group(1).strip()
            work_kind = m_aw.group(2)
            by_author = _match_tracks_by_author(artist, tracks, work_kind=work_kind)
            if by_author:
                return FastAction(
                    kind="play_artist_queue",
                    params={"artist": artist, "tracks": by_author, "prefer_mode": "auto"},
                )
            return None
        t_len = len(clean_text(target))
        if 2 <= t_len <= 7:
            matched = resolve_tracks(target, tracks, intent="play", min_score=0.88).best
            if matched:
                return FastAction(
                    kind="play_track",
                    params={"track": matched.track, "prefer_mode": "auto"},
                )
        # Do NOT blind-search raw ASR text online; let Qwen4-35B-A3b correct typos & call play_track!
        return None

    # 6. Spontaneous toddler poem utterance matching (STRICT guard!)
    # NEVER trigger for adult speakers, NEVER trigger on long sentences, and ONLY match poem verses (e.g. "鹅鹅鹅")!
    if speaker_kind != "adult" and 2 <= len(cleaned) <= 10 and not _DESCRIPTIVE_PLAY_RE.search(text):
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
