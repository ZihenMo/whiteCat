import XCTest
@testable import BaiMaoCore

final class DTOsTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, from json: String) throws -> T {
        try JSONDecoder().decode(T.self, from: Data(json.utf8))
    }

    // MARK: - TrackDTO

    func testTrackDTODecodesBackendListTracksShape() throws {
        let json = #"""
        {
          "id": 12,
          "title": "小星星",
          "pinyin": "xiao xing xing",
          "category": "song",
          "author": "佚名",
          "lyrics_text": "一闪一闪亮晶晶",
          "imagery_note": "夜空中的小星星",
          "audio_path": "/Users/test/data/assets/music/xiaoxingxing.mp3",
          "duration_sec": 128.4,
          "source_type": "local",
          "source_url": "",
          "is_blacklisted": false,
          "play_count": 8,
          "utterance_count": 2,
          "last_played_at": "2027-01-01 20:00:00",
          "created_at": "2026-12-01 10:00:00",
          "in_weekly": true,
          "position": 3,
          "future_backend_field": "ignored"
        }
        """#
        let track = try decode(TrackDTO.self, from: json)
        XCTAssertEqual(track.id, 12)
        XCTAssertEqual(track.title, "小星星")
        XCTAssertEqual(track.category, "song")
        XCTAssertEqual(track.categoryLabel, "儿歌")
        XCTAssertEqual(track.author, "佚名")
        XCTAssertEqual(track.lyricsText, "一闪一闪亮晶晶")
        XCTAssertEqual(track.imageryNote, "夜空中的小星星")
        XCTAssertEqual(track.audioPath, "/Users/test/data/assets/music/xiaoxingxing.mp3")
        XCTAssertEqual(track.durationSec, 128.4)
        XCTAssertEqual(track.sourceType, "local")
        XCTAssertEqual(track.sourceUrl, "")
        XCTAssertFalse(track.isBlacklisted)
        XCTAssertEqual(track.playCount, 8)
        XCTAssertEqual(track.utteranceCount, 2)
        XCTAssertEqual(track.lastPlayedAt, "2027-01-01 20:00:00")
        XCTAssertEqual(track.createdAt, "2026-12-01 10:00:00")
        XCTAssertEqual(track.inWeekly, true)
        XCTAssertEqual(track.position, 3)
        XCTAssertEqual(track.pinyin, "xiao xing xing")
    }

    func testTrackDTOMissingOptionalFieldsAreTolerated() throws {
        let json = #"{"id": 1, "title": "静夜思", "category": "poem"}"#
        let track = try decode(TrackDTO.self, from: json)
        XCTAssertEqual(track.id, 1)
        XCTAssertEqual(track.title, "静夜思")
        XCTAssertEqual(track.category, "poem")
        XCTAssertEqual(track.categoryLabel, "诗词")
        XCTAssertNil(track.audioPath)
        XCTAssertNil(track.inWeekly)
        XCTAssertNil(track.position)
        XCTAssertNil(track.lastPlayedAt)
        XCTAssertNil(track.createdAt)
        XCTAssertNil(track.pinyin)
        XCTAssertEqual(track.author, "")
        XCTAssertEqual(track.lyricsText, "")
        XCTAssertEqual(track.durationSec, 0)
        XCTAssertFalse(track.isBlacklisted)
        XCTAssertEqual(track.playCount, 0)
    }

    func testCategoryLabelMatchesWebAPIJS() throws {
        let expectations: [(String, String)] = [
            ("song", "儿歌"),
            ("poem", "诗词"),
            ("story", "故事"),
            ("music", "歌曲"),
            ("unknown-category", "儿歌"),
        ]
        for (category, label) in expectations {
            let track = try decode(TrackDTO.self, from: #"{"id": 1, "title": "t", "category": "\#(category)"}"#)
            XCTAssertEqual(track.category, category)
            XCTAssertEqual(track.categoryLabel, label)
        }
    }

    // MARK: - PlaybackSnapshot

    func testPlaybackSnapshotDecodesPlayerToDictShape() throws {
        let json = #"""
        {
          "status": "playing",
          "mode": "audio",
          "current_track": {
            "id": 12,
            "title": "小星星",
            "category": "song",
            "author": "佚名",
            "lyrics_text": "",
            "imagery_note": "",
            "audio_path": "/tmp/x.mp3",
            "duration_sec": 128.4,
            "source_type": "local",
            "source_url": "",
            "is_blacklisted": false,
            "play_count": 8,
            "utterance_count": 2,
            "in_weekly": true
          },
          "queue_length": 4,
          "queue_index": 1,
          "repeat_mode": "off",
          "position_sec": 12.5,
          "duration_sec": 128.4,
          "volume": 0.5,
          "max_volume_cap": 0.7,
          "output_device": "扬声器 (2- JBL Pulse 3)",
          "duck": 0.35
        }
        """#
        let snapshot = try decode(PlaybackSnapshot.self, from: json)
        XCTAssertEqual(snapshot.status, "playing")
        XCTAssertEqual(snapshot.mode, "audio")
        XCTAssertEqual(snapshot.currentTrack?.title, "小星星")
        XCTAssertEqual(snapshot.queueLength, 4)
        XCTAssertEqual(snapshot.queueIndex, 1)
        XCTAssertEqual(snapshot.repeatMode, "off")
        XCTAssertEqual(snapshot.positionSec, 12.5)
        XCTAssertEqual(snapshot.durationSec, 128.4)
        XCTAssertEqual(snapshot.volume, 0.5)
        XCTAssertEqual(snapshot.maxVolumeCap, 0.7)
        XCTAssertEqual(snapshot.outputDevice, "扬声器 (2- JBL Pulse 3)")
        XCTAssertEqual(snapshot.duck, 0.35)
    }

    func testPlaybackSnapshotDefaultsMatchWebStore() throws {
        let snapshot = try decode(PlaybackSnapshot.self, from: "{}")
        XCTAssertEqual(snapshot.status, "idle")
        XCTAssertEqual(snapshot.mode, "audio")
        XCTAssertNil(snapshot.currentTrack)
        XCTAssertEqual(snapshot.queueLength, 0)
        XCTAssertEqual(snapshot.queueIndex, -1)
        XCTAssertEqual(snapshot.repeatMode, "off")
        XCTAssertEqual(snapshot.positionSec, 0)
        XCTAssertEqual(snapshot.durationSec, 0)
        XCTAssertEqual(snapshot.volume, 0.5)
        XCTAssertEqual(snapshot.maxVolumeCap, 0.7)
        XCTAssertEqual(snapshot.outputDevice, "连接中...")
        XCTAssertNil(snapshot.duck)
        XCTAssertNotNil(try decode(PlaybackSnapshot.self, from: #"{"status":"idle","unknown":123}"#))
    }

    // MARK: - SettingsDTO

    func testSettingsDTODecodesAllRuntimeSettingsKeys() throws {
        let json = #"""
        {
          "role_name": "白猫",
          "wake_word": "白猫白猫",
          "child_name": "乐乐",
          "child_age_months": 36,
          "auto_save_utterance_clips": false,
          "continuous_conversation_enabled": true,
          "continuous_conversation_timeout_sec": 120,
          "output_device_name": "JBL Pulse 3",
          "resolved_output_device": "扬声器 (2- JBL Pulse 3)",
          "input_device_name": "MacBook 麦克风",
          "enable_local_mic": false,
          "local_mic_active": true,
          "local_mic_name": "MacBook Pro 麦克风",
          "max_volume_cap": 0.65,
          "llm_base_url": "http://192.168.1.5:47832/v1",
          "llm_model": "qwen3-32b",
          "llm_disable_thinking": false,
          "llm_thinking_budget_tokens": 256,
          "llm_timeout_sec": 35.5,
          "tts_engine": "qwen3_api",
          "qwen3_tts_voice": "vivian",
          "qwen3_tts_api_url": "http://192.168.1.5:50080",
          "poem_target_chars_per_sec": 2.0,
          "active_tts_engine": "qwen3_api",
          "active_tts_detail": "Qwen3-TTS API 已连接",
          "enable_bilibili_search": false,
          "future_flag": true
        }
        """#
        let settings = try decode(SettingsDTO.self, from: json)
        XCTAssertEqual(settings.roleName, "白猫")
        XCTAssertEqual(settings.wakeWord, "白猫白猫")
        XCTAssertEqual(settings.childName, "乐乐")
        XCTAssertEqual(settings.childAgeMonths, 36)
        XCTAssertFalse(settings.autoSaveUtteranceClips)
        XCTAssertTrue(settings.continuousConversationEnabled)
        XCTAssertEqual(settings.continuousConversationTimeoutSec, 120)
        XCTAssertEqual(settings.outputDeviceName, "JBL Pulse 3")
        XCTAssertEqual(settings.resolvedOutputDevice, "扬声器 (2- JBL Pulse 3)")
        XCTAssertEqual(settings.inputDeviceName, "MacBook 麦克风")
        XCTAssertFalse(settings.enableLocalMic)
        XCTAssertTrue(settings.localMicActive)
        XCTAssertEqual(settings.localMicName, "MacBook Pro 麦克风")
        XCTAssertEqual(settings.maxVolumeCap, 0.65)
        XCTAssertEqual(settings.llmBaseUrl, "http://192.168.1.5:47832/v1")
        XCTAssertEqual(settings.llmModel, "qwen3-32b")
        XCTAssertFalse(settings.llmDisableThinking)
        XCTAssertEqual(settings.llmThinkingBudgetTokens, 256)
        XCTAssertEqual(settings.llmTimeoutSec, 35.5)
        XCTAssertEqual(settings.ttsEngine, "qwen3_api")
        XCTAssertEqual(settings.qwen3TtsVoice, "vivian")
        XCTAssertEqual(settings.qwen3TtsApiUrl, "http://192.168.1.5:50080")
        XCTAssertEqual(settings.poemTargetCharsPerSec, 2.0)
        XCTAssertEqual(settings.activeTtsEngine, "qwen3_api")
        XCTAssertEqual(settings.activeTtsDetail, "Qwen3-TTS API 已连接")
        XCTAssertFalse(settings.enableBilibiliSearch)
        // 未知新增键保留在 raw 中。
        XCTAssertEqual(settings.raw["future_flag"]?.boolValue, true)
        XCTAssertEqual(settings.raw["role_name"]?.stringValue, "白猫")
    }

    func testSettingsDTOMissingFieldsUseDefaults() throws {
        let settings = try decode(SettingsDTO.self, from: #"{"role_name": "小白", "unknown_key": 42}"#)
        XCTAssertEqual(settings.roleName, "小白")
        XCTAssertEqual(settings.wakeWord, "白猫白猫")
        XCTAssertEqual(settings.childName, "宝宝")
        XCTAssertEqual(settings.childAgeMonths, 24)
        XCTAssertTrue(settings.autoSaveUtteranceClips)
        XCTAssertTrue(settings.continuousConversationEnabled)
        XCTAssertEqual(settings.continuousConversationTimeoutSec, 60)
        XCTAssertEqual(settings.maxVolumeCap, 0.7)
        XCTAssertEqual(settings.llmModel, "auto")
        XCTAssertEqual(settings.ttsEngine, "qwen3")
        XCTAssertEqual(settings.qwen3TtsVoice, "serena")
        XCTAssertEqual(settings.poemTargetCharsPerSec, 1.85)
        XCTAssertTrue(settings.enableBilibiliSearch)
        XCTAssertEqual(settings.raw["unknown_key"]?.intValue, 42)
    }

    // MARK: - WorkingMemoryDTO

    func testWorkingMemoryDTODecodesToPublicDictShape() throws {
        let json = #"""
        {
          "suspended_media": {
            "queue": [{"id": 1}],
            "queue_index": 0,
            "repeat_mode": "off",
            "mode": "audio",
            "current_track": {"id": 1, "title": "小星星"},
            "position_sec": 12.3,
            "duration_sec": 100.0
          },
          "pending_action": {"intent": "play_track", "query": "小星星"},
          "recent_turns": [
            {"role": "user", "text": "播放小星星"},
            {"role": "assistant", "text": "好的"}
          ],
          "queued_turns": [{"text": "下一首"}],
          "background_tasks": {
            "task-1": {
              "id": "task-1",
              "label": "搜索歌曲",
              "status": "running",
              "created_at": 100.0,
              "finished_at": null,
              "result": null,
              "error": ""
            }
          },
          "notifications": [{"text": "后台任务完成", "level": "info"}],
          "pending_reminder_id": 5,
          "last_reminded_reminder_ids": [1, 2]
        }
        """#
        let memory = try decode(WorkingMemoryDTO.self, from: json)
        XCTAssertEqual(memory.suspendedMedia?["queue"]?[0]?["id"]?.intValue, 1)
        XCTAssertEqual(memory.suspendedMedia?["current_track"]?["title"]?.stringValue, "小星星")
        XCTAssertEqual(memory.pendingAction?["intent"]?.stringValue, "play_track")
        XCTAssertEqual(memory.recentTurns.count, 2)
        XCTAssertEqual(memory.recentTurns[0]["text"]?.stringValue, "播放小星星")
        XCTAssertEqual(memory.queuedTurns.count, 1)
        XCTAssertEqual(memory.backgroundTasks["task-1"]?["status"]?.stringValue, "running")
        XCTAssertEqual(memory.notifications.first?["text"]?.stringValue, "后台任务完成")
    }

    func testWorkingMemoryDTOEmptyPayloadDefaults() throws {
        let memory = try decode(WorkingMemoryDTO.self, from: "{}")
        XCTAssertNil(memory.suspendedMedia)
        XCTAssertNil(memory.pendingAction)
        XCTAssertTrue(memory.recentTurns.isEmpty)
        XCTAssertTrue(memory.queuedTurns.isEmpty)
        XCTAssertTrue(memory.backgroundTasks.isEmpty)
        XCTAssertTrue(memory.notifications.isEmpty)
    }

    // MARK: - Animals

    func testAnimalDTODecodesCatalogPlusAvailability() throws {
        let json = #"""
        {
          "id": "dog",
          "name": "小狗",
          "emoji": "🐶",
          "filename": "dog.mp3",
          "sound_word": "汪汪叫",
          "aliases": ["小狗", "狗", "汪汪"],
          "hint": "它会摇尾巴，爱啃骨头",
          "fun_fact": "小狗开心的时候会摇尾巴",
          "audio_path": "/Users/test/data/assets/sfx/animals/dog.mp3",
          "available": true,
          "duration_sec": 4.2
        }
        """#
        let animal = try decode(AnimalDTO.self, from: json)
        XCTAssertEqual(animal.id, "dog")
        XCTAssertEqual(animal.name, "小狗")
        XCTAssertEqual(animal.emoji, "🐶")
        XCTAssertEqual(animal.soundWord, "汪汪叫")
        XCTAssertEqual(animal.aliases, ["小狗", "狗", "汪汪"])
        XCTAssertEqual(animal.filename, "dog.mp3")
        XCTAssertEqual(animal.audioPath, "/Users/test/data/assets/sfx/animals/dog.mp3")
        XCTAssertTrue(animal.available)
        XCTAssertEqual(animal.durationSec, 4.2)
    }

    func testAnimalDTOMissingAudioPathIsTolerated() throws {
        let json = #"""
        {"id": "cat", "name": "小猫", "emoji": "🐱", "filename": "cat.mp3", "sound_word": "喵喵叫", "aliases": [], "audio_path": null, "available": false, "duration_sec": 0.0}
        """#
        let animal = try decode(AnimalDTO.self, from: json)
        XCTAssertNil(animal.audioPath)
        XCTAssertFalse(animal.available)
        XCTAssertEqual(animal.durationSec, 0)
        XCTAssertEqual(animal.name, "小猫")
    }

    func testAnimalGameStateDecodesToPublicDict() throws {
        let json = #"""
        {
          "active": true,
          "phase": "playing",
          "total": 2,
          "current_index": 0,
          "status_text": "听一听这是什么动物？",
          "animals": [
            {"id": "dog", "name": "小狗", "emoji": "🐶", "sound_word": "汪汪叫"},
            {"id": "cat", "name": "小猫", "emoji": "🐱", "sound_word": "喵喵叫"}
          ],
          "unknown_field": "ignored"
        }
        """#
        let state = try decode(AnimalGameState.self, from: json)
        XCTAssertTrue(state.active)
        XCTAssertEqual(state.phase, "playing")
        XCTAssertEqual(state.total, 2)
        XCTAssertEqual(state.currentIndex, 0)
        XCTAssertEqual(state.statusText, "听一听这是什么动物？")
        XCTAssertEqual(state.animals.count, 2)
        XCTAssertEqual(state.animals[0].id, "dog")
        XCTAssertEqual(state.animals[0].soundWord, "汪汪叫")
        XCTAssertEqual(state.animals[1].emoji, "🐱")

        let idle = try decode(AnimalGameState.self, from: "{}")
        XCTAssertFalse(idle.active)
        XCTAssertEqual(idle.phase, "idle")
        XCTAssertEqual(idle.currentIndex, -1)
        XCTAssertTrue(idle.animals.isEmpty)
    }

    // MARK: - HealthResponse

    func testHealthResponseDecodesRoutesSettingsShape() throws {
        let json = #"""
        {
          "status": "ok",
          "version": "1.0.0",
          "lan_ip": "192.168.1.10",
          "interaction_state": "IDLE",
          "output_device": "扬声器 (2- JBL Pulse 3)",
          "volume": 0.5,
          "max_volume_cap": 0.7,
          "working_memory": {
            "suspended_media": null,
            "pending_action": null,
            "recent_turns": [],
            "queued_turns": [],
            "background_tasks": {},
            "notifications": []
          },
          "engines": {
            "kws": {"ready": true, "detail": "KWS 已就绪"},
            "vad": {"ready": true, "detail": "VAD 已就绪"},
            "turn": {"ready": true, "detail": "Smart Turn 已就绪"},
            "asr": {"ready": true, "detail": "SenseVoice 已就绪"},
            "tts": {"name": "qwen3_api", "ready": true, "detail": "HTTP TTS 已连接"},
            "llm": {
              "base_url": "http://192.168.1.5:47832/v1",
              "configured_model": "auto",
              "available_models": ["qwen3-32b", "qwen3-8b"],
              "online": true,
              "server_reachable": true,
              "detail": "已加载 2 个模型",
              "disable_thinking": true,
              "thinking_budget_tokens": 128
            }
          },
          "local_mic": {"enabled": false, "active": false, "name": ""},
          "extra": "ignored"
        }
        """#
        let health = try decode(HealthResponse.self, from: json)
        XCTAssertEqual(health.status, "ok")
        XCTAssertEqual(health.version, "1.0.0")
        XCTAssertEqual(health.lanIp, "192.168.1.10")
        XCTAssertEqual(health.interactionState, "IDLE")
        XCTAssertEqual(health.outputDevice, "扬声器 (2- JBL Pulse 3)")
        XCTAssertEqual(health.volume, 0.5)
        XCTAssertEqual(health.maxVolumeCap, 0.7)
        XCTAssertEqual(health.engines.kws.ready, true)
        XCTAssertEqual(health.engines.kws.detail, "KWS 已就绪")
        XCTAssertEqual(health.engines.vad.ready, true)
        XCTAssertEqual(health.engines.turn.ready, true)
        XCTAssertEqual(health.engines.asr.detail, "SenseVoice 已就绪")
        XCTAssertEqual(health.engines.tts.name, "qwen3_api")
        XCTAssertEqual(health.engines.tts.ready, true)
        XCTAssertEqual(health.engines.tts.detail, "HTTP TTS 已连接")
        XCTAssertEqual(health.engines.llm.baseUrl, "http://192.168.1.5:47832/v1")
        XCTAssertEqual(health.engines.llm.configuredModel, "auto")
        XCTAssertEqual(health.engines.llm.availableModels, ["qwen3-32b", "qwen3-8b"])
        XCTAssertEqual(health.engines.llm.online, true)
        XCTAssertEqual(health.engines.llm.serverReachable, true)
        XCTAssertEqual(health.engines.llm.detail, "已加载 2 个模型")
        XCTAssertEqual(health.engines.llm.disableThinking, true)
        XCTAssertEqual(health.engines.llm.thinkingBudgetTokens, 128)
        XCTAssertFalse(health.localMic.enabled)
        XCTAssertFalse(health.localMic.active)
        XCTAssertEqual(health.localMic.name, "")
        XCTAssertTrue(health.workingMemory.recentTurns.isEmpty)
    }

    func testHealthResponseToleratesMissingSections() throws {
        let health = try decode(HealthResponse.self, from: #"{"status": "ok", "unknown": true}"#)
        XCTAssertEqual(health.status, "ok")
        XCTAssertEqual(health.version, "")
        XCTAssertNil(health.engines.llm.online)
        XCTAssertNil(health.engines.tts.name)
        XCTAssertFalse(health.localMic.enabled)
    }

    // MARK: - InitPayload

    func testInitPayloadDecodesWSAudioInitEventData() throws {
        let json = #"""
        {
          "client_id": "ws_12345678",
          "interaction_state": "LISTENING",
          "playback": {
            "status": "idle",
            "mode": "audio",
            "current_track": null,
            "queue_length": 0,
            "queue_index": -1,
            "repeat_mode": "off",
            "position_sec": 0.0,
            "duration_sec": 0.0,
            "volume": 0.5,
            "max_volume_cap": 0.7,
            "output_device": "System Default",
            "duck": 1.0
          },
          "settings": {
            "role_name": "白猫",
            "wake_word": "白猫白猫",
            "child_name": "宝宝",
            "child_age_months": 24,
            "auto_save_utterance_clips": true,
            "continuous_conversation_enabled": true,
            "continuous_conversation_timeout_sec": 60,
            "output_device_name": "JBL Pulse 3",
            "resolved_output_device": "System Default",
            "input_device_name": "",
            "enable_local_mic": false,
            "local_mic_active": false,
            "local_mic_name": "",
            "max_volume_cap": 0.7,
            "llm_base_url": "http://127.0.0.1:47832/v1",
            "llm_model": "auto",
            "llm_disable_thinking": true,
            "llm_thinking_budget_tokens": 128,
            "llm_timeout_sec": 28.0,
            "tts_engine": "qwen3",
            "qwen3_tts_voice": "serena",
            "qwen3_tts_api_url": "http://127.0.0.1:50080",
            "poem_target_chars_per_sec": 1.85,
            "active_tts_engine": "qwen3",
            "active_tts_detail": "本地 Qwen3-TTS 已就绪",
            "enable_bilibili_search": true
          },
          "animal_game": {
            "active": false,
            "phase": "idle",
            "total": 0,
            "current_index": -1,
            "status_text": "",
            "animals": []
          },
          "conversation_active": true,
          "working_memory": {
            "suspended_media": null,
            "pending_action": null,
            "recent_turns": [{"role": "user", "text": "你好"}],
            "queued_turns": [],
            "background_tasks": {},
            "notifications": []
          },
          "unknown_extra": "ignored"
        }
        """#
        let payload = try decode(InitPayload.self, from: json)
        XCTAssertEqual(payload.clientId, "ws_12345678")
        XCTAssertEqual(payload.interactionState, "LISTENING")
        XCTAssertEqual(payload.playback.outputDevice, "System Default")
        XCTAssertEqual(payload.playback.duck, 1.0)
        XCTAssertEqual(payload.settings.roleName, "白猫")
        XCTAssertEqual(payload.settings.activeTtsDetail, "本地 Qwen3-TTS 已就绪")
        XCTAssertFalse(payload.animalGame.active)
        XCTAssertTrue(payload.conversationActive)
        XCTAssertEqual(payload.workingMemory.recentTurns.first?["text"]?.stringValue, "你好")
    }

    func testInitPayloadToleratesMissingFields() throws {
        let payload = try decode(InitPayload.self, from: #"{"client_id": "ws_1"}"#)
        XCTAssertEqual(payload.clientId, "ws_1")
        XCTAssertEqual(payload.interactionState, "IDLE")
        XCTAssertEqual(payload.playback.status, "idle")
        XCTAssertEqual(payload.settings.wakeWord, "白猫白猫")
        XCTAssertFalse(payload.conversationActive)
        XCTAssertFalse(payload.animalGame.active)
    }
}
