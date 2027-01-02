"""Speaker voiceprint (embedding) extraction, matching, and audio decoding helpers.

The engine is provider-pluggable: production uses an optionally configured local ONNX
speaker-verification model (CAM++/ECAPA style, 16k mono float32 waveform input); tests inject
deterministic fake providers. When the model file or onnxruntime is unavailable the engine stays
usable with is_ready=False and callers degrade to the legacy F0/text classifier in
app.ai.speaker_age.
"""

from __future__ import annotations

import base64
import io
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

TARGET_SAMPLE_RATE = 16000

SPEAKER_CHANGE_THRESHOLD_DEFAULT = 0.70
OVERLAP_LOW_SIMILARITY_THRESHOLD_DEFAULT = 0.25
OVERLAP_CLIP_LEVEL_DEFAULT = 0.98
OVERLAP_CLIP_RATIO_DEFAULT = 0.02
OVERLAP_RMS_THRESHOLD_DEFAULT = 0.45
OVERLAP_SPECTRAL_FLATNESS_DEFAULT = 0.55


@dataclass(slots=True)
class MatchResult:
    matched: bool
    speaker_id: int | None = None
    name: str = ""
    role: str = ""
    confidence: float = 0.0
    reason: str = ""


@dataclass(slots=True)
class SegmentSpeaker:
    """Per-segment speaker attribution used to keep different speakers out of one ASR turn."""

    speaker_key: str = ""
    speaker_id: int | None = None
    name: str = ""
    role: str = ""
    confidence: float = 0.0
    is_overlap: bool = False
    is_low_confidence: bool = False
    is_known: bool = False
    source: str = ""
    reason: str = ""


class VoiceprintProvider(Protocol):
    is_ready: bool
    detail: str

    def embed(self, pcm_float32: np.ndarray) -> np.ndarray | None: ...


def normalize_embedding(vec: Any) -> np.ndarray | None:
    """Return an L2-normalized float32 vector, or None when empty/zero/non-finite."""
    if vec is None:
        return None
    arr = np.asarray(vec, dtype=np.float32).ravel()
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        return None
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-8:
        return None
    return (arr / norm).astype(np.float32)


def cosine_similarity(a: Any, b: Any) -> float:
    """Cosine similarity in [-1, 1]; returns 0.0 for empty, zero, or mismatched vectors."""
    va = normalize_embedding(a)
    vb = normalize_embedding(b)
    if va is None or vb is None or va.size != vb.size:
        return 0.0
    return float(np.clip(np.dot(va, vb), -1.0, 1.0))


def is_above_threshold(score: float, threshold: float) -> bool:
    """Inclusive threshold decision (score >= threshold counts as a match)."""
    return float(score) >= float(threshold)


def average_embeddings(
    existing: Any,
    new: Any,
    existing_count: int = 1,
) -> np.ndarray | None:
    """Blend a new normalized embedding into the running average template of a speaker.

    `existing` is the stored normalized average for `existing_count` samples; result is
    re-normalized so cosine matching stays on the unit sphere.
    """
    new_vec = normalize_embedding(new)
    if new_vec is None:
        return normalize_embedding(existing)
    old_vec = normalize_embedding(existing)
    count = max(0, int(existing_count))
    if old_vec is None or count <= 0 or old_vec.size != new_vec.size:
        return new_vec
    blended = (old_vec * float(count) + new_vec) / float(count + 1)
    return normalize_embedding(blended)


def _as_embedding(value: Any) -> np.ndarray | None:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            return normalize_embedding(np.frombuffer(bytes(value), dtype=np.float32))
        except Exception:
            return None
    return normalize_embedding(value)


