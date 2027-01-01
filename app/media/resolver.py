"""Policy-driven local media resolution with hard category/author constraints.

Matching is a pure read-only concern: it never downloads, plays, or mutates playback state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.media.pinyin_utils import MatchResult, rank_tracks_by_query

VALID_CATEGORIES = ("song", "music", "poem", "story")

# Categories allowed to participate in lyric-clause matching. Stories rely on title matching only.
_LYRIC_ALLOWED_CATEGORIES = {"song", "poem", "music"}


@dataclass(slots=True)
class TrackQuery:
    query: str
    author: str = ""
    category: str | None = None
    intent: str = "play"  # play | named_play | lyric_lookup | recite_match | background
    min_score: float = 0.82
    allow_lyrics: bool | None = None


@dataclass(slots=True)
class MatchOutcome:
    best: MatchResult | None = None
    candidates: list[MatchResult] = field(default_factory=list)
    reason: str = "no_match"  # matched | no_match | category_mismatch | author_mismatch
    requested_category: str | None = None
    alternatives: list[dict[str, Any]] = field(default_factory=list)


def default_allow_lyrics(intent: str, category: str | None) -> bool:
    """Lyric fragments are useful for songs/poems, never for stories or background-music queries."""
    if intent in ("lyric_lookup", "recite_match", "play"):
        if category is None:
            return True
        return category in _LYRIC_ALLOWED_CATEGORIES
    return False


def _summarize(match: MatchResult) -> dict[str, Any]:
    track = match.track
    return {
        "id": track.get("id"),
        "title": str(track.get("title") or ""),
        "author": str(track.get("author") or ""),
        "category": str(track.get("category") or ""),
        "score": round(float(match.score), 3),
        "match_type": match.match_type,
    }


def resolve_tracks(
    query: str,
    tracks: list[dict[str, Any]],
    *,
    category: str | None = None,
    author: str = "",
    intent: str = "play",
    min_score: float = 0.82,
    allow_lyrics: bool | None = None,
) -> MatchOutcome:
    """Resolve a query against an in-memory track list under strict constraints."""
    cat = (category or "").strip().lower() or None
    author_query = (author or "").strip()
    lyrics_ok = (
        default_allow_lyrics(intent, cat) if allow_lyrics is None else bool(allow_lyrics)
    )
    ranked = rank_tracks_by_query(
        query,
        tracks,
        allow_lyrics=lyrics_ok,
        category=cat,
        author=author_query,
    )
    if author_query and (not ranked or ranked[0].score < min_score):
        ranked_any_author = rank_tracks_by_query(
            query,
            tracks,
            allow_lyrics=lyrics_ok,
            category=cat,
        )
        if ranked_any_author and ranked_any_author[0].score >= min_score:
            return MatchOutcome(
                best=None,
                candidates=[],
                reason="author_mismatch",
                requested_category=cat,
                alternatives=[_summarize(m) for m in ranked_any_author[:3]],
            )

    best = ranked[0] if ranked and ranked[0].score >= min_score else None
    if best is not None:
        return MatchOutcome(
            best=best,
            candidates=ranked[:3],
            reason="matched",
            requested_category=cat,
        )

    if cat is not None:
        # Detect a strong title match in a different category so callers can explain/redirect
        # instead of silently crossing categories.
        other_tracks = [
            t
            for t in tracks
            if not t.get("is_blacklisted") and str(t.get("category") or "") != cat
        ]
        ranked_other = rank_tracks_by_query(
            query,
            other_tracks,
            allow_lyrics=False,
            category=None,
            author=author_query,
        )
        strong_other = [m for m in ranked_other if m.score >= min_score]
        if strong_other:
            return MatchOutcome(
                best=None,
                candidates=[],
                reason="category_mismatch",
                requested_category=cat,
                alternatives=[_summarize(m) for m in strong_other[:3]],
            )

    return MatchOutcome(
        best=None,
        candidates=ranked[:3],
        reason="no_match",
        requested_category=cat,
    )
