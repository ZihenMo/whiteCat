import XCTest
@testable import BaiMaoCore

@MainActor
final class SessionStoreEventTests: XCTestCase {
    func testInitEventAppliesPayload() async {
        let h = SessionHarness()
        await h.send("init", #"""
        {
          "client_id": "ws_1",
          "interaction_state": "LISTENING",
          "playback": {
            "status": "playing", "mode": "audio",
            "current_track": {"id": 7, "title": "小星星", "category": "song"},
            "queue_length": 3, "queue_index": 1, "repeat_mode": "repeat_one",
            "position_sec": 12.5, "duration_sec": 60, "volume": 0.8,
            "max_volume_cap": 0.9, "output_device": "LivingRoom"
          },
          "settings": {"role_name": "小白", "wake_word": "小白小白", "continuous_conversation_enabled": false},
          "animal_game": {
            "active": true, "phase": "running", "total": 3, "current_index": 1,
            "status_text": "进行中",
            "animals": [{"id": "dog", "name": "小狗", "emoji": "🐶", "sound_word": "汪汪"}]
          },
          "conversation_active": false,
          "working_memory": {
            "suspended_media": null, "pending_action": null, "recent_turns": [],
            "queued_turns": [], "background_tasks": {}, "notifications": []
          }
        }
        """#)

        let state = h.store.state
        XCTAssertEqual(state.interactionState, .listening)
        XCTAssertEqual(state.playback.status, "playing")
        XCTAssertEqual(state.playback.mode, "audio")
        XCTAssertEqual(state.playback.currentTrack?.id, 7)
        XCTAssertEqual(state.playback.currentTrack?.title, "小星星")
        XCTAssertEqual(state.playback.queueLength, 3)
        XCTAssertEqual(state.playback.queueIndex, 1)
        XCTAssertEqual(state.playback.repeatMode, "repeat_one")
        XCTAssertEqual(state.playback.positionSec, 12.5, accuracy: 0.0001)
        XCTAssertEqual(state.playback.durationSec, 60, accuracy: 0.0001)
        XCTAssertEqual(state.playback.volume, 0.8, accuracy: 0.0001)
        XCTAssertEqual(state.playback.maxVolumeCap, 0.9, accuracy: 0.0001)
        XCTAssertEqual(state.playback.outputDevice, "LivingRoom")
        XCTAssertEqual(state.settings.roleName, "小白")
        XCTAssertEqual(state.settings.wakeWord, "小白小白")
        XCTAssertFalse(state.settings.continuousConversationEnabled)
        XCTAssertTrue(state.animalGame.active)
        XCTAssertEqual(state.animalGame.phase, "running")
        XCTAssertEqual(state.animalGame.total, 3)
        XCTAssertEqual(state.animalGame.currentIndex, 1)
        XCTAssertEqual(state.animalGame.statusText, "进行中")
        XCTAssertEqual(state.animalGame.animals.map(\.id), ["dog"])
        XCTAssertFalse(state.conversationActive)
        XCTAssertTrue(state.handsFreeWake)
        XCTAssertTrue(h.transport.commands.isEmpty)
    }

    func testInitUnknownStateFallsBackToIdleAndMalformedPayloadIsIgnored() async {
        let h = SessionHarness()
        await h.send("init", "{\"interaction_state\":\"BOGUS\"}")
        XCTAssertEqual(h.store.state.interactionState, .idle)

        await h.send("state_changed", "{\"state\":\"SPEAKING\"}")
        await h.send("init", "{}")
        XCTAssertEqual(h.store.state.interactionState, .speaking)

        await h.send("init", "\"oops\"")
        XCTAssertEqual(h.store.state.interactionState, .speaking)

        await h.send("state_changed", "{\"state\":\"THINKING\"}")
        await h.send("init", "{\"interaction_state\":123}")
        XCTAssertEqual(h.store.state.interactionState, .thinking)
    }

    func testInitConversationActiveTriggersFollowupWhenHandsFreeOff() async {
        let h = SessionHarness()
        await h.turnHandsFreeOff()
        XCTAssertFalse(h.store.state.handsFreeWake)
        h.clearLog()
        h.transport.reset()
        h.toasts.clear()

        await h.send("init", "{\"conversation_active\":true}")

        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertTrue(h.store.state.conversationActive)
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertEqual(h.audio.currentMode, .stream)
    }

    func testStateChangedUpdatesAndKeepsUnknownOrMalformed() async {
        let h = SessionHarness()
        await h.send("state_changed", "{\"state\":\"SPEAKING\"}")
        XCTAssertEqual(h.store.state.interactionState, .speaking)

        await h.send("state_changed", "{\"state\":\"UNKNOWN_FUTURE\"}")
        XCTAssertEqual(h.store.state.interactionState, .speaking)

        await h.send("state_changed", "{}")
        XCTAssertEqual(h.store.state.interactionState, .speaking)

        await h.send("state_changed", "\"oops\"")
        XCTAssertEqual(h.store.state.interactionState, .speaking)

        await h.send("state_changed", "{\"state\":\"RECORDING_CLIP\"}")
        XCTAssertEqual(h.store.state.interactionState, .recordingClip)
    }

    func testPlaybackStateMergesPreservesMissingAndClearsNullTrack() async {
        let h = SessionHarness()
        await h.send("playback_state", #"""
        {"status":"playing","volume":0.8,"output_device":"LivingRoom","current_track":{"id":1,"title":"小星星"}}
        """#)
        XCTAssertEqual(h.store.state.playback.status, "playing")
        XCTAssertEqual(h.store.state.playback.volume, 0.8, accuracy: 0.0001)
        XCTAssertEqual(h.store.state.playback.outputDevice, "LivingRoom")
        XCTAssertEqual(h.store.state.playback.currentTrack?.id, 1)
        XCTAssertEqual(h.store.state.playback.currentTrack?.title, "小星星")

        await h.send("playback_state", "{\"volume\":0.3}")
        XCTAssertEqual(h.store.state.playback.volume, 0.3, accuracy: 0.0001)
        XCTAssertEqual(h.store.state.playback.status, "playing")
        XCTAssertEqual(h.store.state.playback.outputDevice, "LivingRoom")
        XCTAssertEqual(h.store.state.playback.currentTrack?.id, 1)

        await h.send("playback_state", "{\"current_track\":null}")
        XCTAssertNil(h.store.state.playback.currentTrack)
        XCTAssertEqual(h.store.state.playback.status, "playing")

        await h.send("playback_state", "\"bad\"")
        XCTAssertEqual(h.store.state.playback.volume, 0.3, accuracy: 0.0001)
        XCTAssertEqual(h.store.state.playback.status, "playing")
    }

    func testWorkingMemoryReplacesAndIgnoresMalformed() async {
        let h = SessionHarness()
        await h.send("working_memory", #"""
        {"suspended_media":{"title":"x"},"pending_action":null,"recent_turns":[{"text":"hi"}],
         "queued_turns":[],"background_tasks":{"t1":{"id":"t1"}},"notifications":[]}
        """#)
        XCTAssertEqual(h.store.state.workingMemory.suspendedMedia?["title"]?.stringValue, "x")
        XCTAssertEqual(h.store.state.workingMemory.recentTurns.count, 1)
        XCTAssertNotNil(h.store.state.workingMemory.backgroundTasks["t1"])

        await h.send("working_memory", "\"bad\"")
        XCTAssertEqual(h.store.state.workingMemory.suspendedMedia?["title"]?.stringValue, "x")
        XCTAssertEqual(h.store.state.workingMemory.recentTurns.count, 1)
    }

    func testTaskQueuedToast() async {
        let h = SessionHarness()
        await h.send("task_queued", "{\"pending\":3}")
        XCTAssertEqual(h.toasts.items.last?.message, "听到了，前面说完再回答你（排队 3）")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 2.2, accuracy: 0.001)

        h.toasts.clear()
        await h.send("task_queued", "{}")
        XCTAssertEqual(h.toasts.items.last?.message, "听到了，前面说完再回答你（排队 1）")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 2.2, accuracy: 0.001)
    }

    func testMediaSuspendedToastAndWorkingMemory() async {
        let h = SessionHarness()
        await h.send("media_suspended", "{\"current_track\":{\"title\":\"小星星\"},\"status\":\"paused\"}")
        XCTAssertEqual(h.toasts.items.last?.message, "《小星星》已暂停，可说“继续播放刚才的音乐”")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 3.2, accuracy: 0.001)
        XCTAssertEqual(
            h.store.state.workingMemory.suspendedMedia?["current_track"]?["title"]?.stringValue,
            "小星星"
        )

        h.toasts.clear()
        await h.send("media_suspended", "{}")
        XCTAssertEqual(h.toasts.items.last?.message, "音乐已暂停，可说“继续播放刚才的音乐”")
    }

    func testTaskNotificationToast() async {
        let h = SessionHarness()
        await h.send("task_notification", "{\"text\":\"整理完成\"}")
        XCTAssertEqual(h.toasts.items.last?.message, "整理完成")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 4.2, accuracy: 0.001)

        h.toasts.clear()
        await h.send("task_notification", "{}")
        XCTAssertEqual(h.toasts.items.last?.message, "后台任务完成")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 4.2, accuracy: 0.001)
    }

    func testBackgroundTaskUpdatesWorkingMemory() async {
        let h = SessionHarness()
        await h.send("background_task", "{\"id\":\"job-1\",\"status\":\"running\"}")
        XCTAssertEqual(
            h.store.state.workingMemory.backgroundTasks["job-1"]?["status"]?.stringValue,
            "running"
        )

        await h.send("background_task", "{\"status\":\"no-id\"}")
        XCTAssertEqual(Array(h.store.state.workingMemory.backgroundTasks.keys), ["job-1"])

        await h.send("background_task", "\"bad\"")
        XCTAssertEqual(Array(h.store.state.workingMemory.backgroundTasks.keys), ["job-1"])
    }

    func testSettingsUpdatedMergesPartialFields() async {
        let h = SessionHarness()
        await h.send("settings_updated", #"""
        {"settings":{"role_name":"小白","continuous_conversation_enabled":false,"max_volume_cap":0.9}}
        """#)
        XCTAssertEqual(h.store.state.settings.roleName, "小白")
        XCTAssertEqual(h.store.state.settings.wakeWord, "白猫白猫")
        XCTAssertFalse(h.store.state.settings.continuousConversationEnabled)
        XCTAssertEqual(h.store.state.settings.maxVolumeCap, 0.9, accuracy: 0.0001)
        XCTAssertEqual(h.store.state.settings.raw["role_name"]?.stringValue, "小白")

        await h.send("settings_updated", "\"bad\"")
        await h.send("settings_updated", "{}")
        XCTAssertEqual(h.store.state.settings.roleName, "小白")
        XCTAssertFalse(h.store.state.settings.continuousConversationEnabled)
    }

    func testConversationStateTimeoutToastAndMalformedIgnored() async {
        let h = SessionHarness()
        await h.send("init", "{\"conversation_active\":true}")
        await h.send("conversation_state", "{\"active\":false,\"reason\":\"timeout\"}")
        XCTAssertFalse(h.store.state.conversationActive)
        XCTAssertEqual(h.toasts.items.last?.message, "对话已休眠，可再次唤醒")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 2.6, accuracy: 0.001)

        h.toasts.clear()
        await h.send("conversation_state", "{\"active\":\"yes\"}")
        await h.send("conversation_state", "\"bad\"")
        XCTAssertTrue(h.toasts.messages.isEmpty)
    }

    func testConversationStateDismissedUpdatesSettingsAndRefreshesSnapshot() async {
        let h = SessionHarness()
        await h.send("settings_updated", "{\"settings\":{\"wake_word\":\"小白小白\"}}")
        h.api.settingsResult = SettingsDTO(
            roleName: "小白",
            wakeWord: "小白小白",
            continuousConversationEnabled: false
        )

        await h.send("conversation_state", "{\"active\":false,\"reason\":\"dismissed\"}")

        XCTAssertFalse(h.store.state.settings.continuousConversationEnabled)
        XCTAssertEqual(h.toasts.items.last?.message, "已关闭连续对话，等待唤醒“小白小白”")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 3.0, accuracy: 0.001)

        await waitUntil { h.api.fetchSettingsCallCount == 1 }
        await waitUntil { h.store.state.settings.roleName == "小白" }
        XCTAssertFalse(h.store.state.settings.continuousConversationEnabled)
        XCTAssertEqual(h.store.state.settings.wakeWord, "小白小白")
    }

    func testConversationStateDismissedKeepsLocalSettingsWhenSnapshotFails() async {
        let h = SessionHarness()
        h.api.settingsError = TestLocalizedError(message: "网络失败")
        await h.send("conversation_state", "{\"active\":false,\"reason\":\"dismissed\"}")
        XCTAssertFalse(h.store.state.settings.continuousConversationEnabled)
        await waitUntil { h.api.fetchSettingsCallCount == 1 }
        XCTAssertFalse(h.store.state.settings.continuousConversationEnabled)
        XCTAssertEqual(h.toasts.items.count, 1)
    }

    func testConversationStateActiveTriggersFollowupStream() async {
        let h = SessionHarness()
        await h.turnHandsFreeOff()
        h.clearLog()
        h.transport.reset()

        await h.send("conversation_state", "{\"active\":true}")

        XCTAssertTrue(h.store.state.conversationActive)
        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertFalse(h.store.state.streamStarting)
    }

    func testConversationStateActiveNoopWhenHandsFreeAlreadyOn() async {
        let h = SessionHarness()
        await h.send("conversation_state", "{\"active\":true}")
        XCTAssertTrue(h.store.state.conversationActive)
        XCTAssertTrue(h.log.entries.isEmpty)
    }

    func testConversationStateEndedStopsLoneFollowupStream() async {
        let h = SessionHarness()
        await h.turnHandsFreeOff()
        h.audio.isActive = true
        h.audio.currentMode = .stream

        await h.send("conversation_state", "{\"active\":false,\"reason\":\"idle\"}")

        XCTAssertFalse(h.store.state.conversationActive)
        XCTAssertEqual(h.log.entries, ["audio.stop", "cmd:stream_mode_stop"])
        XCTAssertNil(h.audio.currentMode)
        XCTAssertFalse(h.store.state.streamModeActive)
        XCTAssertTrue(h.toasts.messages.isEmpty)
    }

    func testWakeDetectedOnlyToastsAndIncrementsTokenWithoutStoppingStream() async {
        let h = SessionHarness()
        await h.store.startDefaultHandsFree()
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        h.clearLog()
        h.transport.reset()
        h.toasts.clear()
        let stopCountBefore = h.audio.stopCount

        await h.send("wake_detected", "{\"keyword\":\"小白小白\"}")

        XCTAssertEqual(h.store.state.wakeAnimationToken, 1)
        XCTAssertEqual(h.toasts.items.last?.message, "✨ 已唤醒「小白小白」，请说话...")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 2.4, accuracy: 0.001)
        XCTAssertEqual(h.audio.stopCount, stopCountBefore)
        XCTAssertTrue(h.log.entries.isEmpty)
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        XCTAssertTrue(h.store.state.streamModeActive)

        let frame = Data([0x01, 0x00, 0xff, 0x7f])
        h.audio.onPCM?(frame)
        XCTAssertEqual(h.transport.binaryFrames, [frame])

        await h.send("settings_updated", "{\"settings\":{\"wake_word\":\"白猫猫\"}}")
        await h.send("wake_detected", "{}")
        XCTAssertEqual(h.store.state.wakeAnimationToken, 2)
        XCTAssertEqual(h.toasts.items.last?.message, "✨ 已唤醒「白猫猫」，请说话...")

        await h.send("wake_detected", "{\"keyword\":\"叮当\"}")
        XCTAssertEqual(h.store.state.wakeAnimationToken, 3)
        XCTAssertEqual(h.toasts.items.last?.message, "✨ 已唤醒「叮当」，请说话...")
        XCTAssertEqual(h.audio.stopCount, stopCountBefore)
    }

    func testAsrTranscriptAndBaimaoReplyAndSystemError() async {
        let h = SessionHarness()
        await h.send("asr_transcript", "{\"text\":\"播放小星星\"}")
        XCTAssertEqual(h.store.state.lastTranscript, "播放小星星")
        await h.send("asr_transcript", "{\"text\":123}")
        await h.send("asr_transcript", "\"bad\"")
        XCTAssertEqual(h.store.state.lastTranscript, "播放小星星")

        await h.send("system_error", "{\"message\":\"TTS 服务不可达\"}")
        XCTAssertEqual(h.store.state.lastError, "TTS 服务不可达")
        XCTAssertEqual(h.toasts.items.last?.message, "TTS 服务不可达")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 6.0, accuracy: 0.001)

        await h.send("baimao_reply", "{\"text\":\"好的\"}")
        XCTAssertEqual(h.store.state.lastReply, "好的")
        XCTAssertNil(h.store.state.lastError)

        await h.send("baimao_reply", "{\"text\":123}")
        XCTAssertEqual(h.store.state.lastReply, "好的")

        h.toasts.clear()
        await h.send("system_error", "{}")
        XCTAssertEqual(h.store.state.lastError, "系统处理遇到异常，请检查服务状态")
        XCTAssertEqual(h.toasts.items.last?.message, "系统处理遇到异常，请检查服务状态")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 6.0, accuracy: 0.001)
    }

    func testMomentCapturedAndListenRecordedToasts() async {
        let h = SessionHarness()
        await h.send("moment_captured", "{\"track_title\":\"童谣\"}")
        XCTAssertEqual(h.toasts.items.last?.message, "已留存宝宝原声：童谣")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 2.6, accuracy: 0.001)

        await h.send("moment_captured", "{\"transcript\":\"宝宝说你好\"}")
        XCTAssertEqual(h.toasts.items.last?.message, "已留存宝宝原声：宝宝说你好")

        await h.send("moment_captured", "{}")
        XCTAssertEqual(h.toasts.items.last?.message, "已留存宝宝原声：成长片段")

        await h.send("listen_recorded", "{\"title\":\"小星星\"}")
        XCTAssertEqual(h.toasts.items.last?.message, "磨耳朵 +1：《小星星》")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 2.6, accuracy: 0.001)

        await h.send("listen_recorded", "\"bad\"")
        XCTAssertEqual(h.toasts.items.last?.message, "磨耳朵 +1：《》")
    }

    func testStreamModeUpdatesActive() async {
        let h = SessionHarness()
        await h.send("stream_mode", "{\"active\":true}")
        XCTAssertTrue(h.store.state.streamModeActive)
        await h.send("stream_mode", "{\"active\":false}")
        XCTAssertFalse(h.store.state.streamModeActive)
        await h.send("stream_mode", "{\"active\":true}")
        await h.send("stream_mode", "{\"active\":\"yes\"}")
        XCTAssertTrue(h.store.state.streamModeActive)
    }

    func testKnownPassiveEventsAreAcceptedSafely() async {
        let h = SessionHarness()
        await h.send("animal_game_state", #"{"active":true,"phase":"playing","total":2,"current_index":0,"status_text":"进行中","animals":[]}"#)
        XCTAssertTrue(h.store.state.animalGame.active)
        XCTAssertEqual(h.store.state.animalGame.phase, "playing")

        await h.send("playback_state", "{\"volume\":0.4,\"duck\":1.0}")
        await h.send("media_ducked", "{\"duck\":0.35,\"status\":\"speaking\"}")
        XCTAssertEqual(h.store.state.playback.duck ?? 0, 0.35, accuracy: 0.0001)

        let before = h.store.state
        for event in ["command_result", "pong", "queue_cleared", "echo_filtered", "stream_stopped", "reminders_delivered"] {
            await h.send(event, "{\"status\":\"ok\"}")
        }
        XCTAssertEqual(h.store.state, before)
    }

    func testEventHandlersReceiveRawMessageAfterStateAppliedAndCanBeRemoved() async {
        let h = SessionHarness()
        var received: [(String, InteractionState)] = []
        let id = h.store.addEventHandler { message, state in
            received.append((message.event, state.interactionState))
        }

        await h.send("state_changed", "{\"state\":\"THINKING\"}")
        await h.send("some_future_event", "{\"x\":1}")
        await h.send("init", "\"bad\"")

        XCTAssertEqual(received.map(\.0), ["state_changed", "some_future_event", "init"])
        XCTAssertEqual(received[0].1, .thinking)
        XCTAssertEqual(received[1].1, .thinking)
        XCTAssertEqual(received[2].1, .thinking)

        h.store.removeEventHandler(id)
        await h.send("state_changed", "{\"state\":\"IDLE\"}")
        XCTAssertEqual(received.count, 3)
    }

    func testTransportEventStreamDeliversMessagesAfterConnect() async {
        let h = SessionHarness()
        h.store.connect()
        XCTAssertEqual(h.transport.connectedURLs.count, 1)

        h.transport.emit(event: "asr_transcript", json: "{\"text\":\"来自流\"}")
        await waitUntil { h.store.state.lastTranscript == "来自流" }
        XCTAssertEqual(h.store.state.lastTranscript, "来自流")
        XCTAssertEqual(h.store.state.interactionState, .idle)
    }

    func testAudioCallbacksForwardPCMAndLevelSynchronouslyOnMainThread() async {
        let h = SessionHarness()
        let frame = Data([0x02, 0x00, 0xfd, 0xff])
        h.audio.onPCM?(frame)
        XCTAssertEqual(h.transport.binaryFrames, [frame])

        h.audio.onLevel?(0.75)
        XCTAssertEqual(h.store.state.audioLevel, 0.75, accuracy: 0.0001)
    }

    func testInterruptionBeganStopsStreamAndEndedRestoresWhenHandsFree() async {
        let h = SessionHarness()
        await h.send("init", "{\"conversation_active\":true}")
        await h.store.startDefaultHandsFree()
        h.clearLog()
        h.transport.reset()
        h.toasts.clear()

        h.audio.onInterruptionBegan?()
        await waitUntil { !h.audio.isActive }
        XCTAssertFalse(h.store.state.conversationActive)
        XCTAssertFalse(h.store.state.streamModeActive)
        XCTAssertEqual(h.log.entries, ["audio.stop", "cmd:stream_mode_stop"])
        XCTAssertTrue(h.store.state.handsFreeWake)

        h.clearLog()
        h.transport.reset()
        h.audio.onInterruptionEnded?()
        await waitUntil { h.audio.isActive && h.audio.currentMode == .stream }
        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertTrue(h.store.state.streamModeActive)
    }

    func testInterruptionEndedDoesNothingWhenHandsFreeOff() async {
        let h = SessionHarness()
        await h.turnHandsFreeOff()
        h.clearLog()
        h.transport.reset()

        h.audio.onInterruptionEnded?()
        await Task.yield()
        await Task.yield()
        try? await Task.sleep(nanoseconds: 20_000_000)

        XCTAssertTrue(h.log.entries.isEmpty)
        XCTAssertFalse(h.store.state.handsFreeWake)
    }

    func testAppDidEnterBackgroundStopsStreamAndBecomeActiveRestores() async {
        let h = SessionHarness()
        await h.store.handleConnectionChange(true)
        await h.send("init", "{\"conversation_active\":true}")
        XCTAssertTrue(h.audio.isActive)
        h.clearLog()
        h.transport.reset()

        await h.store.appDidEnterBackground()
        XCTAssertFalse(h.store.state.conversationActive)
        XCTAssertEqual(h.store.state.audioLevel, 0, accuracy: 0.0001)
        XCTAssertFalse(h.audio.isActive)
        XCTAssertFalse(h.store.state.streamModeActive)
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertEqual(h.log.entries, ["audio.stop", "cmd:stream_mode_stop"])

        h.clearLog()
        h.transport.reset()
        await h.store.appDidBecomeActive()
        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        XCTAssertTrue(h.store.state.streamModeActive)
        XCTAssertTrue(h.store.state.handsFreeWake)
    }

    func testAppDidBecomeActiveBeforeConnectionDoesNotStartCapture() async {
        let h = SessionHarness()
        h.transport.connectionState = .disconnected
        h.store.connect()
        h.clearLog()
        h.transport.reset()

        await h.store.appDidBecomeActive()

        XCTAssertFalse(h.audio.isActive)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertTrue(h.log.entries.isEmpty)
        XCTAssertTrue(h.transport.commands.isEmpty)
    }

    func testAppDidEnterBackgroundWithoutStreamStillClosesConversation() async {
        let h = SessionHarness()
        await h.send("init", "{\"conversation_active\":true}")
        h.clearLog()
        h.transport.reset()

        await h.store.appDidEnterBackground()
        XCTAssertFalse(h.store.state.conversationActive)
        XCTAssertTrue(h.log.entries.isEmpty)
        XCTAssertTrue(h.store.state.handsFreeWake)
    }
}
