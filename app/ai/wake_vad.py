"""Zero-VRAM CPU wake-word (sherpa-onnx KWS) and voice activity detection (Silero VAD)."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import numpy as np
from pypinyin import Style, lazy_pinyin

from app.config import AppConfig

logger = logging.getLogger(__name__)


def build_kws_keywords_line(wake_word: str, valid_tokens: set[str] | None = None) -> str:
    """Convert a Chinese wake word (e.g. '白猫白猫') to sherpa-onnx wenetspeech KWS token format."""
    cleaned = "".join(ch for ch in wake_word.strip() if "\u4e00" <= ch <= "\u9fff")
    if not cleaned:
        cleaned = "白猫白猫"

    initials = lazy_pinyin(cleaned, style=Style.INITIALS, strict=False)
    finals = lazy_pinyin(cleaned, style=Style.FINALS_TONE, strict=False)
    tokens: list[str] = []
    for ini, fin in zip(initials, finals):
        if ini:
            if valid_tokens is None or ini in valid_tokens:
                tokens.append(ini)
        if fin:
            if valid_tokens is None or fin in valid_tokens:
                tokens.append(fin)
            else:
                # Try matching normalized final (e.g. u -> ü edge cases)
                alt = fin.replace("v", "ü")
                if alt in valid_tokens:
                    tokens.append(alt)

    token_str = " ".join(tokens)
    return f"{token_str} @{cleaned}"


def build_kws_keywords_lines(wake_word: str, valid_tokens: set[str] | None = None) -> list[str]:
    """Build primary + lenient keyword lines for better far-field phone mic wake reliability."""
    primary = build_kws_keywords_line(wake_word, valid_tokens)
    lines = [primary]
    cleaned = "".join(ch for ch in wake_word.strip() if "\u4e00" <= ch <= "\u9fff")
    # For a doubled 2-char wake word like '白猫白猫', also accept single '白猫' and '小白猫'.
    if len(cleaned) == 4 and cleaned[:2] == cleaned[2:]:
        base = cleaned[:2]
        for variant in (base, f"小{base}"):
            line = build_kws_keywords_line(variant, valid_tokens)
            if line not in lines:
                lines.append(line)
    return lines


def transcript_matches_wake_word(transcript: str, wake_word: str) -> bool:
    """True when an ASR transcript contains the wake word or its doubled-phrase shorthand."""
    import re

    def _norm(value: str) -> str:
        return re.sub(r"[\s，。！？、,.!?~～·]", "", value or "")

    spoken = _norm(transcript)
    target = _norm(wake_word)
    if not spoken or not target:
        return False
    if target in spoken:
        return True
    if len(target) == 4 and target[:2] == target[2:]:
        base = target[:2]
        return base in spoken or f"小{base}" in spoken
    return False


def pcm_has_speech_energy(pcm_float32: np.ndarray, sample_rate: int = 16000) -> bool:
    """Energy-based fallback speech gate for PTT clips when Silero VAD is unavailable."""
    if pcm_float32 is None or pcm_float32.size < int(sample_rate * 0.15):
        return False
    arr = np.asarray(pcm_float32, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    overall_rms = float(np.sqrt(np.mean(np.square(arr))))
    if overall_rms < 0.004:
        return False
    frame_len = max(1, int(sample_rate * 0.032))
    hop = max(1, int(sample_rate * 0.016))
    active_frames = 0
    for start in range(0, arr.size - frame_len + 1, hop):
        frame = arr[start : start + frame_len]
        frame_rms = float(np.sqrt(np.mean(np.square(frame))))
        if frame_rms >= 0.012:
            active_frames += 1
            if active_frames >= 3:
                return True
    return False


def _load_valid_tokens(tokens_path: Path) -> set[str]:
    valid: set[str] = set()
    if not tokens_path.exists():
        return valid
    for line in tokens_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.strip().split()
        if parts:
            valid.add(parts[0])
    return valid


class WakeWordEngine:
    """Custom Chinese wake-word detector using sherpa-onnx KWS on CPU (0 VRAM)."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.wake_word = config.companion.wake_word
        self._spotter = None
        self._stream = None
        self._kw_temp_file: Path | None = None
        self.is_ready = False
        self.detail = "uninitialized"
        self.reload(self.wake_word)

    def reload(self, wake_word: str) -> None:
        self.wake_word = wake_word.strip() or "白猫白猫"
        self.is_ready = False
        self._spotter = None
        self._stream = None

        try:
            import sherpa_onnx
        except ImportError:
            self.detail = "sherpa-onnx not installed"
            return

        model_dir = self.config.resolve_path(self.config.voice_models.kws_model_dir)
        if not model_dir.exists():
            self.detail = f"KWS model dir missing: {model_dir}"
            return

        encoder = next(model_dir.glob("encoder*.onnx"), None)
        decoder = next(model_dir.glob("decoder*.onnx"), None)
        joiner = next(model_dir.glob("joiner*.onnx"), None)
        tokens_file = model_dir / "tokens.txt"
        if not (encoder and decoder and joiner and tokens_file.exists()):
            self.detail = f"incomplete KWS files in {model_dir}"
            return

        valid_tokens = _load_valid_tokens(tokens_file)
        kw_lines = build_kws_keywords_lines(self.wake_word, valid_tokens or None)
        kw_path = Path(tempfile.gettempdir()) / "baimao_keywords.txt"
        kw_path.write_text("\n".join(kw_lines) + "\n", encoding="utf-8")
        self._kw_temp_file = kw_path

        try:
            self._spotter = sherpa_onnx.KeywordSpotter(
                tokens=str(tokens_file),
                encoder=str(encoder),
                decoder=str(decoder),
                joiner=str(joiner),
                num_threads=min(2, self.config.voice_models.num_threads),
                keywords_file=str(kw_path),
                keywords_score=2.4,
                keywords_threshold=0.12,
                provider="cpu",
            )
            self._stream = self._spotter.create_stream()
            self.is_ready = True
            self.detail = f"CPU KWS ready ({self.wake_word})"
            logger.info("KWS initialized with lines=%s (score=2.4, threshold=0.12)", kw_lines)
        except Exception as exc:
            self.detail = f"KWS init failed: {exc}"
            logger.warning("Failed to init sherpa-onnx KWS: %s", exc)

    def reset(self) -> None:
        if self._spotter is not None and self._stream is not None:
            if hasattr(self._spotter, "reset_stream"):
                self._spotter.reset_stream(self._stream)
            elif hasattr(self._spotter, "reset"):
                self._spotter.reset(self._stream)

    def accept_waveform(self, pcm_float32: np.ndarray, sample_rate: int = 16000) -> str | None:
        """Feed 16kHz float32 audio samples; returns detected keyword string if woken."""
        if not self.is_ready or self._spotter is None or self._stream is None:
            return None
        self._stream.accept_waveform(sample_rate, pcm_float32.tolist())
        while self._spotter.is_ready(self._stream):
            self._spotter.decode_stream(self._stream)
            result = self._spotter.get_result(self._stream)
            if result:
                self._spotter.reset_stream(self._stream)
                return str(result).strip()
        return None


