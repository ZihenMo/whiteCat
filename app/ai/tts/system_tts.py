"""Zero-dependency OS TTS fallback (macOS say / Windows SAPI) for instant out-of-the-box bringup."""

from __future__ import annotations

import asyncio
import logging
import platform
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

from app.config import AppConfig

logger = logging.getLogger(__name__)


class SystemTTSEngine:
    name = "system_tts"

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.system = platform.system()
        self.is_ready = True
        self.detail = f"OS fallback ({self.system})"

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]:
        clean = text.strip()
        if not clean:
            return np.zeros(0, dtype=np.float32), 22050
        effective_speed = speed if speed is not None else (0.76 if poetic else 0.95)
        return await asyncio.to_thread(self._synthesize_sync, clean, effective_speed)

    def _synthesize_sync(self, text: str, speed: float | None) -> tuple[np.ndarray, int]:
        with tempfile.TemporaryDirectory(prefix="baimao_tts_") as td:
            out_wav = Path(td) / "out.wav"
            try:
                if self.system == "Darwin" and shutil.which("say"):
                    rate = int(170 * (speed or 0.9))
                    cmd = [
                        "say",
                        "-v",
                        "Tingting",
                        "-r",
                        str(rate),
                        "--data-format=LEI16@22050",
                        "-o",
                        str(out_wav),
                        text,
                    ]
                    proc = subprocess.run(cmd, capture_output=True, timeout=15, check=False)
                    if proc.returncode != 0:
                        # Retry without explicit voice name
                        subprocess.run(
                            ["say", "--data-format=LEI16@22050", "-o", str(out_wav), text],
                            capture_output=True,
                            timeout=15,
                            check=False,
                        )
                elif self.system == "Windows":
                    # Built-in Windows SAPI System.Speech requires zero pip packages or GPU VRAM
                    sapi_rate = max(-4, min(4, int(((speed or 0.9) - 1.0) * 6)))
                    escaped_text = text.replace("'", "''")
                    escaped_path = str(out_wav).replace("'", "''")
                    ps_script = (
                        "Add-Type -AssemblyName System.Speech; "
                        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                        f"$s.Rate = {sapi_rate}; "
                        "$zh = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1; "
                        "if ($zh) { $s.SelectVoice($zh.VoiceInfo.Name) }; "
                        f"$s.SetOutputToWaveFile('{escaped_path}'); "
                        f"$s.Speak('{escaped_text}'); "
                        "$s.Dispose();"
                    )
                    subprocess.run(
                        ["powershell", "-NoProfile", "-Command", ps_script],
                        capture_output=True,
                        timeout=15,
                        check=False,
                    )

                if out_wav.exists() and out_wav.stat().st_size > 44:
                    with wave.open(str(out_wav), "rb") as wf:
                        sr = wf.getframerate()
                        ch = wf.getnchannels()
                        raw = wf.readframes(wf.getnframes())
                        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                        if ch > 1:
                            pcm = pcm.reshape(-1, ch).mean(axis=1)
                        return pcm, sr
            except Exception as exc:
                logger.warning("System TTS synthesis failed: %s", exc)

        # Gentle fallback silence buffer proportional to text length if OS voice unavailable
        sr = 22050
        dur = min(3.0, max(0.3, len(text) * 0.08))
        return np.zeros(int(sr * dur), dtype=np.float32), sr