def match_embedding(
    embedding: Any,
    profiles: list[dict[str, Any]] | None,
    threshold: float = 0.60,
) -> MatchResult:
    """Match an embedding against enrolled speaker profiles using cosine similarity."""
    query = normalize_embedding(embedding)
    if query is None:
        return MatchResult(matched=False, reason="no_embedding")
    best: dict[str, Any] | None = None
    best_score = -2.0
    for profile in profiles or []:
        if not isinstance(profile, dict):
            continue
        candidate = _as_embedding(profile.get("embedding"))
        if candidate is None or candidate.size != query.size:
            continue
        score = float(np.clip(np.dot(query, candidate), -1.0, 1.0))
        if score > best_score:
            best_score = score
            best = profile
    if best is None:
        return MatchResult(matched=False, confidence=0.0, reason="no_profiles")
    confidence = round(float(best_score), 6)
    if is_above_threshold(best_score, threshold):
        raw_id = best.get("id")
        try:
            speaker_id = int(raw_id) if raw_id is not None else None
        except (TypeError, ValueError):
            speaker_id = None
        return MatchResult(
            matched=True,
            speaker_id=speaker_id,
            name=str(best.get("name") or ""),
            role=str(best.get("role") or ""),
            confidence=confidence,
            reason="voiceprint_match",
        )
    return MatchResult(
        matched=False,
        confidence=confidence,
        reason="below_threshold",
    )


