"""Audio-native semantic end-of-turn detector backed by Smart Turn v3.2 (ONNX, CPU)."""

from __future__ import annotations

import logging
import threading
from typing import Any

import numpy as np

from app.config import AppConfig

logger = logging.getLogger(__name__)

_MAX_AUDIO_SEC = 8.0


class SemanticTurnDetector:
    """Predicts whether a buffered utterance is a complete conversational turn.

    Wraps the Smart Turn v3.2 CPU ONNX model (Whisper Tiny encoder + linear head).
    Audio is 16kHz mono float32 PCM; shorter clips are zero-padded at the beginning
    and longer clips keep only the last 8 seconds. Missing model or runtime
    dependencies leave ``is_ready`` false so callers can fall back to a fixed gap.
    """

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.sample_rate = int(config.audio.sample_rate)
        self.is_ready = False
        self.detail = "disabled"
        self._session: Any = None
        self._feature_extractor: Any = None
        self._lock = threading.Lock()
        if not bool(getattr(config.companion, "utterance_semantic_endpoint_enabled", True)):
            return
        self._load()

    def _load(self) -> None:
        model_path = self.config.resolve_path(
            getattr(self.config.voice_models, "turn_model_path", "models/smart-turn-v3.2-cpu.onnx")
        )
        if not model_path.exists():
            self.detail = f"disabled (missing {model_path.name})"
            logger.info("Semantic turn detector model missing: %s", model_path)
            return
        try:
            import onnxruntime as ort
            from transformers import WhisperFeatureExtractor
        except Exception as exc:
            self.detail = f"disabled ({exc})"
            logger.info("Semantic turn detector unavailable: %s", exc)
            return
        try:
            options = ort.SessionOptions()
            options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            options.inter_op_num_threads = 1
            options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            session = ort.InferenceSession(
                str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
            )
            extractor = WhisperFeatureExtractor(chunk_length=int(_MAX_AUDIO_SEC))
            self._session = session
            self._feature_extractor = extractor
            self._run(np.zeros(int(self.sample_rate * 0.5), dtype=np.float32))
            self.is_ready = True
            self.detail = f"Smart Turn v3.2 ONNX (CPU) · {model_path.name}"
            logger.info("Semantic turn detector ready: %s", model_path)
        except Exception as exc:
            self._session = None
            self._feature_extractor = None
            self.detail = f"disabled ({exc})"
            logger.warning("Semantic turn detector init failed: %s", exc)

    def predict_complete(self, pcm: np.ndarray) -> float | None:
        """Return completion probability in [0, 1], or None when unavailable."""
        if not self.is_ready or self._session is None or self._feature_extractor is None:
            return None
        if pcm is None or pcm.size == 0:
            return None
        try:
            with self._lock:
                return self._run(np.asarray(pcm, dtype=np.float32))
        except Exception:
            logger.exception("Semantic turn detector inference failed")
            return None

    def _run(self, pcm: np.ndarray) -> float:
        max_samples = int(self.sample_rate * _MAX_AUDIO_SEC)
        audio = pcm
        if audio.size > max_samples:
            audio = audio[-max_samples:]
        elif audio.size < max_samples:
            audio = np.pad(audio, (max_samples - audio.size, 0), mode="constant")
        inputs = self._feature_extractor(
            audio,
            sampling_rate=self.sample_rate,
            return_tensors="np",
            padding="max_length",
            max_length=max_samples,
            truncation=True,
            do_normalize=True,
        )
        features = np.asarray(inputs.input_features, dtype=np.float32)[0]
        features = np.expand_dims(features, axis=0)
        outputs = self._session.run(None, {"input_features": features})
        return float(np.asarray(outputs[0]).reshape(-1)[0])
