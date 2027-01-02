"""Health check, runtime settings, LM Studio connectivity test, and voice reference upload."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import __version__
from app.ai.speaker_age import SPEAKER_ROLES, normalize_role_name
from app.ai.voiceprint import (
    decode_pcm16_base64,
    decode_pcm16_bytes,
    decode_wav_bytes,
)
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
    output_status = rt.player.get_output_status()
    return {
        "status": "ok",
        "version": __version__,
        "lan_ip": lan_ip,
        "interaction_state": rt.state_machine.state,
        "output_device": rt.player.snapshot.output_device,
        "output_status": output_status["status"],
        "output_available": output_status["available"],
        "output_error": output_status["error"],
        "output_device_listed": output_status["listed"],
        "output_probed": output_status["probed"],
        "audio_output": output_status,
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
            "voiceprint": {
                "ready": bool(getattr(getattr(rt.state_machine, "voiceprint", None), "is_ready", False)),
                "detail": str(getattr(getattr(rt.state_machine, "voiceprint", None), "detail", "")),
                "threshold": float(
                    getattr(getattr(rt.state_machine, "voiceprint", None), "threshold", 0.6)
                ),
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


class SpeakerCreatePayload(BaseModel):
    name: str
    role: str = "adult"


_MAX_AUDIO_BYTES = 8 * 1024 * 1024


def _voiceprint_engine(rt: Any) -> Any:
    return getattr(rt.state_machine, "voiceprint", None)


def _public_speaker(speaker: dict[str, Any]) -> dict[str, Any]:
    embedding = speaker.get("embedding")
    return {
        "id": int(speaker.get("id") or 0),
        "name": str(speaker.get("name") or ""),
        "role": str(speaker.get("role") or ""),
        "sample_count": int(speaker.get("sample_count") or 0),
        "created_at": str(speaker.get("created_at") or ""),
        "updated_at": str(speaker.get("updated_at") or ""),
        "has_embedding": bool(embedding),
        "embedding_dim": len(embedding) if embedding else 0,
    }


def _validate_audio_range(pcm: Any, sample_rate: int) -> tuple[Any, int]:
    if sample_rate < 8000 or sample_rate > 48000:
        raise HTTPException(status_code=400, detail="采样率需在 8000–48000 Hz 之间")
    if pcm is None or len(pcm) == 0:
        raise HTTPException(status_code=400, detail="音频为空")
    return pcm, int(sample_rate)


async def _extract_audio(request: Request) -> tuple[Any, int]:
    """Parse uploaded WAV/PCM16 audio from JSON base64 or multipart form data."""
    content_type = (request.headers.get("content-type") or "").lower()
    if content_type.startswith("multipart/form-data") or content_type.startswith(
        "application/x-www-form-urlencoded"
    ):
        try:
            form = await request.form()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="无法解析表单音频数据") from exc
        sample_rate = 16000
        raw_sr = form.get("sample_rate")
        if raw_sr is not None and str(raw_sr).strip() != "":
            try:
                sample_rate = int(str(raw_sr))
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="sample_rate 无效") from exc
        upload = form.get("file") or form.get("audio") or form.get("sample")
        if upload is None:
            for _key, value in form.multi_items():
                if hasattr(value, "read"):
                    upload = value
                    break
        if upload is None:
            raise HTTPException(status_code=400, detail="缺少音频文件（file 字段）")
        if hasattr(upload, "read"):
            raw = await upload.read()
        elif isinstance(upload, (bytes, bytearray)):
            raw = bytes(upload)
        else:
            try:
                pcm, sr = decode_pcm16_base64(str(upload), sample_rate)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return _validate_audio_range(pcm, sr)
        if not raw:
            raise HTTPException(status_code=400, detail="缺少音频文件")
        if len(raw) > _MAX_AUDIO_BYTES:
            raise HTTPException(status_code=400, detail="音频文件过大（最多 8MB）")
        try:
            if raw[:4] == b"RIFF":
                pcm, sr = decode_wav_bytes(raw)
            else:
                pcm, sr = decode_pcm16_bytes(raw, sample_rate)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _validate_audio_range(pcm, sr)

    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail="请求体必须是 JSON 或 multipart/form-data"
        ) from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="JSON 请求体格式错误")
    audio_text = (
        body.get("audio_base64")
        or body.get("pcm_base64")
        or body.get("audio")
        or body.get("pcm")
    )
    if not isinstance(audio_text, str) or not audio_text.strip():
        raise HTTPException(status_code=400, detail="缺少音频数据（audio_base64 / pcm_base64）")
    try:
        sample_rate = int(body.get("sample_rate") or 16000)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="sample_rate 无效") from exc
    try:
        pcm, sr = decode_pcm16_base64(audio_text, sample_rate)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _validate_audio_range(pcm, sr)


@router.get("/speakers")
async def list_speakers(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    speakers = await rt.repo.list_speakers()
    engine = _voiceprint_engine(rt)
    return {
        "count": len(speakers),
        "speakers": [_public_speaker(s) for s in speakers],
        "engine": {
            "ready": bool(getattr(engine, "is_ready", False)),
            "detail": str(getattr(engine, "detail", "")),
            "threshold": float(getattr(engine, "threshold", 0.6)),
        },
    }


@router.post("/speakers")
async def create_speaker(payload: SpeakerCreatePayload, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    cleaned_name = (payload.name or "").strip()
    if not cleaned_name:
        raise HTTPException(status_code=400, detail="成员名称不能为空")
    if len(cleaned_name) > 40:
        raise HTTPException(status_code=400, detail="成员名称过长（最多 40 字）")
    cleaned_role = normalize_role_name(payload.role)
    if cleaned_role not in SPEAKER_ROLES:
        raise HTTPException(
            status_code=400,
            detail=f"角色无效，可选值：{'/'.join(SPEAKER_ROLES)}",
        )
    try:
        created = await rt.repo.create_speaker(name=cleaned_name, role=cleaned_role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "speaker": _public_speaker(created)}


@router.get("/speakers/current")
async def current_speaker(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    info = getattr(rt.state_machine, "last_speaker_info", None) or {}
    return {"speaker": info if info else None}


@router.post("/speakers/identify")
async def identify_speaker_endpoint(request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    engine = _voiceprint_engine(rt)
    threshold = float(getattr(engine, "threshold", 0.6))
    pcm, sample_rate = await _extract_audio(request)
    if engine is None or not getattr(engine, "is_ready", False):
        return {
            "matched": False,
            "speaker": None,
            "confidence": 0.0,
            "threshold": threshold,
            "reason": "engine_not_ready",
            "detail": str(getattr(engine, "detail", "") if engine is not None else ""),
        }
    profiles = await rt.repo.list_speakers()
    result = engine.match(pcm, profiles, threshold=threshold, sample_rate=sample_rate)
    matched_speaker = None
    if result.matched:
        found = next(
            (p for p in profiles if int(p.get("id") or 0) == int(result.speaker_id or 0)),
            None,
        )
        matched_speaker = (
            _public_speaker(found)
            if found is not None
            else {
                "id": result.speaker_id,
                "name": result.name,
                "role": result.role,
            }
        )
    return {
        "matched": bool(result.matched),
        "speaker": matched_speaker,
        "confidence": round(float(result.confidence), 4),
        "threshold": threshold,
        "reason": result.reason,
    }


@router.post("/speakers/{speaker_id}/samples")
async def add_speaker_sample(speaker_id: int, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    existing = await rt.repo.get_speaker(speaker_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="家庭成员不存在")
    engine = _voiceprint_engine(rt)
    if engine is None or not getattr(engine, "is_ready", False):
        detail = str(getattr(engine, "detail", "") if engine is not None else "") or "声纹模型未就绪"
        raise HTTPException(
            status_code=503,
            detail=(
                f"声纹引擎未就绪：{detail}；请将声纹模型放到 config.yaml 的 "
                "voiceprint.model_path 后重启"
            ),
        )
    pcm, sample_rate = await _extract_audio(request)
    duration_sec = len(pcm) / float(sample_rate)
    min_sec = float(getattr(engine, "min_audio_sec", 0.6))
    if duration_sec < min_sec:
        raise HTTPException(
            status_code=400,
            detail=f"音频过短（{duration_sec:.2f}s），至少需要 {min_sec:.1f}s 才能稳定提取声纹",
        )
    embedding = engine.embed(pcm, sample_rate)
    if embedding is None:
        raise HTTPException(status_code=400, detail="无法提取声纹（模型推理失败或音频无效）")
    try:
        updated = await rt.repo.add_speaker_sample(speaker_id, embedding.tolist())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="家庭成员不存在")
    return {
        "ok": True,
        "speaker": _public_speaker(updated),
        "sample_count": updated["sample_count"],
    }


@router.delete("/speakers/{speaker_id}")
async def delete_speaker(speaker_id: int, request: Request) -> dict[str, Any]:
    rt = request.app.state.runtime
    deleted = await rt.repo.delete_speaker(speaker_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="家庭成员不存在")
    return {"ok": True, "deleted": int(speaker_id)}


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
