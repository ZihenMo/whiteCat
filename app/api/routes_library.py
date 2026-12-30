"""Tracks, weekly ear-training playlist, multi-file upload, and Bilibili search/import routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from app.media.lyrics import fetch_best_lyrics

router = APIRouter(prefix="/api", tags=["library"])


class CreateTrackRequest(BaseModel):
    title: str
    category: str = "poem"
    author: str = ""
    lyrics_text: str = ""
    imagery_note: str = ""
    add_to_weekly: bool = False


class UpdateTrackRequest(BaseModel):
    title: str | None = None
    category: str | None = None
    author: str | None = None
    lyrics_text: str | None = None
    imagery_note: str | None = None
    is_blacklisted: bool | None = None


class PlayTrackRequest(BaseModel):
    prefer_mode: str = "auto"  # "auto" | "audio" | "tts"


class ImportUrlRequest(BaseModel):
    url: str
    title: str | None = None
    category: str = "song"
    add_to_weekly: bool = False


class BilibiliSearchRequest(BaseModel):
    query: str
    category: str = "song"
    auto_cache_first: bool = False
    add_to_weekly: bool = False


class WeeklyPlaylistUpdateRequest(BaseModel):
    track_ids: list[int]


class WeeklyToggleRequest(BaseModel):
    in_weekly: bool


class FetchLyricsRequest(BaseModel):
    title: str | None = None
    author: str | None = None
    force: bool = True


@router.get("/tracks")
async def list_tracks(
    request: Request,
    category: str | None = None,
    search: str | None = None,
    weekly_only: bool = False,
    include_blacklisted: bool = False,
) -> dict[str, Any]:
    rt = request.app.state.runtime
    if weekly_only:
        items = await rt.repo.get_weekly_playlist()
    else:
        items = await rt.repo.list_tracks(
            category=category,
            include_blacklisted=include_blacklisted,
            search=search,
        )
    return {"tracks": items, "count": len(items)}


@router.post("/tracks")
async def create_track(body: CreateTrackRequest, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="曲目标题不能为空")
    track = await rt.repo.create_track(
        title=body.title,
        category=body.category,
        author=body.author,
        lyrics_text=body.lyrics_text,
        imagery_note=body.imagery_note,
        source_type="tts_only",
        add_to_weekly=body.add_to_weekly,
    )
    return {"track": track}


@router.post("/tracks/upload")
async def upload_tracks(
    request: Request,
    files: list[UploadFile] = File(...),
    category: str = Form("song"),
    add_to_weekly: bool = Form(False),
) -> dict[str, Any]:
    rt = request.app.state.runtime
    created: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for f in files:
        try:
            content = await f.read()
            track = await rt.library.save_uploaded_audio(
                filename=f.filename or "upload.mp3",
                content=content,
                category=category,
                add_to_weekly=add_to_weekly,
            )
            created.append(track)
        except Exception as exc:
            errors.append({"filename": f.filename or "", "error": str(exc)})
    if not created and errors:
        raise HTTPException(status_code=400, detail=errors[0]["error"])
    return {"created": created, "errors": errors}


@router.post("/tracks/import-url")
async def import_track_url(body: ImportUrlRequest, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    try:
        track = await rt.fetcher.import_url(
            body.url,
            title=body.title,
            category=body.category,
            add_to_weekly=body.add_to_weekly,
        )
        return {"track": track}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"导入失败：{exc}") from exc


@router.post("/tracks/search-bilibili")
async def search_bilibili(body: BilibiliSearchRequest, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    if not body.query.strip():
        raise HTTPException(status_code=400, detail="请输入搜索关键词")
    if body.auto_cache_first:
        track = await rt.fetcher.search_and_cache(
            body.query,
            category=body.category,
            add_to_weekly=body.add_to_weekly,
        )
        if track is None:
            raise HTTPException(status_code=404, detail="未找到适合宝宝的音频结果")
        return {"track": track}

    candidates = await rt.fetcher.search_candidates(body.query, category_hint=body.category, limit=6)
    return {
        "candidates": [
            {
                "title": c.title,
                "url": c.url,
                "duration_sec": c.duration_sec,
                "uploader": c.uploader,
                "score": round(c.score, 2),
            }
            for c in candidates
        ]
    }


@router.post("/tracks/scan")
async def scan_local_tracks(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    added = await rt.library.scan_local_assets()
    return {"added": added}


@router.post("/tracks/{track_id}/play")
async def play_track_by_id(
    track_id: int,
    request: Request,
    body: PlayTrackRequest | None = None,
) -> dict[str, Any]:
    rt = request.app.state.runtime
    track = await rt.repo.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="曲目不存在")
    prefer = body.prefer_mode if body else "auto"
    await rt.player.play_single(track, prefer_mode=prefer)
    return {"ok": True, "track": track, "playback": rt.player.snapshot.to_dict()}


@router.patch("/tracks/{track_id}")
async def patch_track(track_id: int, body: UpdateTrackRequest, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    updates = body.model_dump(exclude_none=True)
    updated = await rt.repo.update_track(track_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail="曲目不存在")
    return {"track": updated}


@router.post("/tracks/{track_id}/lyrics/fetch")
async def fetch_track_lyrics(
    track_id: int,
    request: Request,
    body: FetchLyricsRequest | None = None,
) -> dict[str, Any]:
    """Search and persist matched synced LRC lyrics using title, author, and track duration."""
    rt = request.app.state.runtime
    track = await rt.repo.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="曲目不存在")
    req = body or FetchLyricsRequest()
    if not req.force and (track.get("lyrics_text") or "").strip():
        return {"ok": True, "cached": True, "track": track}

    search_title = (req.title if req.title is not None else track.get("title") or "").strip()
    search_author = (req.author if req.author is not None else track.get("author") or "").strip()
    dur = float(track.get("duration_sec") or 0.0)
    matched = await fetch_best_lyrics(search_title, author=search_author, duration_sec=dur)
    if not matched:
        return {"ok": False, "detail": "未找到匹配的歌词（纯音乐或冷门版本可能无歌词）", "track": track}

    updates: dict[str, Any] = {"lyrics_text": matched["lyrics"]}
    if not (track.get("author") or "").strip() and matched.get("matched_artist"):
        updates["author"] = matched["matched_artist"]
    updated = await rt.repo.update_track(track_id, updates)
    assert updated is not None

    # Update active playback snapshot immediately if this track is playing right now
    cur_track = rt.player.snapshot.current_track
    if cur_track and int(cur_track.get("id") or -1) == track_id:
        rt.player.snapshot.current_track = updated
        await rt.player._emit_state()

    return {
        "ok": True,
        "cached": False,
        "source": matched["source"],
        "matched_title": matched["matched_title"],
        "matched_artist": matched["matched_artist"],
        "duration_diff_sec": matched["duration_diff_sec"],
        "track": updated,
    }


@router.delete("/tracks/{track_id}")
async def remove_track(track_id: int, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    existing = await rt.repo.get_track(track_id)
    if not existing:
        raise HTTPException(status_code=404, detail="曲目不存在")
    await rt.repo.delete_track(track_id)
    # Remove cached audio file only if it lives under data/assets/cache or uploads
    if existing.get("audio_path"):
        p = rt.config.resolve_data_file(existing["audio_path"])
        try:
            if p is not None and p.exists() and rt.config.assets_dir in p.resolve().parents:
                p.unlink()
        except Exception:
            pass
    return {"deleted": True, "id": track_id}


@router.get("/playlists/weekly")
async def get_weekly_playlist(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    tracks = await rt.repo.get_weekly_playlist()
    return {"tracks": tracks, "count": len(tracks)}


@router.put("/playlists/weekly")
async def put_weekly_playlist(body: WeeklyPlaylistUpdateRequest, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    tracks = await rt.repo.set_weekly_playlist(body.track_ids)
    return {"tracks": tracks, "count": len(tracks)}


@router.post("/playlists/weekly/{track_id}")
async def toggle_weekly_item(
    track_id: int,
    body: WeeklyToggleRequest,
    request: Request,
) -> dict[str, Any]:
    rt = request.app.state.runtime
    tracks = await rt.repo.toggle_weekly_track(track_id, body.in_weekly)
    return {"tracks": tracks, "count": len(tracks)}
