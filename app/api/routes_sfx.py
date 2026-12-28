"""REST endpoints for authentic animal SFX playback and the Guess-the-Animal interactive game."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

router = APIRouter(prefix="/api", tags=["sfx-game"])


class GuessAnimalRequest(BaseModel):
    animal_id: str | None = None
    text: str | None = None


class StartGameRequest(BaseModel):
    animal_id: str | None = None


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
async def play_animal_sfx(animal_id: str, request: Request, announce: bool = True) -> dict[str, Any]:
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
    aid = body.animal_id if body else None
    return await rt.state_machine.start_animal_game(animal_id=aid)


@router.post("/game/animals/replay")
async def replay_animal_game(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    return await rt.state_machine.replay_animal_game_sound()


@router.post("/game/animals/guess")
async def guess_animal_game(body: GuessAnimalRequest, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    return await rt.state_machine.answer_animal_game(
        animal_id=body.animal_id,
        guess_text=body.text or "",
    )


@router.post("/game/animals/reveal")
async def reveal_animal_game(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    return await rt.state_machine.reveal_animal_game_answer()


@router.post("/game/animals/stop")
async def stop_animal_game(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    return await rt.state_machine.stop_animal_game()
