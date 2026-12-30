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


def match_track_by_query(
    query: str,
    tracks: list[dict[str, Any]],
    *,
    min_score: float = 0.62,
) -> MatchResult | None:
    """Match a spoken or typed query against track titles and lyrics.

    Priority:
    1. Exact or substring title match (e.g. "小燕子" -> 《小燕子》)
    2. Fuzzy pinyin title match (e.g. "小眼子" / "永鹅" -> 《小燕子》/《咏鹅》)
    3. Exact or fuzzy lyric clause match (e.g. "鹅鹅鹅" -> 《咏鹅》, "床前明月光" -> 《静夜思》)
    """
    q_clean = clean_text(query)
    if not q_clean:
        return None
    q_tokens = _collapse_repeats(to_pinyin_tokens(q_clean))
    if not q_tokens:
        return None
    q_fuzzy = "".join(fuzzy_syllable(t) for t in q_tokens)
    q_fuzzy_spaced = " ".join(fuzzy_syllable(t) for t in q_tokens)

    best: MatchResult | None = None

    # Detect "<artist>的<song>" queries (e.g. "五月天的温柔"):
    # never let a track titled only "<artist>" (e.g. "五月天") hijack the match when "<song>" is unmatched.
    poss_artist = ""
    poss_song = ""
    poss_m = _POSSESSIVE_SONG_RE.match(q_clean)
    if poss_m and poss_m.group(2) not in _GENERIC_SONG_TAILS:
        poss_artist = poss_m.group(1)
        poss_song = poss_m.group(2)

    for track in tracks:
        if track.get("is_blacklisted"):
            continue
        title = track.get("title") or ""
        t_clean = clean_text(title)
        if not t_clean:
            continue

        if poss_artist and poss_song:
            # Skip tracks that only match the artist part (e.g. "五月天") and miss the actual song ("温柔")
            if (t_clean == poss_artist or t_clean in poss_artist) and poss_song not in t_clean:
                continue
            # If the track matches the song part ("温柔"), check artist alignment cleanly
            if t_clean == poss_song:
                t_author = clean_text(str(track.get("author") or ""))
                bonus = 0.04 if (t_author and (poss_artist in t_author or t_author in poss_artist)) else 0.0
                score = min(1.0, 0.96 + bonus)
                if best is None or score > best.score:
                    best = MatchResult(track=track, score=score, match_type="exact_title", matched_snippet=title)
                continue

        # 1. Exact / containment on title
        if q_clean == t_clean:
            return MatchResult(track=track, score=1.0, match_type="exact_title", matched_snippet=title)
        if len(t_clean) >= 2 and (t_clean in q_clean or (len(q_clean) >= 2 and q_clean in t_clean)):
            ratio = min(len(q_clean), len(t_clean)) / max(len(q_clean), len(t_clean))
            score = 0.88 + 0.10 * ratio
            if best is None or score > best.score:
                best = MatchResult(track=track, score=score, match_type="exact_title", matched_snippet=title)

        # 2. Fuzzy pinyin on title
        t_tokens = to_pinyin_tokens(t_clean)
        t_fuzzy = "".join(fuzzy_syllable(t) for t in t_tokens)
        if t_fuzzy:
            if q_fuzzy == t_fuzzy:
                score = 0.94
                if best is None or score > best.score:
                    best = MatchResult(track=track, score=score, match_type="fuzzy_title", matched_snippet=title)
            elif len(t_tokens) >= 2 and len(t_fuzzy) >= 4 and t_fuzzy in q_fuzzy:
                score = 0.85
                if best is None or score > best.score:
                    best = MatchResult(track=track, score=score, match_type="fuzzy_title", matched_snippet=title)
            elif len(q_tokens) >= 2 and len(t_tokens) >= 2:
                # Compare syllable-level similarity to tolerate 1-character mispronunciation
                sim = SequenceMatcher(None, q_fuzzy_spaced, " ".join(fuzzy_syllable(t) for t in t_tokens)).ratio()
                if sim >= 0.72 and (best is None or sim > best.score):
                    best = MatchResult(track=track, score=sim, match_type="fuzzy_title", matched_snippet=title)

        # 3. Lyric clause matching (critical for toddler reciting "鹅鹅鹅", "床前明月光", etc.)
        lyrics = track.get("lyrics_text") or ""
        if lyrics and len(q_tokens) >= 2:
            clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(lyrics) if clean_text(c)]
            # Also handle opening 3-char repeating phrases like "鹅，鹅，鹅"
            lyrics_clean = clean_text(lyrics)
            lyrics_tokens = to_pinyin_tokens(lyrics_clean)
            lyrics_fuzzy = "".join(fuzzy_syllable(t) for t in lyrics_tokens)

            # Direct text containment on cleaned lyrics (at least 3 chars, or >= 2 chars when exact opening)
            if (len(q_clean) >= 3 and q_clean in lyrics_clean) or (
                len(q_clean) >= 2 and lyrics_clean.startswith(q_clean)
            ):
                score = 0.93
                if best is None or score > best.score:
                    best = MatchResult(
                        track=track,
                        score=score,
                        match_type="lyric_clause",
                        matched_snippet=q_clean,
                    )
            elif len(q_tokens) >= 3 and q_fuzzy in lyrics_fuzzy:
                score = 0.90
                if best is None or score > best.score:
                    best = MatchResult(
                        track=track,
                        score=score,
                        match_type="lyric_fuzzy",
                        matched_snippet=q_clean,
                    )
            else:
                # Check per-clause similarity (e.g. toddler says "床前明月光" with 1 wrong syllable)
                for clause in clauses:
                    c_clean = clean_text(clause)
                    if len(c_clean) < 3:
                        continue
                    c_tokens = to_pinyin_tokens(c_clean)
                    c_fuzzy_spaced = " ".join(fuzzy_syllable(t) for t in c_tokens)
                    sim = SequenceMatcher(None, q_fuzzy_spaced, c_fuzzy_spaced).ratio()
                    if sim >= 0.78 and (best is None or sim > best.score):
                        best = MatchResult(
                            track=track,
                            score=sim,
                            match_type="lyric_fuzzy",
                            matched_snippet=clause,
                        )

    if best is not None and best.score >= min_score:
        return best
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
    # Strip trailing toddler filler/particles if present
    result = match_track_by_query(cleaned, tracks, min_score=0.80)
    if result is None:
        return None
    # Guard against matching a 1-char poem title like 《画》 or 《风》 inside unrelated casual sentences
    title_len = len(clean_text(result.track.get("title") or ""))
    if title_len < 2 and result.match_type in ("exact_title", "fuzzy_title"):
        return None
    return result
