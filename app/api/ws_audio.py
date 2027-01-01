"""Bidirectional WebSocket channel for real-time PCM16 audio input & live state updates."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.audio.input_manager import pcm16_bytes_to_float32

logger = logging.getLogger(__name__)

router = APIRouter()


async def _send_command_result(ws: WebSocket, result: dict[str, Any]) -> None:
    try:
        await ws.send_json({"event": "command_result", "data": result})
    except Exception:
        pass


@router.websocket("/ws/client")
async def websocket_client(ws: WebSocket) -> None:
    await ws.accept()
    rt = ws.app.state.runtime
    rt.ws_clients.add(ws)
    client_id = f"ws_{uuid.uuid4().hex[:8]}"
    mode = "idle"  # "idle" | "ptt" | "stream"
    bg_tasks: set[asyncio.Task[None]] = set()
    ptt_task: asyncio.Task[None] | None = None

    def _spawn(coro: Any) -> asyncio.Task[None]:
        task = asyncio.create_task(coro)
        bg_tasks.add(task)
        task.add_done_callback(bg_tasks.discard)
        return task

    try:
        await ws.send_json(
            {
                "event": "init",
                "data": {
                    "client_id": client_id,
                    "interaction_state": rt.state_machine.state,
                    "playback": rt.player.snapshot.to_dict(),
                    "settings": rt.get_settings_dict(),
                    "animal_game": rt.state_machine.get_animal_game_state(),
                    "conversation_active": rt.input_manager.conversation_active,
                    "working_memory": rt.state_machine.get_working_memory_state(),
                },
            }
        )

        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break

            if "bytes" in message and message["bytes"] is not None:
                raw: bytes = message["bytes"]
                if mode == "ptt":
                    rt.input_manager.feed_ptt_chunk(client_id, raw)
                elif mode == "stream":
                    # Never await ASR/LLM/TTS in the receive loop; drop audio while a turn is busy.
                    rt.input_manager.submit_stream_bytes(client_id, raw)
                elif rt.state_machine.state == "RECORDING_CLIP":
                    pcm = pcm16_bytes_to_float32(raw)
                    should_stop = rt.state_machine.append_recording_pcm(
                        pcm, rt.config.audio.sample_rate
                    )
                    if should_stop:
                        _spawn(rt.state_machine.stop_recording_mode(announce=True))
                continue

            if "text" in message and message["text"]:
                try:
                    payload = json.loads(message["text"])
                except json.JSONDecodeError:
                    continue
                msg_type = str(payload.get("type") or "")

                if msg_type == "ping":
                    await ws.send_json({"event": "pong", "data": {}})
                elif msg_type == "ptt_start":
                    if ptt_task is not None and not ptt_task.done():
                        ptt_task.cancel()
                    rt.input_manager.clear_ptt_processing(client_id)
                    mode = "ptt"
                    await rt.input_manager.start_ptt(client_id)
                elif msg_type == "ptt_stop":
                    mode = "idle"
                    rt.input_manager.mark_ptt_processing(client_id)

                    async def _finish_ptt() -> None:
                        try:
                            result = await rt.input_manager.stop_ptt(client_id)
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            logger.exception("[WS] PTT stop failed for %s", client_id)
                            result = {"status": "error"}
                        finally:
                            rt.input_manager.clear_ptt_processing(client_id)
                        await _send_command_result(ws, result)

                    ptt_task = _spawn(_finish_ptt())
                elif msg_type == "stream_mode_start":
                    mode = "stream"
                    logger.info("[WS] %s enabled hands-free/continuous stream", client_id)
                    rt.input_manager.start_continuous_client(client_id)
                    await ws.send_json({"event": "stream_mode", "data": {"active": True}})
                elif msg_type == "stream_mode_stop":
                    mode = "idle"
                    logger.info("[WS] %s stopped stream", client_id)
                    rt.input_manager.stop_continuous_client(client_id)
                    await ws.send_json({"event": "stream_mode", "data": {"active": False}})
                elif msg_type == "text_command":
                    text = str(payload.get("text") or "").strip()
                    if text:
                        rt.input_manager.mark_ptt_processing(client_id)

                        async def _run_text(text: str = text) -> None:
                            try:
                                result = await rt.state_machine.handle_text_command(text)
                            except asyncio.CancelledError:
                                raise
                            except Exception:
                                logger.exception("[WS] text command failed for %s", client_id)
                                result = {"status": "error"}
                            finally:
                                rt.input_manager.clear_ptt_processing(client_id)
                            await _send_command_result(ws, result)

                        _spawn(_run_text())
                elif msg_type == "interrupt":
                    rt.state_machine.memory.clear_suspended_media()
                    await rt.state_machine.interrupt_all()
                    input_manager = getattr(rt, "input_manager", None)
                    if input_manager is not None:
                        await input_manager._end_conversation(
                            reason="interrupted", set_idle=False, force_emit=True
                        )
                    await rt.state_machine._set_state("IDLE")
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("WebSocket client %s closed with error: %s", client_id, exc, exc_info=True)
    finally:
        if ptt_task is not None and not ptt_task.done():
            ptt_task.cancel()
        for task in list(bg_tasks):
            if not task.done():
                task.cancel()
        rt.input_manager.clear_ptt_processing(client_id)
        rt.input_manager.stop_continuous_client(client_id)
        rt.ws_clients.discard(ws)