class VadEngine:
    """Silero VAD via sherpa-onnx on CPU, with lightweight RMS energy fallback if model missing."""

    def __init__(self, config: AppConfig, *, min_silence_sec: float | None = None) -> None:
        self.config = config
        self.sample_rate = config.audio.sample_rate
        if min_silence_sec is None:
            min_silence_sec = (
                float(getattr(config.companion, "utterance_min_silence_ms", 350)) / 1000.0
            )
        self.min_silence_sec = max(0.0, float(min_silence_sec))
        self._vad = None
        self.is_ready = False
        self.detail = "energy fallback"
        self._energy_speech_buf: list[np.ndarray] = []
        self._energy_silence_samples = 0
        self._energy_in_speech = False
        self._try_load()

    def _try_load(self) -> None:
        try:
            import sherpa_onnx
        except ImportError:
            self.detail = "energy fallback (sherpa-onnx not installed)"
            return

        vad_path = self.config.resolve_path(self.config.voice_models.vad_model_path)
        if not vad_path.exists():
            self.detail = f"energy fallback (missing {vad_path.name})"
            return

        try:
            vad_cfg = sherpa_onnx.VadModelConfig()
            vad_cfg.silero_vad.model = str(vad_path)
            vad_cfg.silero_vad.threshold = 0.45
            vad_cfg.silero_vad.min_silence_duration = self.min_silence_sec
            vad_cfg.silero_vad.min_speech_duration = 0.25
            vad_cfg.silero_vad.window_size = 512
            vad_cfg.sample_rate = self.sample_rate
            vad_cfg.num_threads = 1
            vad_cfg.provider = "cpu"
            self._vad = sherpa_onnx.VoiceActivityDetector(vad_cfg, buffer_size_in_seconds=30)
            self.is_ready = True
            self.detail = "Silero VAD (CPU)"
        except Exception as exc:
            self.detail = f"energy fallback ({exc})"
            logger.warning("Failed to init Silero VAD: %s", exc)

    def reset(self) -> None:
        if self._vad is not None:
            # sherpa-onnx >= 2.0 renamed VoiceActivityDetector.clear() -> reset()
            if hasattr(self._vad, "reset"):
                self._vad.reset()
            elif hasattr(self._vad, "clear"):
                self._vad.clear()
        self._energy_speech_buf.clear()
        self._energy_silence_samples = 0
        self._energy_in_speech = False

    def feed(self, pcm_float32: np.ndarray) -> list[np.ndarray]:
        """Feed 16kHz float32 samples; yields complete speech segments once silence closes them."""
        if pcm_float32.size == 0:
            return []

        if self._vad is not None:
            self._vad.accept_waveform(pcm_float32.tolist())
            segments: list[np.ndarray] = []
            while not self._vad.empty():
                seg = np.asarray(self._vad.front.samples, dtype=np.float32)
                self._vad.pop()
                if seg.size > 0:
                    segments.append(seg)
            return segments

        # Lightweight RMS energy VAD fallback
        rms = float(np.sqrt(np.mean(np.square(pcm_float32))))
        is_voice = rms >= 0.015
        segments = []
        if is_voice:
            self._energy_in_speech = True
            self._energy_silence_samples = 0
            self._energy_speech_buf.append(pcm_float32.copy())
        elif self._energy_in_speech:
            self._energy_speech_buf.append(pcm_float32.copy())
            self._energy_silence_samples += pcm_float32.size
            if self._energy_silence_samples >= int(self.min_silence_sec * self.sample_rate):
                full = np.concatenate(self._energy_speech_buf)
                self._energy_speech_buf.clear()
                self._energy_silence_samples = 0
                self._energy_in_speech = False
                if full.size >= int(0.25 * self.sample_rate):
                    segments.append(full)
        return segments

    def has_speech(self, pcm_float32: np.ndarray) -> bool:
        """Return True when a recorded clip contains actual speech rather than silence/noise."""
        if pcm_float32 is None or pcm_float32.size < int(self.sample_rate * 0.15):
            return False
        arr = np.asarray(pcm_float32, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        if self._vad is None:
            return pcm_has_speech_energy(arr, self.sample_rate)
        self.reset()
        try:
            segments: list[np.ndarray] = []
            chunk_size = max(1, self.sample_rate)
            for start in range(0, arr.size, chunk_size):
                segments.extend(self.feed(arr[start : start + chunk_size]))
            segments.extend(self.flush())
        finally:
            self.reset()
        speech_samples = sum(int(seg.size) for seg in segments)
        return speech_samples >= int(self.sample_rate * 0.10)

    def flush(self) -> list[np.ndarray]:
        if self._vad is not None:
            self._vad.flush()
            segments: list[np.ndarray] = []
            while not self._vad.empty():
                seg = np.asarray(self._vad.front.samples, dtype=np.float32)
                self._vad.pop()
                if seg.size > 0:
                    segments.append(seg)
            return segments
        if self._energy_speech_buf:
            full = np.concatenate(self._energy_speech_buf)
            self._energy_speech_buf.clear()
            self._energy_silence_samples = 0
            self._energy_in_speech = False
            return [full]
        return []
