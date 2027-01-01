"""HTTP client TTS engine for remote or local standalone Qwen3-TTS API (Scheme B)."""

from __future__ import annotations

import io
import logging
import wave
from collections.abc import Iterator
from typing import Any

import httpx
import numpy as np

from app.config import AppConfig

logger = logging.getLogger(__name__)


def _decode_wav_bytes(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw == 2:
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        pcm = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        pcm = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(axis=1)
    return pcm, sr


class Qwen3APITTSEngine:
    """Streams or synthesizes speech via a local/LAN Qwen3-TTS HTTP server."""

    name = "qwen3_api"

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.base_url = (config.voice_models.qwen3_tts_api_url or "http://127.0.0.1:50080").rstrip("/")
        self.api_key = (config.voice_models.qwen3_tts_api_key or "").strip()
        self.speaker = (config.voice_models.qwen3_tts_voice or "serena").strip()
        self._cancel_seq: int = 0
        self._in_flight: int = 0
        self._remote_supports_stream: bool = True
        self.last_stream_error: str = ""
        self.is_ready: bool = False
        self.detail: str = f"Qwen3-TTS API ({self.speaker} @ {self.base_url})"
        self._probe_sync()

    def _headers(self) -> dict[str, str]:
        if self.api_key:
            return {"Authorization": f"Bearer {self.api_key}"}
        return {}

    def _probe_sync(self) -> None:
        try:
            with httpx.Client(trust_env=False, timeout=2.5) as client:
                resp = client.get(f"{self.base_url}/health", headers=self._headers())
                if resp.status_code == 200:
                    data = resp.json()
                    self.is_ready = bool(data.get("ready", True))
                    self._remote_supports_stream = bool(data.get("supports_stream", True))
                    remote_detail = str(data.get("detail") or "").strip()
                    suffix = f" · {remote_detail}" if remote_detail else ""
                    self.detail = f"Qwen3-TTS API ({self.speaker} @ {self.base_url}{suffix})"
                    return
                self.is_ready = False
                self.detail = f"Qwen3-TTS API HTTP {resp.status_code} ({self.base_url})"
        except Exception as exc:
            self.is_ready = False
            self.detail = f"Qwen3-TTS API unreachable ({self.base_url}: {exc})"

    def refresh_config(self) -> None:
        self.base_url = (self.config.voice_models.qwen3_tts_api_url or "http://127.0.0.1:50080").rstrip("/")
        self.api_key = (self.config.voice_models.qwen3_tts_api_key or "").strip()
        self.speaker = (self.config.voice_models.qwen3_tts_voice or "serena").strip()
        self._probe_sync()

    def set_speaker(self, voice: str) -> None:
        self.cancel_pending()
        self.speaker = (voice or "serena").strip()
        self.detail = f"Qwen3-TTS API ({self.speaker} @ {self.base_url})"

    def cancel_pending(self) -> None:
        self._cancel_seq += 1
        # Only notify remote GPU when a synthesis/stream is actually in flight, and wait briefly (LAN ~2ms)
        # so /v1/tts/cancel can NEVER race with and accidentally abort the next /v1/tts/synthesize call!
        if self._in_flight <= 0:
            return
        url = f"{self.base_url}/v1/tts/cancel"
        headers = self._headers()
        try:
            with httpx.Client(trust_env=False, timeout=0.5) as client:
                client.post(url, headers=headers)
        except Exception:
            pass

    def can_stream(self, *, poetic: bool = False, speed: float | None = None) -> bool:
        return self._remote_supports_stream and not poetic and speed is None

    def stream_synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> Iterator[tuple[np.ndarray, int]]:
        clean = (text or "").strip()
        if not clean:
            return
        my_seq = self._cancel_seq
        self.last_stream_error = ""
        payload: dict[str, Any] = {
            "text": clean,
            "voice": self.speaker,
            "speed": speed,
            "poetic": poetic,
        }
        timeout = httpx.Timeout(connect=3.0, read=20.0, write=10.0, pool=5.0)
        self._in_flight += 1
        try:
            with httpx.Client(trust_env=False, timeout=timeout) as client:
                with client.stream(
                    "POST",
                    f"{self.base_url}/v1/tts/stream",
                    json=payload,
                    headers=self._headers(),
                ) as resp:
                    resp.raise_for_status()
                    sr = int(resp.headers.get("X-Sample-Rate", "24000"))
                    self.is_ready = True
                    carry = b""
                    for raw_bytes in resp.iter_bytes(chunk_size=4096):
                        if self._cancel_seq != my_seq:
                            return
                        if not raw_bytes:
                            continue
                        buf = carry + raw_bytes
                        usable = len(buf) - (len(buf) % 2)
                        carry = buf[usable:]
                        if usable <= 0:
                            continue
                        pcm = np.frombuffer(buf[:usable], dtype="<i2").astype(np.float32) / 32768.0
                        if pcm.size > 0:
                            yield pcm, sr
        except Exception as exc:
            self.last_stream_error = f"{type(exc).__name__}: {exc}"
            logger.warning("Qwen3-TTS API stream failed (%s @ %s)", exc, self.base_url)
        finally:
            self._in_flight = max(0, self._in_flight - 1)

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]:
        clean = (text or "").strip()
        if not clean:
            return np.zeros(0, dtype=np.float32), 24000
        payload: dict[str, Any] = {
            "text": clean,
            "voice": self.speaker,
            "speed": speed,
            "poetic": poetic,
        }
        timeout = httpx.Timeout(connect=3.0, read=45.0, write=10.0, pool=5.0)
        self._in_flight += 1
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
                resp = await client.post(
                    f"{self.base_url}/v1/tts/synthesize",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                self.is_ready = True
                return _decode_wav_bytes(resp.content)
        finally:
            self._in_flight = max(0, self._in_flight - 1)
