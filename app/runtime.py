"""Application runtime wiring: owns DB, audio engine, AI stack, and WebSocket event broadcast."""

from __future__ import annotations

import asyncio
import logging
import socket
from typing import Any

from fastapi import WebSocket

from app.ai.asr import SenseVoiceASR
from app.ai.llm import LMStudioClient, normalize_thinking_budget
from app.ai.tts.base import TTSEngine, create_tts_engine, normalize_tts_engine_name
from app.ai.wake_vad import VadEngine, WakeWordEngine
from app.audio.input_manager import AudioInputManager
from app.audio.player import AudioPlayer, AudioSink
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig, load_config
from app.db.database import init_database
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary
from app.media.sfx import SfxLibrary

logger = logging.getLogger(__name__)


def detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.1.1", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


class AppRuntime:
    def __init__(
        self,
        config: AppConfig | None = None,
        *,
        audio_sink: AudioSink | None = None,
        asr: SenseVoiceASR | None = None,
        tts: TTSEngine | None = None,
        llm: LMStudioClient | None = None,
        fetcher: BilibiliFetcher | None = None,
    ) -> None:
        self.config = config or load_config()
        self.config.ensure_directories()

        self.repo = Repository(self.config.db_path)
        self.library = MediaLibrary(self.config, self.repo)
        self.fetcher = fetcher or BilibiliFetcher(self.config, self.repo)
        self.sfx = SfxLibrary(self.config)

        self.ws_clients: set[WebSocket] = set()

        self.player = AudioPlayer(
            self.config,
            sink=audio_sink,
            on_event=self.broadcast_event,
        )
        self.kws = WakeWordEngine(self.config)
        self.vad = VadEngine(
            self.config,
            min_silence_sec=self.config.companion.utterance_min_silence_ms / 1000.0,
        )
        self.asr = asr or SenseVoiceASR(self.config)
        self.tts = tts or create_tts_engine(self.config)
        self._qwen3_tts_cache: TTSEngine | None = self.tts if self.tts.name == "qwen3_tts" else None
        self.llm = llm or LMStudioClient(self.config)

        self.state_machine = InteractionStateMachine(
            config=self.config,
            repo=self.repo,
            library=self.library,
            fetcher=self.fetcher,
            player=self.player,
            asr=self.asr,
            tts=self.tts,
            llm=self.llm,
            sfx=self.sfx,
            on_event=self.broadcast_event,
        )
        self.input_manager = AudioInputManager(
            self.config,
            self.state_machine,
            self.kws,
            self.vad,
        )

    @property
    def working_memory(self) -> dict[str, Any]:
        return self.state_machine.get_working_memory_state()

    async def startup(self) -> None:
        await init_database(self.config.db_path, seed_poems=True)
        await self._apply_persisted_settings()
        scanned = await self.library.scan_local_assets()
        if scanned:
            logger.info("Registered %d local audio assets", scanned)
        if self.config.audio.enable_local_mic:
            self.input_manager.start_local_mic(asyncio.get_running_loop())

    async def shutdown(self) -> None:
        self.input_manager.stop_local_mic()
        await self.state_machine.shutdown()
        await self.player.interrupt()

    async def broadcast_event(self, event: str, data: dict[str, Any]) -> None:
        if not self.ws_clients:
            return
        payload = {"event": event, "data": data}
        stale: list[WebSocket] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.ws_clients.discard(ws)

    async def _apply_persisted_settings(self) -> None:
        saved = await self.repo.get_all_settings()
        if not saved:
            return
        await self.apply_settings_patch(saved, persist=False)

    async def apply_settings_patch(self, patch: dict[str, Any], *, persist: bool = True) -> dict[str, Any]:
        """Update runtime config live and optionally persist to SQLite."""
        valid_keys = {
            "role_name",
            "wake_word",
            "child_name",
            "child_age_months",
            "auto_save_utterance_clips",
            "continuous_conversation_enabled",
            "continuous_conversation_timeout_sec",
            "output_device_name",
            "input_device_name",
            "enable_local_mic",
            "max_volume_cap",
            "llm_base_url",
            "llm_model",
            "llm_disable_thinking",
            "llm_thinking_budget_tokens",
            "llm_timeout_sec",
            "tts_engine",
            "qwen3_tts_voice",
            "qwen3_tts_api_url",
            "poem_target_chars_per_sec",
            "enable_bilibili_search",
        }
        cleaned = {k: v for k, v in patch.items() if k in valid_keys}

        if "role_name" in cleaned:
            self.config.companion.role_name = str(cleaned["role_name"]).strip() or "白猫"
        if "wake_word" in cleaned:
            ww = str(cleaned["wake_word"]).strip() or "白猫白猫"
            if ww != self.config.companion.wake_word:
                self.config.companion.wake_word = ww
                self.kws.reload(ww)
        if "child_name" in cleaned:
            self.config.companion.child_name = str(cleaned["child_name"]).strip() or "宝宝"
        if "child_age_months" in cleaned:
            self.config.companion.child_age_months = max(6, min(96, int(cleaned["child_age_months"])))
        if "auto_save_utterance_clips" in cleaned:
            self.config.companion.auto_save_utterance_clips = bool(cleaned["auto_save_utterance_clips"])
        if "continuous_conversation_enabled" in cleaned:
            self.config.companion.continuous_conversation_enabled = bool(
                cleaned["continuous_conversation_enabled"]
            )
        if "continuous_conversation_timeout_sec" in cleaned:
            raw_timeout = int(cleaned["continuous_conversation_timeout_sec"])
            # 0 means stay listening while the page stays in foreground; finite values clamp safely.
            self.config.companion.continuous_conversation_timeout_sec = (
                0 if raw_timeout <= 0 else max(15, min(600, raw_timeout))
            )
        if "output_device_name" in cleaned:
            name = str(cleaned["output_device_name"])
            self.config.audio.output_device_name = name
            self.player.set_output_device(name)
        if "input_device_name" in cleaned:
            self.config.audio.input_device_name = str(cleaned["input_device_name"])
        if "enable_local_mic" in cleaned:
            enabled = bool(cleaned["enable_local_mic"])
            self.config.audio.enable_local_mic = enabled
            if enabled:
                self.input_manager.start_local_mic(asyncio.get_running_loop())
            else:
                self.input_manager.stop_local_mic()
        if "max_volume_cap" in cleaned:
            cap = self.player.set_max_volume_cap(float(cleaned["max_volume_cap"]))
            self.config.audio.max_volume_cap = cap
        if "llm_base_url" in cleaned:
            self.config.llm.base_url = str(cleaned["llm_base_url"]).strip()
            self.llm.refresh_config()
        if "llm_model" in cleaned:
            self.config.llm.model = str(cleaned["llm_model"]).strip() or "auto"
            self.llm.refresh_config()
        if "llm_disable_thinking" in cleaned:
            self.config.llm.disable_thinking = bool(cleaned["llm_disable_thinking"])
        if "llm_thinking_budget_tokens" in cleaned:
            self.config.llm.thinking_budget_tokens = normalize_thinking_budget(
                cleaned["llm_thinking_budget_tokens"],
                default=self.config.llm.thinking_budget_tokens,
            )
        if "llm_timeout_sec" in cleaned:
            self.config.llm.timeout_sec = max(1.0, min(60.0, float(cleaned["llm_timeout_sec"])))
            self.llm.refresh_config()
        old_engine = normalize_tts_engine_name(self.config.voice_models.tts_engine)
        if "tts_engine" in cleaned:
            self.config.voice_models.tts_engine = normalize_tts_engine_name(str(cleaned["tts_engine"]))
        if "qwen3_tts_voice" in cleaned:
            voice = str(cleaned["qwen3_tts_voice"]).strip() or "serena"
            self.config.voice_models.qwen3_tts_voice = voice
            if self._qwen3_tts_cache is not None and hasattr(self._qwen3_tts_cache, "set_speaker"):
                self._qwen3_tts_cache.set_speaker(voice)
            if self.tts.name in ("qwen3_tts", "qwen3_api") and hasattr(self.tts, "set_speaker"):
                self.tts.set_speaker(voice)
        if "qwen3_tts_api_url" in cleaned:
            url = str(cleaned["qwen3_tts_api_url"]).strip() or "http://127.0.0.1:50080"
            self.config.voice_models.qwen3_tts_api_url = url
            if self.tts.name == "qwen3_api" and hasattr(self.tts, "refresh_config"):
                self.tts.refresh_config()
        if "poem_target_chars_per_sec" in cleaned:
            try:
                cps = float(cleaned["poem_target_chars_per_sec"])
            except (TypeError, ValueError):
                cps = self.config.voice_models.poem_target_chars_per_sec
            self.config.voice_models.poem_target_chars_per_sec = round(max(1.40, min(2.50, cps)), 2)

        new_engine = normalize_tts_engine_name(self.config.voice_models.tts_engine)
        self.config.voice_models.tts_engine = new_engine
        if new_engine != old_engine:
            if new_engine == "qwen3" and self._qwen3_tts_cache is not None:
                self.tts = self._qwen3_tts_cache
            else:
                self.tts = create_tts_engine(self.config)
                if self.tts.name == "qwen3_tts":
                    self._qwen3_tts_cache = self.tts
            self.state_machine.tts = self.tts
        if "enable_bilibili_search" in cleaned:
            self.config.media.enable_bilibili_search = bool(cleaned["enable_bilibili_search"])

        if "continuous_conversation_enabled" in cleaned or "continuous_conversation_timeout_sec" in cleaned:
            await self.input_manager.refresh_conversation_policy()

        if persist and cleaned:
            await self.repo.set_settings(cleaned)
        return self.get_settings_dict()

    def get_settings_dict(self) -> dict[str, Any]:
        return {
            "role_name": self.config.companion.role_name,
            "wake_word": self.config.companion.wake_word,
            "child_name": self.config.companion.child_name,
            "child_age_months": self.config.companion.child_age_months,
            "auto_save_utterance_clips": self.config.companion.auto_save_utterance_clips,
            "continuous_conversation_enabled": self.config.companion.continuous_conversation_enabled,
            "continuous_conversation_timeout_sec": self.config.companion.continuous_conversation_timeout_sec,
            "output_device_name": self.config.audio.output_device_name,
            "resolved_output_device": self.player.snapshot.output_device,
            "input_device_name": self.config.audio.input_device_name,
            "enable_local_mic": self.config.audio.enable_local_mic,
            "local_mic_active": self.input_manager.local_mic_active,
            "local_mic_name": self.input_manager.local_mic_name,
            "max_volume_cap": self.player.max_volume_cap,
            "llm_base_url": self.config.llm.base_url,
            "llm_model": self.config.llm.model,
            "llm_disable_thinking": self.config.llm.disable_thinking,
            "llm_thinking_budget_tokens": self.config.llm.thinking_budget_tokens,
            "llm_timeout_sec": self.config.llm.timeout_sec,
            "tts_engine": normalize_tts_engine_name(self.config.voice_models.tts_engine),
            "qwen3_tts_voice": self.config.voice_models.qwen3_tts_voice,
            "qwen3_tts_api_url": self.config.voice_models.qwen3_tts_api_url,
            "poem_target_chars_per_sec": self.config.voice_models.poem_target_chars_per_sec,
            "active_tts_engine": self.tts.name,
            "active_tts_detail": self.tts.detail,
            "enable_bilibili_search": self.config.media.enable_bilibili_search,
        }
