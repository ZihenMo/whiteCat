"""Health check, runtime settings, LM Studio connectivity test, and voice reference upload."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from app import __version__
from app.runtime import detect_lan_ip

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    lan_ip = detect_lan_ip()
    models = await rt.llm.probe_models()
    configured_model = (rt.config.llm.model or "").strip()
    server_reachable = bool(getattr(rt.llm, "server_reachable", False))
    if configured_model and configured_model.lower() != "auto" and models:
        configured_loaded = any(m.lower() == configured_model.lower() for m in models)
    else:
        configured_loaded = bool(models)
    llm_online = bool(models) and configured_loaded
    if not server_reachable and not models:
        llm_detail = "LM Studio 服务未连接"
    elif not models:
        llm_detail = "服务已连接，但本地模型尚未加载"
    elif not configured_loaded:
        llm_detail = f"配置模型 {configured_model} 尚未加载"
    else:
        llm_detail = f"已加载 {len(models)} 个模型"
    return {
        "status": "ok",
        "version": __version__,
        "lan_ip": lan_ip,
        "interaction_state": rt.state_machine.state,
        "output_device": rt.player.snapshot.output_device,
        "volume": rt.player.volume,
        "max_volume_cap": rt.player.max_volume_cap,
        "working_memory": rt.state_machine.get_working_memory_state(),
        "engines": {
            "kws": {"ready": rt.kws.is_ready, "detail": rt.kws.detail},
            "vad": {"ready": rt.vad.is_ready, "detail": rt.vad.detail},
            "turn": {
                "ready": rt.input_manager.turn_detector.is_ready,
                "detail": rt.input_manager.turn_detector.detail,
            },
            "asr": {"ready": rt.asr.is_ready, "detail": rt.asr.detail},
            "tts": {"name": rt.tts.name, "ready": rt.tts.is_ready, "detail": rt.tts.detail},
            "llm": {
                "base_url": rt.config.llm.base_url,
                "configured_model": rt.config.llm.model,
                "available_models": models,
                "online": llm_online,
                "server_reachable": server_reachable,
                "detail": llm_detail,
                "disable_thinking": rt.config.llm.disable_thinking,
                "thinking_budget_tokens": rt.config.llm.thinking_budget_tokens,
            },
        },
        "local_mic": {
            "enabled": rt.config.audio.enable_local_mic,
            "active": rt.input_manager.local_mic_active,
            "name": rt.input_manager.local_mic_name,
        },
    }


@router.get("/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    return {"settings": rt.get_settings_dict()}


@router.patch("/settings")
async def patch_settings(patch: dict[str, Any], request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    updated = await rt.apply_settings_patch(patch, persist=True)
    return {"settings": updated}


@router.post("/settings/test-llm")
async def test_llm_connection(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    t0 = time.monotonic()
    models = await rt.llm.probe_models()
    if not models:
        err = (
            f"已连接 {rt.config.llm.base_url}，但本地模型尚未加载，请先在 LM Studio 中加载模型"
            if getattr(rt.llm, "server_reachable", False)
            else f"无法连接 {rt.config.llm.base_url}，请确认 LM Studio 本地服务已开启"
        )
        return {
            "online": False,
            "models": [],
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "error": err,
        }
    configured_model = (rt.config.llm.model or "").strip()
    if configured_model and configured_model.lower() != "auto" and not any(
        m.lower() == configured_model.lower() for m in models
    ):
        return {
            "online": False,
            "models": models,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "error": f"配置模型 {configured_model} 尚未加载，请先加载模型或把模型名改为 auto",
        }
    resp = await rt.llm.chat_with_tools("打个招呼吧")
    return {
        "online": not resp.used_fallback,
        "models": models,
        "resolved_model": resp.model_id,
        "sample_reply": resp.reply_text,
        "latency_ms": int((time.monotonic() - t0) * 1000),
        "error": resp.error,
    }


@router.post("/settings/test-tts")
async def test_tts_voice(request: Request) -> dict[str, Any]:
    """Audition the active Qwen3-TTS voice on the speaker immediately."""
    rt = request.app.state.runtime
    await rt.player.interrupt()
    role = rt.config.companion.role_name or "白猫"
    sample = f"你好呀，我是{role}，现在你听到的是当前选中的声音。"
    t0 = time.monotonic()
    dur = await rt.state_machine.speak(sample)
    return {
        "ok": dur > 0,
        "engine": rt.tts.name,
        "detail": rt.tts.detail,
        "actual_detail": rt.tts.detail,
        "duration_sec": round(dur, 2),
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
    }


@router.post("/settings/voice-ref")
async def upload_voice_ref(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
    rt = request.app.state.runtime
    rt.config.ensure_directories()
    data = await file.read()
    if len(data) < 1000:
        raise HTTPException(status_code=400, detail="参考音频文件过小")
    target = rt.config.voice_ref_dir / "parent_ref.wav"
    target.write_bytes(data)
    rt.config.voice_models.cosyvoice_ref_audio = str(target)
    return {"ok": True, "path": str(target), "bytes": len(data)}


@router.get("/certs/root-ca")
async def download_root_ca(request: Request) -> FileResponse:
    """Serve the local LAN Root CA cert so iPhone Safari can install & trust it in 1 tap."""
    rt = request.app.state.runtime
    ca_path = rt.config.resolve_path("certs/baimao_root_ca.crt")
    if not ca_path.exists():
        raise HTTPException(
            status_code=404,
            detail="尚未生成局域网根证书，请先在服务端运行 python scripts/setup_lan_https.py",
        )
    return FileResponse(
        str(ca_path),
        media_type="application/x-x509-ca-cert",
        filename="baimao_root_ca.crt",
    )
