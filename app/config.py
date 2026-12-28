"""Application configuration loading with YAML + environment overrides."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8686
    https_port: int = 8443
    ssl_certfile: str = ""
    ssl_keyfile: str = ""


class CompanionConfig(BaseModel):
    role_name: str = "白猫"
    wake_word: str = "白猫白猫"
    child_name: str = "宝宝"
    child_age_months: int = 24
    auto_save_utterance_clips: bool = True
    max_reply_sentences: int = 2


class AudioConfig(BaseModel):
    output_device_name: str = "JBL Pulse 3"
    input_device_name: str = ""
    enable_local_mic: bool = False
    max_volume_cap: float = Field(default=0.70, ge=0.10, le=1.0)
    default_volume: float = Field(default=0.50, ge=0.05, le=1.0)
    echo_cooldown_ms: int = Field(default=300, ge=50, le=2000)
    sample_rate: int = 16000


class LLMConfig(BaseModel):
    base_url: str = "http://127.0.0.1:47832/v1"
    api_key: str = "lm-studio"
    model: str = "auto"
    disable_thinking: bool = True
    timeout_sec: float = Field(default=15.0, ge=1.0, le=60.0)
    max_tokens: int = Field(default=320, ge=64, le=1024)
    temperature: float = Field(default=0.6, ge=0.0, le=1.5)


class VoiceModelsConfig(BaseModel):
    models_dir: str = "models"
    num_threads: int = 4
    kws_model_dir: str = "models/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
    vad_model_path: str = "models/silero_vad.onnx"
    asr_model_dir: str = "models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
    tts_engine: str = "edge"  # "edge" (natural neural + local failover) | "sherpa" (kokoro/matcha offline) | "cosyvoice" | "system"
    edge_tts_voice: str = "zh-CN-XiaoxiaoNeural"
    edge_tts_proxy: str = ""
    sherpa_tts_model_dir: str = "models/kokoro-multi-lang-v1_1"
    sherpa_tts_fallback_dir: str = "models/matcha-icefall-zh-baker"
    sherpa_tts_vocoder: str = "models/vocos-22khz-univ.onnx"
    sherpa_tts_sid: int = 48
    sherpa_tts_speed: float = 0.95
    poem_speed_ratio: float = Field(default=0.72, ge=0.50, le=1.0)
    cosyvoice_base_url: str = "http://127.0.0.1:50000"
    cosyvoice_ref_audio: str = "data/assets/voice_ref/parent_ref.wav"
    cosyvoice_ref_text: str = ""


class MediaConfig(BaseModel):
    data_dir: str = "data"
    enable_bilibili_search: bool = True
    target_lufs: float = -16.0
    min_duration_sec: int = 15
    max_duration_sec: int = 900
    effective_listen_ratio: float = 0.50
    effective_listen_min_sec: float = 15.0


class AppConfig(BaseModel):
    project_root: Path = Field(default_factory=lambda: Path(__file__).resolve().parent.parent)
    server: ServerConfig = Field(default_factory=ServerConfig)
    companion: CompanionConfig = Field(default_factory=CompanionConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    voice_models: VoiceModelsConfig = Field(default_factory=VoiceModelsConfig)
    media: MediaConfig = Field(default_factory=MediaConfig)

    def resolve_path(self, raw_path: str | Path) -> Path:
        p = Path(raw_path)
        if p.is_absolute():
            return p
        return (self.project_root / p).resolve()

    @property
    def data_path(self) -> Path:
        return self.resolve_path(self.media.data_dir)

    @property
    def db_path(self) -> Path:
        return self.data_path / "baimao.db"

    @property
    def assets_dir(self) -> Path:
        return self.data_path / "assets"

    @property
    def poems_dir(self) -> Path:
        return self.assets_dir / "poems"

    @property
    def music_dir(self) -> Path:
        return self.assets_dir / "music"

    @property
    def cache_dir(self) -> Path:
        return self.assets_dir / "cache"

    @property
    def voice_ref_dir(self) -> Path:
        return self.assets_dir / "voice_ref"

    @property
    def sfx_animals_dir(self) -> Path:
        return self.assets_dir / "sfx" / "animals"

    @property
    def recordings_dir(self) -> Path:
        return self.data_path / "recordings"

    def ensure_directories(self) -> None:
        for d in (
            self.data_path,
            self.assets_dir,
            self.poems_dir,
            self.music_dir,
            self.cache_dir,
            self.voice_ref_dir,
            self.sfx_animals_dir,
            self.recordings_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """Load config from config.yaml (or config.example.yaml fallback) + env vars."""
    project_root = Path(__file__).resolve().parent.parent
    raw: dict[str, Any] = {}

    example_file = project_root / "config.example.yaml"
    if example_file.exists():
        raw = yaml.safe_load(example_file.read_text(encoding="utf-8")) or {}

    candidate = Path(config_path) if config_path else Path(
        os.environ.get("BAIMAO_CONFIG", project_root / "config.yaml")
    )
    if candidate.exists():
        user_raw = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
        raw = _deep_merge(raw, user_raw)

    # Lightweight env overrides for CI / remote launch
    if env_data := os.environ.get("BAIMAO_DATA_DIR"):
        raw.setdefault("media", {})["data_dir"] = env_data
    if env_port := os.environ.get("BAIMAO_PORT"):
        raw.setdefault("server", {})["port"] = int(env_port)
    if env_llm := os.environ.get("BAIMAO_LLM_BASE_URL"):
        raw.setdefault("llm", {})["base_url"] = env_llm
    if env_tts := os.environ.get("BAIMAO_TTS_ENGINE"):
        raw.setdefault("voice_models", {})["tts_engine"] = env_tts

    cfg = AppConfig(project_root=project_root, **raw)
    # Clamp default volume to never exceed max_volume_cap
    if cfg.audio.default_volume > cfg.audio.max_volume_cap:
        cfg.audio.default_volume = cfg.audio.max_volume_cap
    return cfg
