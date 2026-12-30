"""Toddler moments (utterances & voice recordings) and ear-training statistics routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

router = APIRouter(prefix="/api", tags=["moments"])


class StartRecordingRequest(BaseModel):
    track_id: int | None = None
    note: str = ""
    announce: bool = True


class UpdateMomentRequest(BaseModel):
    note: str | None = None
    is_starred: bool | None = None
    track_id: int | None = None


@router.get("/moments")
async def list_moments(
    request: Request,
    limit: int = 50,
    starred_only: bool = False,
    track_id: int | None = None,
) -> dict[str, Any]:
    rt = request.app.state.runtime
    items = await rt.repo.list_moments(limit=limit, starred_only=starred_only, track_id=track_id)
    return {
        "moments": items,
        "count": len(items),
        "is_recording": rt.state_machine.state == "RECORDING_CLIP",
    }


@router.get("/moments/{moment_id}/audio")
async def stream_moment_audio(moment_id: int, request: Request) -> FileResponse:
    rt = request.app.state.runtime
    moment = await rt.repo.get_moment(moment_id)
    if not moment or not moment.get("audio_clip_path"):
        raise HTTPException(status_code=404, detail="未找到对应原声录音")
    clip_path = rt.config.resolve_data_file(moment["audio_clip_path"])
    if clip_path is None or not clip_path.exists():
        raise HTTPException(status_code=404, detail="录音文件不存在")
    return FileResponse(str(clip_path), media_type="audio/wav", filename=clip_path.name)


@router.post("/moments/record/start")
async def start_manual_recording(
    request: Request,
    body: StartRecordingRequest | None = None,
) -> dict[str, Any]:
    rt = request.app.state.runtime
    req = body or StartRecordingRequest()
    return await rt.state_machine.start_recording_mode(
        track_id=req.track_id,
        note=req.note,
        announce=req.announce,
    )


@router.post("/moments/record/stop")
async def stop_manual_recording(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    moment = await rt.state_machine.stop_recording_mode(announce=True)
    return {"stopped": True, "moment": moment}


@router.patch("/moments/{moment_id}")
async def update_moment(
    moment_id: int,
    body: UpdateMomentRequest,
    request: Request,
) -> dict[str, Any]:
    rt = request.app.state.runtime
    updated = await rt.repo.update_moment(
        moment_id,
        note=body.note,
        is_starred=body.is_starred,
        track_id=body.track_id,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="记录不存在")
    return {"moment": updated}


@router.delete("/moments/{moment_id}")
async def delete_moment(moment_id: int, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    deleted = await rt.repo.delete_moment(moment_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="记录不存在")
    if deleted.get("audio_clip_path"):
        p = rt.config.resolve_data_file(deleted["audio_clip_path"])
        try:
            if p is not None and p.exists() and rt.config.recordings_dir in p.resolve().parents:
                p.unlink()
        except Exception:
            pass
    return {"deleted": True, "id": moment_id}


@router.get("/stats/summary")
async def get_stats_summary(request: Request, days: int = 7) -> dict[str, Any]:
    rt = request.app.state.runtime
    return await rt.repo.get_stats_summary(days=max(1, min(365, days)))


@router.get("/dialogues")
async def list_recent_dialogues(
    request: Request,
    limit: int = 50,
    speaker: str | None = None,
    route: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    rt = request.app.state.runtime
    items = await rt.repo.list_dialogues(
        limit=limit,
        speaker_kind=(speaker or "").strip() or None,
        route=(route or "").strip() or None,
        search=(q or "").strip() or None,
    )
    return {"dialogues": items, "count": len(items)}
