"""REST endpoints for authentic 6-8s animal SFX playback and the simple random 2-3 animal sequence."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

router = APIRouter(prefix="/api", tags=["sfx-game"])


class StartGameRequest(BaseModel):
    count: int | None = None  # None -> random 2 or 3
    gap_sec: float = 5.0


@router.get("/sfx/animals")
async def list_animal_sfx(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    animals = rt.sfx.list_animals()
    return {
        "animals": animals,
        "available_count": sum(1 for a in animals if a["available"]),
        "game": rt.state_machine.get_animal_game_state(),
    }


@router.post("/sfx/animals/{animal_id}/play")
async def play_animal_sfx(animal_id: str, request: Request, announce: bool = False) -> dict[str, Any]:
    rt = request.app.state.runtime
    animal = rt.sfx.get_animal(animal_id)
    if not animal:
        raise HTTPException(status_code=404, detail="未找到该动物")
    if not animal["available"]:
        raise HTTPException(status_code=404, detail=f"本地尚未下载{animal['name']}原声文件")
    return await rt.state_machine.play_animal_sfx(animal, announce=announce)


@router.get("/sfx/animals/{animal_id}/audio")
async def stream_animal_audio(animal_id: str, request: Request) -> FileResponse:
    rt = request.app.state.runtime
    animal = rt.sfx.get_animal(animal_id)
    if not animal or not animal.get("audio_path"):
        raise HTTPException(status_code=404, detail="未找到动物原声")
    p = Path(animal["audio_path"])
    if not p.exists():
        raise HTTPException(status_code=404, detail="音频文件不存在")
    return FileResponse(str(p), media_type="audio/mpeg", filename=p.name)


@router.get("/game/animals/state")
async def get_animal_game_state(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    return {"game": rt.state_machine.get_animal_game_state()}


@router.post("/game/animals/start")
async def start_animal_game(
    request: Request,
    body: StartGameRequest | None = None,
) -> dict[str, Any]:
    rt = request.app.state.runtime
    count = body.count if body else None
    gap = body.gap_sec if body else 5.0
    return await rt.state_machine.start_animal_game(count=count, gap_sec=max(0.05, min(15.0, gap)))


@router.post("/game/animals/stop")
async def stop_animal_game(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    return await rt.state_machine.stop_animal_game()
