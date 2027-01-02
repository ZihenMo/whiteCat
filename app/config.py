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


class OpenCodeBridgeConfig(BaseModel):
    """Guarded voice -> local opencode CLI delegation settings (disabled by default)."""

    enabled: bool = False
    # Repository whitelist: key used by the voice tool -> local repository path.
    repos: dict[str, str] = Field(default_factory=dict)
    command: str = "opencode"
    admin_speaker_ids: list[int] = Field(default_factory=list)
    admin_roles: list[str] = Field(
        default_factory=lambda: ["adult", "adult_male", "adult_female", "elderly"]
    )
    passphrase: str = ""
    timeout_sec: float = Field(default=300.0, ge=5.0, le=3600.0)
    confirm_timeout_sec: float = Field(default=60.0, ge=5.0, le=600.0)
    max_concurrent: int = Field(default=1, ge=1, le=1)
    branch_prefix: str = "baimao/opencode"


class CompanionConfig(BaseModel):
    role_name: str = "白猫"
    wake_word: str = "白猫白猫"
    child_name: str = "宝宝"
    child_age_months: int = 24
    auto_save_utterance_clips: bool = True
    max_reply_sentences: int = 2
    continuous_conversation_enabled: bool = True
    # Short follow-up window after a reply during which no wake word is required.
    follow_up_window_sec: int = Field(default=8, ge=3, le=15)
    # Explicit companion chat mode idle timeout (wake word not required while active).
    chat_mode_timeout_sec: int = Field(default=90, ge=30, le=300)
    # Legacy long-session timeout kept for settings/config compatibility; the follow-up window no longer uses it.
    continuous_conversation_timeout_sec: int = Field(default=60, ge=0, le=3600)
    utterance_min_silence_ms: int = Field(default=350, ge=50, le=3000)
    utterance_merge_gap_ms: int = Field(default=400, ge=0, le=3000)
    utterance_semantic_endpoint_enabled: bool = True
    utterance_semantic_threshold: float = Field(default=0.50, ge=0.05, le=0.95)
    utterance_semantic_incomplete_wait_ms: int = Field(default=600, ge=100, le=5000)
    utterance_late_merge_sec: float = Field(default=4.0, ge=0.0, le=10.0)
    opencode_bridge: OpenCodeBridgeConfig = Field(default_factory=OpenCodeBridgeConfig)


class AudioConfig(BaseModel):
    output_device_name: str = "JBL Pulse 3"
    input_device_name: str = ""
    enable_local_mic: bool = False
    max_volume_cap: float = Field(default=0.70, ge=0.10, le=1.0)
    default_volume: float = Field(default=0.50, ge=0.05, le=1.0)
    echo_cooldown_ms: int = Field(default=300, ge=50, le=2000)
    echo_cancellation_enabled: bool = True
    aec_filter_taps: int = Field(default=512, ge=64, le=2048)
    aec_step_size: float = Field(default=0.35, ge=0.01, le=1.0)
    aec_max_delay_ms: int = Field(default=450, ge=80, le=1000)
    aec_erle_db: float = Field(default=10.0, ge=0.0, le=40.0)
    sample_rate: int = 16000
    activation_duck_ratio: float = Field(default=0.28, ge=0.05, le=0.70)
    barge_in_duck_ratio: float = Field(default=0.35, ge=0.05, le=0.80)
    working_memory_ttl_sec: int = Field(default=900, ge=60, le=3600)
    output_watchdog_enabled: bool = True
    output_watchdog_write_error_threshold: int = Field(default=3, ge=1, le=20)
    output_watchdog_stall_timeout_sec: float = Field(default=4.0, ge=0.2, le=30.0)


class LLMConfig(BaseModel):
    base_url: str = "http://127.0.0.1:47832/v1"
    api_key: str = "lm-studio"
    model: str = "auto"
    disable_thinking: bool = True
    thinking_budget_tokens: int = Field(default=128, ge=32, le=256)
    timeout_sec: float = Field(default=28.0, ge=1.0, le=60.0)
    max_tokens: int = Field(default=320, ge=64, le=1024)
    temperature: float = Field(default=0.6, ge=0.0, le=1.5)
    history_turns: int = Field(default=3, ge=0, le=10)
    history_max_age_hours: int = Field(default=24, ge=1, le=168)
    tool_max_rounds: int = Field(default=3, ge=0, le=6)
    agent_timeout_sec: float = Field(default=45.0, ge=5.0, le=120.0)
    search_timeout_sec: float = Field(default=8.0, ge=2.0, le=20.0)
    default_city: str = "上海"
    web_search_enabled: bool = True
    search_provider: str = "auto"
    tavily_api_key: str = ""


