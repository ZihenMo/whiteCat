"""Synced LRC lyrics fetcher (NetEase primary + LRCLIB fallback) with title, artist, and duration matching."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_LRC_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]")
_CLEAN_RE = re.compile(r"[\s《》【】（）()\-—·.,!?;:'\"~～/\\]+")
_LIVE_OR_ALT_KEYWORDS = ("live", "现场", "伴奏", "instrumental", "翻唱", "dj", "remix", "纯音乐", "钢琴版")


@dataclass(slots=True)
class LyricCandidate:
    source: str
    song_id: str
    title: str
    artist: str
    duration_sec: float
    score: float
    synced_lyrics: str = ""


def _norm(text: str) -> str:
    return _CLEAN_RE.sub("", (text or "").strip().lower())


def parse_lrc(lrc_text: str) -> list[dict[str, Any]]:
    """Parse LRC text into sorted [{time_sec, text}, ...] entries."""
    if not lrc_text:
        return []
    entries: list[dict[str, Any]] = []
    for raw_line in lrc_text.splitlines():
        matches = list(_LRC_TIME_RE.finditer(raw_line))
        if not matches:
            continue
        lyric_body = _LRC_TIME_RE.sub("", raw_line).strip()
        if not lyric_body:
            continue
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac = m.group(3) or "0"
            ms = int(frac.ljust(3, "0")[:3])
            t_sec = round(mins * 60.0 + secs + ms / 1000.0, 3)
            entries.append({"time_sec": t_sec, "text": lyric_body})
    entries.sort(key=lambda item: item["time_sec"])
    return entries


def score_lyric_candidate(
    cand_title: str,
    cand_artists: list[str] | str,
    cand_duration_sec: float,
    *,
    query_title: str,
    query_author: str = "",
    target_duration_sec: float = 0.0,
) -> float:
    """Rank a lyric search candidate by title similarity, artist match, and duration closeness."""
    raw_q = (query_title or "").strip()
    raw_a = (query_author or "").strip()
    tokens = [t for t in re.split(r"[\s\-—]+", raw_q) if t]

    cand_t_norm = _norm(cand_title)
    if isinstance(cand_artists, list):
        artist_list = [str(a).strip() for a in cand_artists if str(a).strip()]
    else:
        artist_list = [str(cand_artists).strip()] if str(cand_artists).strip() else []
    cand_a_joined = " / ".join(artist_list)
    cand_a_norm = _norm(cand_a_joined)

    q_norm = _norm(raw_q)
    a_norm = _norm(raw_a)
    score = 0.0

    # 1. Title matching (handle both "冰雨" and combined "刘德华 冰雨")
    title_score = 0.0
    if q_norm and cand_t_norm == q_norm:
        title_score = 5.0
    elif q_norm and (cand_t_norm in q_norm or q_norm in cand_t_norm):
        title_score = 3.5
    else:
        non_artist_tokens = [tok for tok in tokens if _norm(tok) and _norm(tok) not in cand_a_norm]
        check_tokens = non_artist_tokens or tokens
        matched_tokens = sum(1 for tok in check_tokens if _norm(tok) and _norm(tok) in cand_t_norm)
        if matched_tokens:
            title_score = 3.0 * (matched_tokens / max(1, len(check_tokens)))
    # Never accept a candidate whose title doesn't match the requested song name at all!
    if title_score <= 0.0:
        return -10.0
    score += title_score

    # 2. Artist matching (explicit author or embedded artist token in query title)
    if a_norm:
        if a_norm in cand_a_norm or cand_a_norm in a_norm:
            score += 3.5
        else:
            score -= 1.0
    elif len(tokens) >= 2 and cand_a_norm:
        if any(_norm(tok) and _norm(tok) in cand_a_norm for tok in tokens):
            score += 3.0

    # 3. Duration version matching (crucial to distinguish studio vs live / cut versions)
    if target_duration_sec > 5.0 and cand_duration_sec > 5.0:
        diff = abs(cand_duration_sec - target_duration_sec)
        if diff <= 3.0:
            score += 4.0
        elif diff <= 8.0:
            score += 2.5
        elif diff <= 15.0:
            score += 1.0
        elif diff <= 25.0:
            score -= 0.8
        else:
            score -= 3.0

    # 4. Prefer studio original over Live/cover/instrumental unless user asked for it
    lower_cand = (cand_title or "").lower()
    lower_query = raw_q.lower()
    for kw in _LIVE_OR_ALT_KEYWORDS:
        if kw in lower_cand and kw not in lower_query:
            score -= 1.2
            break

    return round(score, 3)


async def _fetch_netease_lyrics(
    title: str,
    *,
    author: str = "",
    duration_sec: float = 0.0,
    limit: int = 10,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any] | None:
    search_kw = f"{author} {title}".strip() if author and author.lower() not in title.lower() else title.strip()
    if not search_kw:
        return None
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Referer": "https://music.163.com/",
    }
    client_kwargs: dict[str, Any] = {
        "timeout": 8.0,
        "headers": headers,
        "follow_redirects": True,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.get(
                "https://music.163.com/api/search/get/",
                params={"s": search_kw, "type": 1, "limit": limit},
            )
            resp.raise_for_status()
            payload = resp.json()
            songs = (payload.get("result") or {}).get("songs") or []
            ranked: list[LyricCandidate] = []
            for s in songs:
                if not isinstance(s, dict) or not s.get("id"):
                    continue
                s_name = str(s.get("name") or "").strip()
                artists = [str(a.get("name") or "").strip() for a in (s.get("artists") or []) if isinstance(a, dict)]
                dur_s = float(s.get("duration") or 0.0) / 1000.0
                sc = score_lyric_candidate(
                    s_name,
                    artists,
                    dur_s,
                    query_title=title,
                    query_author=author,
                    target_duration_sec=duration_sec,
                )
                ranked.append(
                    LyricCandidate(
                        source="netease",
                        song_id=str(s["id"]),
                        title=s_name,
                        artist=" / ".join(a for a in artists if a),
                        duration_sec=round(dur_s, 1),
                        score=sc,
                    )
                )
            ranked.sort(key=lambda c: c.score, reverse=True)
            for cand in ranked[:4]:
                if cand.score < 1.0:
                    continue
                l_resp = await client.get(
                    "https://music.163.com/api/song/lyric",
                    params={"os": "osx", "id": cand.song_id, "lv": -1, "kv": -1, "tv": -1},
                )
                l_resp.raise_for_status()
                l_json = l_resp.json()
                lrc = str(((l_json.get("lrc") or {}).get("lyric")) or "").strip()
                if lrc and len(lrc) >= 12:
                    diff = round(abs(cand.duration_sec - duration_sec), 1) if duration_sec > 0 and cand.duration_sec > 0 else None
                    return {
                        "source": "netease",
                        "lyrics": lrc,
                        "matched_title": cand.title,
                        "matched_artist": cand.artist,
                        "matched_duration_sec": cand.duration_sec,
                        "duration_diff_sec": diff,
                        "score": cand.score,
                    }
    except Exception as exc:
        logger.warning("NetEase lyrics fetch failed for %r: %s", search_kw, exc)
    return None


async def _fetch_lrclib_lyrics(
    title: str,
    *,
    author: str = "",
    duration_sec: float = 0.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any] | None:
    params: dict[str, Any] = {"q": f"{author} {title}".strip()}
    client_kwargs: dict[str, Any] = {"timeout": 8.0, "follow_redirects": True}
    if transport is not None:
        client_kwargs["transport"] = transport
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.get("https://lrclib.net/api/search", params=params)
            resp.raise_for_status()
            items = resp.json()
            if not isinstance(items, list):
                return None
            ranked: list[LyricCandidate] = []
            for it in items:
                if not isinstance(it, dict):
                    continue
                lrc = str(it.get("syncedLyrics") or it.get("plainLyrics") or "").strip()
                if not lrc:
                    continue
                c_title = str(it.get("trackName") or "").strip()
                c_artist = str(it.get("artistName") or "").strip()
                c_dur = float(it.get("duration") or 0.0)
                sc = score_lyric_candidate(
                    c_title,
                    c_artist,
                    c_dur,
                    query_title=title,
                    query_author=author,
                    target_duration_sec=duration_sec,
                )
                ranked.append(
                    LyricCandidate(
                        source="lrclib",
                        song_id=str(it.get("id") or ""),
                        title=c_title,
                        artist=c_artist,
                        duration_sec=round(c_dur, 1),
                        score=sc,
                        synced_lyrics=lrc,
                    )
                )
            ranked.sort(key=lambda c: c.score, reverse=True)
            if ranked and ranked[0].score >= 1.0:
                best = ranked[0]
                diff = round(abs(best.duration_sec - duration_sec), 1) if duration_sec > 0 and best.duration_sec > 0 else None
                return {
                    "source": "lrclib",
                    "lyrics": best.synced_lyrics,
                    "matched_title": best.title,
                    "matched_artist": best.artist,
                    "matched_duration_sec": best.duration_sec,
                    "duration_diff_sec": diff,
                    "score": best.score,
                }
    except Exception as exc:
        logger.warning("LRCLIB lyrics fetch failed for %r: %s", title, exc)
    return None


async def fetch_best_lyrics(
    title: str,
    *,
    author: str = "",
    duration_sec: float = 0.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any] | None:
    """Fetch best-matching synced LRC lyrics (NetEase primary -> LRCLIB fallback)."""
    res = await _fetch_netease_lyrics(
        title,
        author=author,
        duration_sec=duration_sec,
        transport=transport,
    )
    if res:
        return res
    return await _fetch_lrclib_lyrics(
        title,
        author=author,
        duration_sec=duration_sec,
        transport=transport,
    )
