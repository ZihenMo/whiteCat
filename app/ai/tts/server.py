"""Standalone local/LAN HTTP API server wrapping Qwen3TTSEngine (for Scheme B cross-machine deployment).

Run on the GPU host (e.g. Windows PC with RTX 4080 Super):
    python -m app.ai.tts.server --host 0.0.0.0 --port 50080
"""

from __future__ import annotations

import argparse
import inspect
import io
import logging
import wave
from collections.abc import Iterator
from typing import Any

import numpy as np
import uvicorn
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from app.ai.tts.qwen3_tts import Qwen3TTSEngine
from app.config import AppConfig, load_config

logger = logging.getLogger(__name__)


class TTSRequest(BaseModel):
    text: str
    voice: str | None = None
    speed: float | None = None
    poetic: bool = False


def _accepts_speaker(fn: Any) -> bool:
    """True when the engine method can receive a per-request speaker without mutating global state."""
    if not callable(fn):
        return False
    try:
        sig = inspect.signature(fn)
    except Exception:
        return False
    if "speaker" in sig.parameters:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def _pcm_to_wav_bytes(pcm: np.ndarray, sample_rate: int) -> bytes:
    arr = np.asarray(pcm, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    pcm_i16 = (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_i16.tobytes())
    return buf.getvalue()


def create_tts_api_app(
    config: AppConfig | None = None,
    *,
    engine: Any | None = None,
) -> FastAPI:
    cfg = config or load_config()
    tts_engine = engine if engine is not None else Qwen3TTSEngine(cfg)
    expected_key = (cfg.voice_models.qwen3_tts_api_key or "").strip()

    app = FastAPI(title="BaiMao Qwen3-TTS API", version="1.0.0")
    app.state.engine = tts_engine

    def _check_auth(authorization: str | None) -> None:
        if not expected_key:
            return
        token = ""
        if authorization and authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
        if token != expected_key:
            raise HTTPException(status_code=401, detail="Invalid TTS API key")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        can_stream_fn = getattr(tts_engine, "can_stream", None)
        supports_stream = bool(can_stream_fn()) if callable(can_stream_fn) else False
        return {
            "status": "ok" if getattr(tts_engine, "is_ready", False) else "degraded",
            "engine": getattr(tts_engine, "name", "qwen3_tts"),
            "ready": bool(getattr(tts_engine, "is_ready", False)),
            "detail": str(getattr(tts_engine, "detail", "")),
            "speaker": str(getattr(tts_engine, "speaker", "")),
            "supports_stream": supports_stream,
        }

    @app.post("/v1/tts/cancel")
    async def cancel(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _check_auth(authorization)
        cancel_fn = getattr(tts_engine, "cancel_pending", None)
        if callable(cancel_fn):
            cancel_fn()
        return {"ok": True}

    @app.post("/v1/tts/synthesize")
    async def synthesize(
        req: TTSRequest,
        authorization: str | None = Header(default=None),
    ) -> Response:
        _check_auth(authorization)
        if not getattr(tts_engine, "is_ready", False):
            raise HTTPException(status_code=503, detail=f"TTS engine not ready: {tts_engine.detail}")
        voice = (req.voice or "").strip() or None
        if voice and hasattr(tts_engine, "set_speaker") and not _accepts_speaker(tts_engine.synthesize):
            # Legacy engines only expose a global speaker; per-request engines receive speaker directly.
            tts_engine.set_speaker(voice)
            voice = None
        kwargs: dict[str, Any] = {"speed": req.speed, "poetic": req.poetic}
        if voice and _accepts_speaker(tts_engine.synthesize):
            kwargs["speaker"] = voice
        pcm, sr = await tts_engine.synthesize(req.text, **kwargs)
        wav_bytes = _pcm_to_wav_bytes(pcm, sr)
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={"X-Sample-Rate": str(sr)},
        )

    @app.post("/v1/tts/stream")
    async def stream(
        req: TTSRequest,
        authorization: str | None = Header(default=None),
    ) -> StreamingResponse:
        _check_auth(authorization)
        if not getattr(tts_engine, "is_ready", False):
            raise HTTPException(status_code=503, detail=f"TTS engine not ready: {tts_engine.detail}")

        can_stream_fn = getattr(tts_engine, "can_stream", None)
        stream_fn = getattr(tts_engine, "stream_synthesize", None)
        if callable(stream_fn) and (not callable(can_stream_fn) or can_stream_fn(poetic=req.poetic, speed=req.speed)):
            voice = (req.voice or "").strip() or None
            if voice and hasattr(tts_engine, "set_speaker") and not _accepts_speaker(stream_fn):
                # Legacy engines only expose a global speaker; per-request engines receive speaker directly.
                tts_engine.set_speaker(voice)
                voice = None
            stream_kwargs: dict[str, Any] = {"speed": req.speed, "poetic": req.poetic}
            if voice and _accepts_speaker(stream_fn):
                stream_kwargs["speaker"] = voice

            def _iter_pcm16() -> Iterator[bytes]:
                for chunk_pcm, _chunk_sr in stream_fn(req.text, **stream_kwargs):
                    arr = np.asarray(chunk_pcm, dtype=np.float32)
                    if arr.ndim > 1:
                        arr = arr.mean(axis=1)
                    if arr.size == 0:
                        continue
                    yield (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()

            return StreamingResponse(
                _iter_pcm16(),
                media_type="application/octet-stream",
                headers={
                    "X-Sample-Rate": "24000",
                    "X-Channels": "1",
                    "X-Sample-Format": "s16le",
                },
            )

        voice = (req.voice or "").strip() or None
        if voice and hasattr(tts_engine, "set_speaker") and not _accepts_speaker(tts_engine.synthesize):
            tts_engine.set_speaker(voice)
            voice = None
        kwargs: dict[str, Any] = {"speed": req.speed, "poetic": req.poetic}
        if voice and _accepts_speaker(tts_engine.synthesize):
            kwargs["speaker"] = voice
        pcm, sr = await tts_engine.synthesize(req.text, **kwargs)
        arr = np.asarray(pcm, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        raw = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        return StreamingResponse(
            iter([raw]),
            media_type="application/octet-stream",
            headers={
                "X-Sample-Rate": str(sr),
                "X-Channels": "1",
                "X-Sample-Format": "s16le",
            },
        )

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Standalone BaiMao Qwen3-TTS HTTP API Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default 0.0.0.0 for LAN)")
    parser.add_argument("--port", type=int, default=50080, help="Bind port (default 50080)")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    app = create_tts_api_app()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
