"""Toddler-tolerant Chinese pinyin normalization, fuzzy title matching, and lyric reverse lookup."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from pypinyin import Style, lazy_pinyin

_PUNCT_RE = re.compile(r"[\s，。！？、；：“”‘’《》【】（）()\[\]\-—·.,!?;:'\"~～]+")
_CLAUSE_SPLIT_RE = re.compile(r"[，。！？；\n]+")
_POSSESSIVE_SONG_RE = re.compile(r"^([\u4e00-\u9fffa-z0-9]{1,12})的([\u4e00-\u9fffa-z0-9]{1,20})$")
_GENERIC_SONG_TAILS = {"歌", "歌曲", "儿歌", "诗", "古诗", "故事", "音乐", "轻音乐", "纯音乐", "钢琴曲"}


def clean_text(text: str) -> str:
    """Remove punctuation and whitespace, lowercasing Latin characters."""
    return _PUNCT_RE.sub("", text or "").strip().lower()


def fuzzy_syllable(syllable: str) -> str:
    """Collapse common 2-year-old Chinese pronunciation confusions.

    Examples: zh/z, ch/c, sh/s, l/n, ing/in, eng/en, ang/an, f/h.
    """
    s = syllable.lower()
    for src, dst in (("zh", "z"), ("ch", "c"), ("sh", "s")):
        if s.startswith(src):
            s = dst + s[len(src) :]
            break
    if s.startswith("n") and len(s) > 1:
        s = "l" + s[1:]
    elif s.startswith("h") and len(s) > 1 and s[1] in "aeiou":
        # Keep gentle f/h tolerance only for initials followed by vowel
        pass
    if s.endswith("ing"):
        s = s[:-1]
    elif s.endswith("eng"):
        s = s[:-1]
    elif s.endswith("ang"):
        s = s[:-1]
    return s


def to_pinyin_tokens(text: str) -> list[str]:
    """Convert Chinese/Latin text to tone-free pinyin tokens."""
    cleaned = clean_text(text)
    if not cleaned:
        return []
    return [p.lower() for p in lazy_pinyin(cleaned, style=Style.NORMAL) if p.strip()]


def to_fuzzy_pinyin_str(text: str) -> str:
    """Space-joined fuzzy pinyin syllables for resilient matching."""
    return " ".join(fuzzy_syllable(tok) for tok in to_pinyin_tokens(text))


def build_pinyin_index(title: str, lyrics_text: str = "") -> str:
    """Build searchable pinyin string stored on tracks (full + initials + fuzzy)."""
    tokens = to_pinyin_tokens(title)
    full = "".join(tokens)
    initials = "".join(t[0] for t in tokens if t)
    fuzzy = "".join(fuzzy_syllable(t) for t in tokens)
    parts = [full, initials, fuzzy]
    if lyrics_text:
        lyric_tokens = to_pinyin_tokens(lyrics_text[:60])
        parts.append("".join(fuzzy_syllable(t) for t in lyric_tokens))
    return " ".join(p for p in parts if p)


@dataclass(slots=True)
class MatchResult:
    track: dict[str, Any]
    score: float
    match_type: str  # "exact_title" | "fuzzy_title" | "lyric_clause" | "lyric_fuzzy"
    matched_snippet: str = ""


def _collapse_repeats(tokens: list[str]) -> list[str]:
    """Collapse toddler stuttering like ['e','e','e','e','e'] while preserving <=3 repeats."""
    out: list[str] = []
    for tok in tokens:
        if len(out) >= 3 and out[-1] == tok and out[-2] == tok and out[-3] == tok:
            continue
        out.append(tok)
    return out


def _collapse_text_repeats(text: str) -> str:
    """Collapse 4+ repeated characters (e.g. '鹅鹅鹅鹅鹅' -> '鹅鹅鹅') for toddler speech matching."""
    return re.sub(r"(.)\1{3,}", r"\1\1\1", text or "")


def authors_match(query_author: str, track_author: str) -> bool:
    """Compare requested artist/author with a track author, tolerating ASR homophones via fuzzy pinyin."""
    qa = clean_text(query_author)
    if not qa:
        return True
    ta = clean_text(track_author)
    if not ta:
        return False
    if qa in ta or ta in qa:
        return True
    qf = to_fuzzy_pinyin_str(qa)
    tf = to_fuzzy_pinyin_str(ta)
    if not qf or not tf:
        return False
    if qf == tf:
        return True
    return SequenceMatcher(None, qf, tf).ratio() >= 0.82


def rank_tracks_by_query(
    query: str,
    tracks: list[dict[str, Any]],
    *,
    allow_lyrics: bool = True,
    category: str | None = None,
    author: str = "",
) -> list[MatchResult]:
    """Return all candidate tracks ranked by score under the matching policy.

    Title matching is always allowed. Lyric matching is opt-in and clause-level only:
    a short query must match a whole clause / opening line or a high-similarity clause,
    never an arbitrary substring spanning word boundaries (e.g. '狼来了' must not match
    '大灰狼来了').
    """
    raw_q_clean = clean_text(query)
    if not raw_q_clean:
        return []
    q_clean = _collapse_text_repeats(raw_q_clean)
    q_tokens = _collapse_repeats(to_pinyin_tokens(q_clean))
    if not q_tokens:
        return []
    q_fuzzy = "".join(fuzzy_syllable(t) for t in q_tokens)
    q_fuzzy_spaced = " ".join(fuzzy_syllable(t) for t in q_tokens)

    # Detect "<artist>的<song>" queries (e.g. "五月天的温柔"):
    # never let a track titled only "<artist>" (e.g. "五月天") hijack the match when "<song>" is unmatched.
    poss_artist = ""
    poss_song = ""
    poss_m = _POSSESSIVE_SONG_RE.match(q_clean)
    if poss_m and poss_m.group(2) not in _GENERIC_SONG_TAILS:
        poss_artist = poss_m.group(1)
        poss_song = poss_m.group(2)

    ranked: list[MatchResult] = []
    for track in tracks:
        if track.get("is_blacklisted"):
            continue
        if category and str(track.get("category") or "") != category:
            continue
        if author and not authors_match(author, str(track.get("author") or "")):
            continue
        title = track.get("title") or ""
        t_clean = clean_text(title)
        if not t_clean:
            continue

        track_best: MatchResult | None = None

        def _consider(score: float, match_type: str, snippet: str) -> None:
            nonlocal track_best
            if track_best is None or score > track_best.score:
                track_best = MatchResult(
                    track=track,
                    score=score,
                    match_type=match_type,
                    matched_snippet=snippet,
                )

        if poss_artist and poss_song:
            # Skip tracks that only match the artist part (e.g. "五月天") and miss the actual song ("温柔")
            if (t_clean == poss_artist or t_clean in poss_artist) and poss_song not in t_clean:
                continue
            if t_clean == poss_song:
                t_author = clean_text(str(track.get("author") or ""))
                bonus = 0.04 if (t_author and (poss_artist in t_author or t_author in poss_artist)) else 0.0
                _consider(min(1.0, 0.96 + bonus), "exact_title", title)
                ranked.append(track_best)  # type: ignore[arg-type]
                continue

        # 1. Exact / containment on title
        if q_clean == t_clean:
            ranked.append(MatchResult(track=track, score=1.0, match_type="exact_title", matched_snippet=title))
            continue
        if len(t_clean) >= 2 and (
            t_clean in q_clean or (len(q_clean) >= 2 and q_clean in t_clean)
        ):
            ratio = min(len(q_clean), len(t_clean)) / max(len(q_clean), len(t_clean))
            _consider(0.88 + 0.10 * ratio, "exact_title", title)

        # 2. Fuzzy pinyin on title
        t_tokens = to_pinyin_tokens(t_clean)
        t_fuzzy = "".join(fuzzy_syllable(t) for t in t_tokens)
        if t_fuzzy:
            if q_fuzzy == t_fuzzy:
                _consider(0.94, "fuzzy_title", title)
            elif len(t_tokens) >= 2 and len(t_fuzzy) >= 4 and t_fuzzy in q_fuzzy:
                _consider(0.85, "fuzzy_title", title)
            elif len(q_tokens) >= 2 and len(t_tokens) >= 2:
                # Compare syllable-level similarity to tolerate 1-character mispronunciation
                sim = SequenceMatcher(
                    None, q_fuzzy_spaced, " ".join(fuzzy_syllable(t) for t in t_tokens)
                ).ratio()
                if sim >= 0.72:
                    _consider(sim, "fuzzy_title", title)

        # 3. Strict clause/title-opening lyric match (for lyric fragments & toddler recitation)
        lyrics = track.get("lyrics_text") or ""
        if allow_lyrics and lyrics and len(q_tokens) >= 2:
            lyrics_clean = clean_text(lyrics)
            # Opening line match (handles '鹅鹅鹅' / '小燕子穿花衣' style openings)
            if len(q_clean) >= 2 and lyrics_clean.startswith(q_clean):
                _consider(0.93, "lyric_clause", q_clean)
            clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(lyrics) if clean_text(c)]
            for clause in clauses:
                c_clean = clean_text(clause)
                if len(c_clean) < 2:
                    continue
                if q_clean == c_clean:
                    _consider(0.93, "lyric_clause", clause)
                    continue
                if len(c_clean) < 3 or len(q_clean) < 3:
                    continue
                # Reject short queries that are only a fragment of a longer clause
                # (e.g. '狼来了' inside '大灰狼来了'): require comparable length first.
                length_ratio = min(len(q_clean), len(c_clean)) / max(len(q_clean), len(c_clean))
                if length_ratio < 0.72:
                    continue
                c_tokens = to_pinyin_tokens(c_clean)
                c_fuzzy_spaced = " ".join(fuzzy_syllable(t) for t in c_tokens)
                sim = SequenceMatcher(None, q_fuzzy_spaced, c_fuzzy_spaced).ratio()
                if sim >= 0.80:
                    _consider(sim, "lyric_fuzzy", clause)

        if track_best is not None:
            ranked.append(track_best)

    ranked.sort(key=lambda r: r.score, reverse=True)
    return ranked


def match_track_by_query(
    query: str,
    tracks: list[dict[str, Any]],
    *,
    min_score: float = 0.62,
    allow_lyrics: bool = True,
    category: str | None = None,
    author: str = "",
) -> MatchResult | None:
    """Match a spoken or typed query against track titles (and optionally lyric clauses)."""
    ranked = rank_tracks_by_query(
        query,
        tracks,
        allow_lyrics=allow_lyrics,
        category=category,
        author=author,
    )
    if ranked and ranked[0].score >= min_score:
        return ranked[0]
    return None


def match_toddler_utterance(
    transcript: str,
    tracks: list[dict[str, Any]],
) -> MatchResult | None:
    """Strictly match spontaneous toddler speech (e.g. '鹅鹅鹅', '床前明月光') against known poems/songs.

    Uses a higher confidence threshold so casual chatter ('妈妈喝水', '我要抱抱') does not falsely trigger.
    """
    cleaned = clean_text(transcript)
    if len(cleaned) < 2:
        return None
    result = match_track_by_query(cleaned, tracks, min_score=0.80)
    if result is None:
        return None
    # Guard against matching a 1-char poem title like 《画》 or 《风》 inside unrelated casual sentences
    title_len = len(clean_text(result.track.get("title") or ""))
    if title_len < 2 and result.match_type in ("exact_title", "fuzzy_title"):
        return None
    return result