def resample_pcm(pcm: Any, sample_rate: int, target_rate: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    """Linear-interpolation resample of mono float PCM to the target sample rate."""
    arr = np.asarray(pcm, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    if arr.size == 0 or sample_rate <= 0 or target_rate <= 0 or int(sample_rate) == int(target_rate):
        return arr.astype(np.float32)
    duration = arr.size / float(sample_rate)
    out_len = max(1, int(round(duration * target_rate)))
    if arr.size == 1:
        return np.full(out_len, float(arr[0]), dtype=np.float32)
    src_idx = np.linspace(0.0, arr.size - 1, out_len, dtype=np.float32)
    src_pos = np.arange(arr.size, dtype=np.float32)
    return np.interp(src_idx, src_pos, arr).astype(np.float32)


class OnnxVoiceprintProvider:
    """Local ONNX speaker-verification provider accepting 16k mono float32 waveforms."""

    def __init__(
        self,
        model_path: str | Path,
        *,
        input_name: str = "",
        output_name: str = "",
        providers: list[str] | None = None,
    ) -> None:
        self.model_path = Path(model_path)
        self.is_ready = False
        self.detail = ""
        self._session: Any = None
        self._input_name = input_name
        self._output_name = output_name
        if not self.model_path.exists():
            self.detail = f"声纹模型文件不存在：{self.model_path}"
            return
        try:
            import onnxruntime as ort

            session = ort.InferenceSession(
                str(self.model_path),
                providers=providers or ["CPUExecutionProvider"],
            )
            inputs = session.get_inputs()
            outputs = session.get_outputs()
            if not inputs or not outputs:
                self.detail = "声纹模型缺少输入或输出节点"
                return
            first_input = inputs[0]
            shape = list(getattr(first_input, "shape", []) or [])
            if len(shape) > 2:
                self.detail = (
                    f"声纹模型需要特征输入（rank={len(shape)}），当前仅支持 16k 原始波形输入"
                )
                return
            self._session = session
            self._input_name = input_name or str(getattr(first_input, "name", "") or "")
            self._output_name = output_name or str(getattr(outputs[0], "name", "") or "")
            self.is_ready = True
            self.detail = f"声纹模型已加载：{self.model_path.name}"
        except Exception as exc:
            self._session = None
            self.is_ready = False
            self.detail = f"声纹模型加载失败：{exc}"

    def embed(self, pcm_float32: np.ndarray) -> np.ndarray | None:
        if not self.is_ready or self._session is None:
            return None
        try:
            arr = np.asarray(pcm_float32, dtype=np.float32).ravel()
            if arr.size == 0:
                return None
            feeds = {self._input_name: arr.reshape(1, -1).astype(np.float32)}
            outputs = self._session.run([self._output_name], feeds)
            if not outputs:
                return None
            vec = np.asarray(outputs[0], dtype=np.float32).ravel()
            if vec.size == 0 or not np.all(np.isfinite(vec)):
                return None
            return vec
        except Exception:
            return None


class VoiceprintEngine:
    """High-level voiceprint engine: length gating, embedding normalization, and threshold matching."""

    def __init__(self, config: Any = None, *, provider: VoiceprintProvider | None = None) -> None:
        vp = getattr(config, "voiceprint", config) if config is not None else None
        self.enabled = bool(getattr(vp, "enabled", True))
        self.threshold = float(getattr(vp, "match_threshold", 0.60))
        self.min_audio_sec = float(getattr(vp, "min_audio_sec", 0.6))
        self.target_sample_rate = int(getattr(vp, "sample_rate", TARGET_SAMPLE_RATE) or TARGET_SAMPLE_RATE)
        if provider is None and self.enabled:
            provider = self._build_default_provider(config, vp)
        self.provider = provider
        self.is_ready = bool(provider is not None and getattr(provider, "is_ready", False))
        if provider is not None:
            self.detail = str(getattr(provider, "detail", "") or "")
        elif not self.enabled:
            self.detail = "声纹识别已在配置中关闭"
        else:
            self.detail = "声纹引擎未初始化"

    @staticmethod
    def _build_default_provider(config: Any, vp: Any) -> OnnxVoiceprintProvider:
        model_path = getattr(vp, "model_path", "models/voiceprint.onnx")
        try:
            if config is not None and hasattr(config, "resolve_path"):
                resolved = config.resolve_path(model_path)
            else:
                resolved = Path(str(model_path))
        except Exception:
            resolved = Path(str(model_path))
        return OnnxVoiceprintProvider(
            resolved,
            input_name=str(getattr(vp, "input_name", "") or ""),
            output_name=str(getattr(vp, "output_name", "") or ""),
        )

    def embed(self, pcm_float32: Any, sample_rate: int = TARGET_SAMPLE_RATE) -> np.ndarray | None:
        """Extract a normalized embedding, or None when not ready / too short / inference fails."""
        if not self.is_ready or self.provider is None or pcm_float32 is None:
            return None
        arr = np.asarray(pcm_float32, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        if arr.size == 0:
            return None
        rate = int(sample_rate or self.target_sample_rate)
        if rate != self.target_sample_rate:
            arr = resample_pcm(arr, rate, self.target_sample_rate)
        if arr.size < int(self.target_sample_rate * self.min_audio_sec):
            return None
        raw = self.provider.embed(arr.astype(np.float32))
        if raw is None:
            return None
        return normalize_embedding(raw)

    def match(
        self,
        pcm_float32: Any,
        profiles: list[dict[str, Any]] | None,
        threshold: float | None = None,
        *,
        sample_rate: int = TARGET_SAMPLE_RATE,
    ) -> MatchResult:
        """Embed the utterance and return the best enrolled speaker match above threshold."""
        thr = self.threshold if threshold is None else float(threshold)
        if not self.is_ready:
            return MatchResult(matched=False, reason="engine_not_ready")
        if not profiles:
            return MatchResult(matched=False, reason="no_profiles")
        if pcm_float32 is None:
            return MatchResult(matched=False, reason="no_audio")
        arr = np.asarray(pcm_float32, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        if arr.size == 0:
            return MatchResult(matched=False, reason="no_audio")
        rate = int(sample_rate or self.target_sample_rate)
        if arr.size / float(rate) < self.min_audio_sec:
            return MatchResult(matched=False, confidence=0.0, reason="too_short")
        embedding = self.embed(arr, rate)
        if embedding is None:
            return MatchResult(matched=False, confidence=0.0, reason="no_embedding")
        return match_embedding(embedding, profiles, thr)


def overlap_audio_anomaly(
    pcm_float32: Any,
    sample_rate: int = TARGET_SAMPLE_RATE,
    *,
    clip_level: float = OVERLAP_CLIP_LEVEL_DEFAULT,
    clip_ratio: float = OVERLAP_CLIP_RATIO_DEFAULT,
    rms_threshold: float = OVERLAP_RMS_THRESHOLD_DEFAULT,
    flatness_threshold: float = OVERLAP_SPECTRAL_FLATNESS_DEFAULT,
) -> bool:
    """Detect clipping, extreme energy, or broadband-noise spectral anomalies in a segment."""
    if pcm_float32 is None:
        return False
    arr = np.asarray(pcm_float32, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    if arr.size == 0:
        return False
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return False
    if float(np.mean(np.abs(arr) >= clip_level)) >= clip_ratio:
        return True
    if float(np.sqrt(np.mean(np.square(arr)))) >= rms_threshold:
        return True
    if arr.size >= 256:
        window = np.hanning(arr.size).astype(np.float32)
        power = np.abs(np.fft.rfft(arr * window)) ** 2
        power = power[1:]
        if power.size:
            arithmetic = float(np.mean(power))
            if arithmetic > 1e-12:
                floor = max(arithmetic * 1e-12, 1e-20)
                geometric = float(np.exp(np.mean(np.log(np.maximum(power, floor)))))
                if geometric / arithmetic >= flatness_threshold:
                    return True
    return False


def _safe_segment_embed(engine: Any, pcm: np.ndarray, sample_rate: int) -> np.ndarray | None:
    embed = getattr(engine, "embed", None)
    if not callable(embed):
        return None
    try:
        try:
            raw = embed(pcm, sample_rate)
        except TypeError:
            raw = embed(pcm)
    except Exception:
        return None
    return normalize_embedding(raw)


def _remember_reference(
    cache: dict[str, Any] | None, key: str, embedding: np.ndarray
) -> None:
    if cache is None or not key:
        return
    existing = _as_embedding(cache.get(key))
    if existing is None or existing.size != embedding.size:
        cache[key] = embedding.copy()
        return
    blended = average_embeddings(existing, embedding, existing_count=3)
    cache[key] = blended if blended is not None else embedding.copy()


def _next_cluster_key(cache: dict[str, Any]) -> str:
    highest = 0
    for key in cache:
        text = str(key)
        if text.startswith("cluster:"):
            try:
                highest = max(highest, int(text.split(":", 1)[1]))
            except ValueError:
                continue
    candidate = highest + 1
    key = f"cluster:{candidate}"
    while key in cache:
        candidate += 1
        key = f"cluster:{candidate}"
    return key


def identify_segment(
    pcm_float32: Any,
    sample_rate: int = TARGET_SAMPLE_RATE,
    *,
    engine: Any = None,
    profiles: list[dict[str, Any]] | None = None,
    cache: dict[str, Any] | None = None,
    threshold: float | None = None,
    change_threshold: float = SPEAKER_CHANGE_THRESHOLD_DEFAULT,
    overlap_threshold: float = OVERLAP_LOW_SIMILARITY_THRESHOLD_DEFAULT,
    previous_key: str | None = None,
    min_audio_sec: float | None = None,
) -> SegmentSpeaker:
    """Attribute one VAD segment to an enrolled speaker or an unknown speaker cluster.

    Enrolled voiceprint matches (cosine >= threshold) take priority. Without enrolled profiles
    the embedding is compared with `cache` entries (owner + recent unknown-speaker clusters) to
    detect speaker changes. Segments too short for a reliable embedding return an unknown,
    low-confidence result instead of forcing a split. A segment whose embedding is far from every
    reference while showing clipping/energy/spectral anomaly is flagged as overlap.
    """
    if pcm_float32 is None:
        return SegmentSpeaker(is_low_confidence=True, reason="no_audio")
    arr = np.asarray(pcm_float32, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    if arr.size == 0:
        return SegmentSpeaker(is_low_confidence=True, reason="no_audio")
    rate = int(sample_rate or TARGET_SAMPLE_RATE)
    if min_audio_sec is not None:
        min_sec = float(min_audio_sec)
    else:
        min_sec = float(getattr(engine, "min_audio_sec", 0.6) or 0.6)
    if min_sec > 0 and arr.size / float(rate) < min_sec:
        return SegmentSpeaker(is_low_confidence=True, source="none", reason="too_short")
    if engine is None or not bool(getattr(engine, "is_ready", False)):
        return SegmentSpeaker(is_low_confidence=True, source="none", reason="engine_not_ready")
    embedding = _safe_segment_embed(engine, arr, rate)
    if embedding is None:
        return SegmentSpeaker(is_low_confidence=True, source="none", reason="no_embedding")

    match_threshold = float(
        threshold if threshold is not None else getattr(engine, "threshold", 0.60)
    )
    profile_best = -1.0
    has_profile_refs = False
    if profiles:
        match = match_embedding(embedding, profiles, match_threshold)
        if match.matched:
            if match.speaker_id is not None:
                key = f"speaker:{match.speaker_id}"
            else:
                key = f"speaker:name:{match.name or 'unknown'}"
            _remember_reference(cache, key, embedding)
            return SegmentSpeaker(
                speaker_key=key,
                speaker_id=match.speaker_id,
                name=match.name,
                role=match.role,
                confidence=round(float(match.confidence), 4),
                is_known=True,
                source="voiceprint",
                reason="voiceprint_match",
            )
        if match.reason == "below_threshold":
            profile_best = float(match.confidence)
            has_profile_refs = True

    best_key = ""
    best_score = -2.0
    for key, raw_ref in (cache or {}).items():
        reference = _as_embedding(raw_ref)
        if reference is None or reference.size != embedding.size:
            continue
        score = float(np.clip(np.dot(embedding, reference), -1.0, 1.0))
        if score > best_score:
            best_score = score
            best_key = str(key)
    has_cache_refs = bool(best_key)
    has_refs = has_profile_refs or has_cache_refs
    best_ref = max(profile_best, best_score if has_cache_refs else -1.0)
    if (
        has_refs
        and best_ref < float(overlap_threshold)
        and overlap_audio_anomaly(arr, rate)
    ):
        return SegmentSpeaker(
            confidence=round(max(0.0, best_ref), 4),
            is_overlap=True,
            is_low_confidence=True,
            source="overlap",
            reason="overlap_low_similarity",
        )

    same_threshold = float(change_threshold)
    if best_key.startswith("speaker:"):
        same_threshold = min(same_threshold, match_threshold)
    if has_cache_refs and best_score >= same_threshold:
        _remember_reference(cache, best_key, embedding)
        is_profile_key = best_key.startswith("speaker:")
        return SegmentSpeaker(
            speaker_key=best_key,
            confidence=round(best_score, 4),
            is_low_confidence=best_score < match_threshold,
            is_known=is_profile_key,
            source="voiceprint" if is_profile_key else "cluster",
            reason="same_speaker",
        )

    if cache is None:
        new_key = "cluster:1"
    else:
        new_key = _next_cluster_key(cache)
        cache[new_key] = embedding.copy()
    confidence = round(max(0.0, best_ref), 4) if has_refs else 0.0
    return SegmentSpeaker(
        speaker_key=new_key,
        confidence=confidence,
        is_low_confidence=True,
        source="cluster",
        reason="speaker_change" if (previous_key or has_refs) else "new_speaker",
    )


def decode_base64_payload(text: str) -> bytes:
    """Decode plain or data-URL base64 text into raw bytes."""
    raw_text = (text or "").strip()
    if not raw_text:
        raise ValueError("缺少音频数据")
    if raw_text.startswith("data:"):
        comma = raw_text.find(",")
        if comma == -1:
            raise ValueError("无效的 base64 data URL")
        raw_text = raw_text[comma + 1 :]
    compact = "".join(raw_text.split())
    try:
        return base64.b64decode(compact, validate=True)
    except Exception as exc:
        raise ValueError("无效的 base64 音频数据") from exc


def decode_pcm16_bytes(data: bytes, sample_rate: int = 16000) -> tuple[np.ndarray, int]:
    """Decode raw little-endian PCM16 bytes into mono float32 [-1, 1] samples."""
    if not data:
        raise ValueError("音频数据为空")
    if len(data) % 2 != 0:
        raise ValueError("PCM16 数据长度必须为偶数")
    pcm = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
    return pcm, int(sample_rate)


def decode_wav_bytes(data: bytes) -> tuple[np.ndarray, int]:
    """Decode a 16-bit PCM WAV payload (mono or multi-channel) into mono float32 samples."""
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            frame_count = wf.getnframes()
            frames = wf.readframes(frame_count)
    except Exception as exc:
        raise ValueError("无效的 WAV 音频文件") from exc
    if width != 2:
        raise ValueError("仅支持 16-bit PCM WAV 音频")
    if channels <= 0 or sample_rate <= 0:
        raise ValueError("WAV 采样参数无效")
    pcm = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        usable = (pcm.size // channels) * channels
        pcm = pcm[:usable].reshape(-1, channels).mean(axis=1)
    return pcm.astype(np.float32), int(sample_rate)


def decode_pcm16_base64(text: str, sample_rate: int = 16000) -> tuple[np.ndarray, int]:
    """Decode base64 payload that may contain either a WAV file or raw PCM16 bytes."""
    raw = decode_base64_payload(text)
    if raw[:4] == b"RIFF":
        return decode_wav_bytes(raw)
    return decode_pcm16_bytes(raw, sample_rate)
