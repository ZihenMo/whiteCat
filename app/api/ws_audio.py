"""Bidirectional WebSocket channel for real-time PCM16 audio input & live state updates."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.audio.input_manager import pcm16_bytes_to_float32

logger = logging.getLogger(__name__)

router = APIRouter()


@router.websocket("/ws/client")
async def websocket_client(ws: WebSocket) -> None:
    await ws.accept()
    rt = ws.app.state.runtime
    rt.ws_clients.add(ws)
    client_id = f"ws_{uuid.uuid4().hex[:8]}"
    mode = "idle"  # "idle" | "ptt" | "stream"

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
                    pcm = pcm16_bytes_to_float32(raw)
                    await rt.input_manager.feed_continuous_chunk(client_id, pcm)
                elif rt.state_machine.state == "RECORDING_CLIP":
                    pcm = pcm16_bytes_to_float32(raw)
                    should_stop = rt.state_machine.append_recording_pcm(pcm, rt.config.audio.sample_rate)
                    if should_stop:
                        await rt.state_machine.stop_recording_mode(announce=True)
                continue

            if "text" in message and message["text"]:
                import json

                try:
                    payload = json.loads(message["text"])
                except json.JSONDecodeError:
                    continue
                msg_type = str(payload.get("type") or "")

                if msg_type == "ping":
                    await ws.send_json({"event": "pong", "data": {}})
                elif msg_type == "ptt_start":
                    mode = "ptt"
                    await rt.input_manager.start_ptt(client_id)
                elif msg_type == "ptt_stop":
                    mode = "idle"
                    result = await rt.input_manager.stop_ptt(client_id)
                    await ws.send_json({"event": "command_result", "data": result})
                elif msg_type == "stream_mode_start":
                    mode = "stream"
                    logger.info("[WS] %s enabled hands-free wake stream", client_id)
                    rt.input_manager.start_continuous_client(client_id)
                    await ws.send_json({"event": "stream_mode", "data": {"active": True}})
                elif msg_type == "stream_mode_stop":
                    mode = "idle"
                    logger.info("[WS] %s stopped hands-free wake stream", client_id)
                    rt.input_manager.stop_continuous_client(client_id)
                    await ws.send_json({"event": "stream_mode", "data": {"active": False}})
                elif msg_type == "text_command":
                    text = str(payload.get("text") or "").strip()
                    if text:
                        result = await rt.state_machine.handle_text_command(text)
                        await ws.send_json({"event": "command_result", "data": result})
                elif msg_type == "interrupt":
                    await rt.player.interrupt()
                    await rt.state_machine._set_state("IDLE")
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("WebSocket client %s closed with error: %s", client_id, exc, exc_info=True)
    finally:
        rt.input_manager.stop_continuous_client(client_id)
        rt.ws_clients.discard(ws)
