"""Media playback orchestration: resolve -> fetch/search -> play, with strict category contracts."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from app.media.resolver import VALID_CATEGORIES

logger = logging.getLogger(__name__)

BeforePlay = Callable[[], Awaitable[None]]

# Internal fetch category -> stored track category.
_STORED_CATEGORY = {"background": "music"}


class MediaPlaybackService:
    """Thin orchestration over the local resolver, online fetcher, and player.

    Category is a hard constraint: local resolution is filtered by category, online fetches
    use the same category, and the resolved/imported track is validated before playback.
    """

    def __init__(self, host: Any) -> None:
        self.host = host

    async def play_track_object(
        self,
        track: dict[str, Any],
        *,
        source: str,
        prefer_mode: str = "auto",
        before_play: BeforePlay | None = None,
        match: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        host = self.host
        if before_play is not None:
            await before_play()
        host.memory.clear_pending_action()
        await host._clear_suspended_memory()
        await host._set_duck_level(1.0, "play_media")
        host._remember_played_track(track)
        await host.player.play_single(track, prefer_mode=prefer_mode)
        await host._set_state("PLAYING_MEDIA")
        await host._emit("working_memory", host.memory.to_public_dict())
        result: dict[str, Any] = {
            "ok": True,
            "source": source,
            "title": str(track.get("title") or ""),
            "track_id": track.get("id"),
            "category": str(track.get("category") or ""),
            "track": track,
        }
        if match:
            result["match"] = match
        return result

    async def fetch_online_track(
        self,
        query: str,
        *,
        author: str = "",
        category: str = "song",
        exclude_urls: set[str] | None = None,
    ) -> dict[str, Any]:
        host = self.host
        if not host.config.media.enable_bilibili_search:
            return {
                "ok": False,
                "reason": "search_disabled",
                "query": query,
                "category": category,
            }
        search_kwargs: dict[str, Any] = {"category": category}
        if author:
            search_kwargs["author"] = author
        if exclude_urls:
            search_kwargs["exclude_urls"] = exclude_urls
        try:
            track = await host.fetcher.search_and_cache(query, **search_kwargs)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Online fetch failed for '%s': %s", query, exc)
            return {
                "ok": False,
                "reason": "search_error",
                "query": query,
                "category": category,
                "error": str(exc),
            }
        if not track:
            return {
                "ok": False,
                "reason": "not_found",
                "query": query,
                "category": category,
            }
        expected_categories = (
            {"music", "song"} if category == "background" else {_STORED_CATEGORY.get(category, category)}
        )
        actual_category = str(track.get("category") or "")
        if expected_categories and actual_category not in expected_categories:
            return {
                "ok": False,
                "reason": "category_mismatch",
                "query": query,
                "category": category,
                "track": track,
                "message": f"搜索到的曲目分类是 {actual_category}，不符合请求的 {category}",
            }
        return {
            "ok": True,
            "source": "online",
            "query": query,
            "category": actual_category,
            "track": track,
        }

    async def play_track(
        self,
        *,
        query: str,
        author: str = "",
        category: str = "",
        prefer_mode: str = "auto",
        allow_local: bool = True,
        exclude_urls: set[str] | None = None,
        before_play: BeforePlay | None = None,
    ) -> dict[str, Any]:
        """Unified play_track tool behavior: local resolve, then same-category online search."""
        host = self.host
        clean_query = (query or "").strip()
        clean_author = (author or "").strip()
        cat = (category or "").strip().lower()
        if cat not in VALID_CATEGORIES:
            return {
                "ok": False,
                "reason": "invalid_category",
                "query": clean_query,
                "category": cat,
                "allowed_categories": list(VALID_CATEGORIES),
            }
        if not clean_query:
            return {"ok": False, "reason": "empty_query", "category": cat}

        local_hint: dict[str, Any] | None = None
        alternatives: list[dict[str, Any]] = []
        if allow_local:
            outcome = await host.library.resolve_track(
                clean_query,
                category=cat,
                author=clean_author,
                intent="play",
                min_score=0.82,
            )
            if outcome.best is not None:
                track = outcome.best.track
                actual_cat = str(track.get("category") or "")
                if actual_cat != cat:
                    return {
                        "ok": False,
                        "reason": "category_mismatch",
                        "query": clean_query,
                        "category": cat,
                        "track": track,
                    }
                return await self.play_track_object(
                    track,
                    source="local",
                    prefer_mode=prefer_mode,
                    before_play=before_play,
                    match={
                        "type": outcome.best.match_type,
                        "score": round(float(outcome.best.score), 3),
                    },
                )
            alternatives = list(outcome.alternatives)
            if outcome.reason in ("category_mismatch", "author_mismatch"):
                local_hint = {
                    "reason": outcome.reason,
                    "alternatives": alternatives,
                }

        online = await self.fetch_online_track(
            clean_query,
            author=clean_author,
            category=cat,
            exclude_urls=exclude_urls,
        )
        if online.get("ok"):
            track = online["track"]
            result = await self.play_track_object(
                track,
                source="online",
                prefer_mode="audio",
                before_play=before_play,
                match={"type": "online_search", "score": 1.0},
            )
            result["query"] = clean_query
            return result

        failure: dict[str, Any] = {
            "ok": False,
            "reason": str(online.get("reason") or "not_found"),
            "query": clean_query,
            "category": cat,
        }
        for key in ("error", "message", "track"):
            if online.get(key) is not None:
                failure[key] = online[key]
        if local_hint:
            failure["local_match_hint"] = local_hint
        elif alternatives:
            failure["alternatives"] = alternatives
        return failure

    async def play_background_music(
        self,
        query: str = "",
        *,
        before_play: BeforePlay | None = None,
    ) -> dict[str, Any]:
        host = self.host
        clean_query = (query or "").strip() or "轻柔学习背景音乐"
        for local_cat in ("music", "song"):
            outcome = await host.library.resolve_track(
                clean_query,
                category=local_cat,
                intent="background",
                min_score=0.82,
            )
            if outcome.best is not None:
                result = await self.play_track_object(
                    outcome.best.track,
                    source="local",
                    prefer_mode="audio",
                    before_play=before_play,
                    match={
                        "type": outcome.best.match_type,
                        "score": round(float(outcome.best.score), 3),
                    },
                )
                return result

        online = await self.fetch_online_track(
            clean_query,
            category="background",
        )
        if online.get("ok"):
            result = await self.play_track_object(
                online["track"],
                source="online",
                prefer_mode="audio",
                before_play=before_play,
                match={"type": "online_search", "score": 1.0},
            )
            result["query"] = clean_query
            return result
        return {
            "ok": False,
            "reason": str(online.get("reason") or "not_found"),
            "query": clean_query,
            "category": "background",
        }