class VoiceModelsConfig(BaseModel):
    models_dir: str = "models"
    num_threads: int = 8
    kws_model_dir: str = "models/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
    vad_model_path: str = "models/silero_vad.onnx"
    turn_model_path: str = "models/smart-turn-v3.2-cpu.onnx"
    asr_model_dir: str = "models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
    tts_engine: str = "qwen3"  # "qwen3" (local in-process) | "qwen3_api" (local/LAN HTTP API) | "cosyvoice" | "system"
    qwen3_tts_api_url: str = "http://127.0.0.1:50080"
    qwen3_tts_api_key: str = ""
    qwen3_tts_repo_id: str = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
    qwen3_tts_model_dir: str = "models/Qwen3-TTS-12Hz-0.6B-CustomVoice"
    qwen3_tts_voice: str = "serena"  # serena (温柔舒缓女声) | vivian | sohee | uncle_fu | dylan | eric
    qwen3_tts_device: str = "auto"  # "auto" (cuda:0 bfloat16 sdpa -> cpu) | "cuda:0" | "cpu"
    qwen3_poem_instruct: str = "用温柔舒缓、语速较慢、富有诗意韵律的语气朗诵古诗，咬字清晰，停顿自然"
    qwen3_chat_instruct: str = ""
    poem_speed_ratio: float = Field(default=0.92, ge=0.50, le=1.0)
    poem_target_chars_per_sec: float = Field(default=1.85, ge=1.40, le=2.50)
    cosyvoice_base_url: str = "http://127.0.0.1:50000"
    cosyvoice_ref_audio: str = "data/assets/voice_ref/parent_ref.wav"
    cosyvoice_ref_text: str = ""


class ReminderConfig(BaseModel):
    enabled: bool = True
    rare_active_days_7d: int = Field(default=2, ge=0, le=7)
    rare_days_since_last: int = Field(default=3, ge=1, le=30)


class VoiceprintConfig(BaseModel):
    enabled: bool = True
    model_path: str = "models/voiceprint.onnx"
    match_threshold: float = Field(default=0.60, ge=0.0, le=1.0)
    min_audio_sec: float = Field(default=0.6, ge=0.1, le=5.0)
    sample_rate: int = 16000
    input_name: str = ""
    output_name: str = ""


class SpeakerConfig(BaseModel):
    """Per-segment speaker attribution / owner-lock settings for stream utterances."""

    segment_attribution_enabled: bool = True
    discard_non_owner_segments: bool = True
    speaker_change_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    overlap_low_similarity_threshold: float = Field(default=0.25, ge=0.0, le=1.0)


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
    reminders: ReminderConfig = Field(default_factory=ReminderConfig)
    speaker: SpeakerConfig = Field(default_factory=SpeakerConfig)
    voiceprint: VoiceprintConfig = Field(default_factory=VoiceprintConfig)

    def resolve_path(self, raw_path: str | Path) -> Path:
        p = Path(raw_path)
        if p.is_absolute():
            return p
        return (self.project_root / p).resolve()

    def resolve_data_file(self, raw_path: str | Path | None) -> Path | None:
        """Resolve a stored media/clip path across macOS <-> Windows migrations.

        If the stored path exists directly, returns it as-is. Otherwise extracts the
        relative subpath under 'data/' (or 'assets/' / 'recordings/') and resolves it
        against this machine's `config.data_path` so copying `baimao.db` + `data/` works
        without rewriting SQL rows.
        """
        if not raw_path:
            return None
        raw_str = str(raw_path).strip()
        if not raw_str:
            return None
        direct = Path(raw_str)
        if direct.exists():
            return direct
        if not direct.is_absolute():
            rel_project = (self.project_root / direct).resolve()
            if rel_project.exists():
                return rel_project
            rel_data = (self.data_path / direct).resolve()
            if rel_data.exists():
                return rel_data

        # Normalize Windows/POSIX separators to locate portable subpath after /data/
        norm = raw_str.replace("\\", "/")
        lower = norm.lower()
        for marker in ("/data/", "data/"):
            idx = lower.rfind(marker)
            if idx != -1:
                sub = norm[idx + len(marker) :].lstrip("/")
                if sub:
                    candidate = (self.data_path / sub).resolve()
                    if candidate.exists():
                        return candidate
        for anchor in ("assets/", "recordings/"):
            idx = lower.rfind(anchor)
            if idx != -1:
                sub = norm[idx:].lstrip("/")
                if sub:
                    candidate = (self.data_path / sub).resolve()
                    if candidate.exists():
                        return candidate
        return direct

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
