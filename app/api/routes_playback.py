"""Playback control, quick text command, and audio device listing routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.audio.player import list_audio_devices

router = APIRouter(prefix="/api", tags=["playback"])


class PlaybackControlRequest(BaseModel):
    action: str
    value: float | str | None = None


class TextCommandRequest(BaseModel):
    text: str


class TestOutputRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    device_name: str | None = Field(
        default=None,
        validation_alias=AliasChoices("device_name", "device", "name", "output_device"),
    )
    duration_ms: int = Field(
        default=400,
        validation_alias=AliasChoices("duration_ms", "duration", "ms"),
    )


@router.get("/playback/state")
async def get_playback_state(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    return {
        "interaction_state": rt.state_machine.state,
        "playback": rt.player.snapshot.to_dict(),
        "working_memory": rt.state_machine.get_working_memory_state(),
    }


@router.post("/playback/control")
async def control_playback(body: PlaybackControlRequest, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    act = body.action.strip().lower()

    if act == "play_weekly":
        weekly = await rt.repo.get_weekly_playlist()
        if not weekly:
            raise HTTPException(status_code=400, detail="本周主听清单为空，请先添加曲目")
        await rt.player.play_queue(weekly, start_index=0)
    elif act == "pause":
        await rt.player.pause()
    elif act == "resume":
        if rt.player.snapshot.status == "suspended" or (
            rt.state_machine.memory.get_suspended_media()
            and rt.player.snapshot.status != "paused"
        ):
            await rt.state_machine._resume_suspended_media_action()
        else:
            await rt.player.resume()
    elif act == "resume_suspended":
        await rt.state_machine._resume_suspended_media_action()
    elif act in ("stop", "interrupt"):
        rt.state_machine.memory.clear_suspended_media()
        await rt.state_machine.interrupt_all()
        input_manager = getattr(rt, "input_manager", None)
        if input_manager is not None:
            await input_manager._end_conversation(reason="interrupted", set_idle=False, force_emit=True)
        if rt.state_machine.state != "RECORDING_CLIP":
            await rt.state_machine._set_state("IDLE")
    elif act == "next":
        rt.state_machine.memory.clear_suspended_media()
        res = await rt.state_machine._smart_next_track()
        if isinstance(res, dict) and res.get("switched"):
            await rt.state_machine._set_state("PLAYING_MEDIA")
        elif rt.player.snapshot.queue:
            await rt.player.next_track()
    elif act == "prev":
        rt.state_machine.memory.clear_suspended_media()
        await rt.player.prev_track()
    elif act == "replay":
        rt.state_machine.memory.clear_suspended_media()
        await rt.player.replay_current()
    elif act == "repeat_one":
        rt.player.set_repeat_mode("repeat_one")
        await rt.player._emit_state()
    elif act == "list_loop":
        rt.player.set_repeat_mode("list_loop")
        await rt.player._emit_state()
    elif act == "repeat_off":
        rt.player.set_repeat_mode("off")
        await rt.player._emit_state()
    elif act == "volume":
        if body.value is None:
            raise HTTPException(status_code=400, detail="volume action requires numeric value")
        rt.player.set_volume(float(body.value))
        await rt.player._emit_state()
    elif act == "volume_up":
        rt.player.adjust_volume(+0.08)
        await rt.player._emit_state()
    elif act == "volume_down":
        rt.player.adjust_volume(-0.08)
        await rt.player._emit_state()
    else:
        raise HTTPException(status_code=400, detail=f"Unknown playback action: {act}")

    return {
        "ok": True,
        "interaction_state": rt.state_machine.state,
        "playback": rt.player.snapshot.to_dict(),
    }


@router.post("/command")
async def run_text_command(body: TextCommandRequest, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    return await rt.state_machine.handle_text_command(body.text)


def _resolve_current_index(
    outputs: list[dict[str, Any]], output_status: dict[str, Any]
) -> int | None:
    """Match the current endpoint by name so a stale cached index cannot mark a wrong device."""
    current_name = str(output_status.get("device") or "").strip()
    if not current_name:
        device_index = output_status.get("device_index")
        return int(device_index) if device_index is not None else None
    name_indices = [
        int(item.get("index", -1))
        for item in outputs
        if str(item.get("name", "")) == current_name
    ]
    if not name_indices:
        return None
    device_index = output_status.get("device_index")
    if device_index is not None and int(device_index) in name_indices:
        return int(device_index)
    return name_indices[0]


@router.get("/audio/devices")
async def get_audio_devices(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    devices = list_audio_devices()
    output_status = rt.player.get_output_status()
    raw_outputs = list(devices.get("outputs", []))
    current_index = _resolve_current_index(raw_outputs, output_status)
    outputs: list[dict[str, Any]] = []
    for item in raw_outputs:
        entry = dict(item)
        is_current = (
            current_index is not None and int(item.get("index", -1)) == int(current_index)
        )
        entry["is_current"] = is_current
        if is_current:
            entry["reachable"] = bool(output_status["available"])
            entry["error"] = output_status["error"]
        outputs.append(entry)
    return {
        "current_output": rt.player.snapshot.output_device,
        "current_output_status": output_status["status"],
        "current_output_available": output_status["available"],
        "current_output_listed": output_status["listed"],
        "current_output_error": output_status["error"],
        "current_output_probed": output_status["probed"],
        "current_output_info": output_status,
        "current_local_mic": rt.input_manager.local_mic_name,
        "outputs": outputs,
        "inputs": devices.get("inputs", []),
    }


@router.post("/audio/test_output")
async def test_audio_output(
    request: Request,
    body: TestOutputRequest | None = None,
) -> dict[str, Any]:
    """Play a very short recognizable prompt on the current (or specified) output and report the truth."""
    rt = request.app.state.runtime
    device_name: str | None = None
    duration_ms = 400
    if body is not None:
        if body.device_name is not None:
            cleaned = body.device_name.strip()
            if not cleaned:
                raise HTTPException(status_code=400, detail="输出设备名称不能为空")
            if len(cleaned) > 120:
                raise HTTPException(status_code=400, detail="输出设备名称过长（最多 120 字）")
            device_name = cleaned
        try:
            duration_ms = int(body.duration_ms)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="duration_ms 必须是整数") from exc
        if duration_ms < 100 or duration_ms > 2000:
            raise HTTPException(status_code=400, detail="duration_ms 需在 100–2000 毫秒之间")
    result = await rt.player.play_output_test(device_name=device_name, duration_ms=duration_ms)
    if not result.get("ok") and not result.get("message"):
        result["message"] = str(result.get("reason") or "输出设备不可达")
    return result
