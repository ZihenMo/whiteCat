import XCTest
@testable import BaiMaoCore

private struct PlainTestError: Error {}

@MainActor
final class SessionStoreActionTests: XCTestCase {
    func testStartDefaultHandsFreeSendsCommandThenStartsStream() async {
        let h = SessionHarness()
        await h.store.startDefaultHandsFree()

        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertEqual(h.audio.startedModes, [.stream])
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertTrue(h.store.state.streamModeActive)
        XCTAssertFalse(h.store.state.streamStarting)
    }

    func testStartDefaultHandsFreeFailureRollsBackFlagsAndToastsLocalizedError() async {
        let h = SessionHarness()
        h.audio.startError = TestLocalizedError(message: "麦克风权限未授权，请到系统设置开启白猫的麦克风权限")

        await h.store.startDefaultHandsFree()

        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertFalse(h.store.state.handsFreeWake)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertFalse(h.store.state.streamModeActive)
        XCTAssertFalse(h.audio.isActive)
        XCTAssertEqual(h.toasts.items.last?.message, "麦克风权限未授权，请到系统设置开启白猫的麦克风权限")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 4.2, accuracy: 0.001)
    }

    func testStartDefaultHandsFreeFailureFallsBackForPlainError() async {
        let h = SessionHarness()
        h.audio.startError = PlainTestError()

        await h.store.startDefaultHandsFree()

        XCTAssertFalse(h.store.state.handsFreeWake)
        XCTAssertEqual(
            h.toasts.items.last?.message,
            "请按住首页按钮说话以授权麦克风，松开会自动进入免提模式"
        )
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 4.2, accuracy: 0.001)
    }

    func testStartDefaultHandsFreeGuardsConnectingDockPttAndExistingStream() async {
        let connecting = SessionHarness()
        connecting.store.connect()
        connecting.clearLog()
        connecting.transport.reset()
        await connecting.store.startDefaultHandsFree()
        XCTAssertTrue(connecting.log.entries.isEmpty)

        let activeStream = SessionHarness()
        await activeStream.store.startDefaultHandsFree()
        activeStream.clearLog()
        activeStream.transport.reset()
        await activeStream.store.startDefaultHandsFree()
        XCTAssertTrue(activeStream.log.entries.isEmpty)

        let dock = SessionHarness()
        await dock.store.enterDockMode()
        dock.clearLog()
        dock.transport.reset()
        await dock.store.startDefaultHandsFree()
        XCTAssertTrue(dock.log.entries.isEmpty)

        let ptt = SessionHarness()
        await ptt.store.orbPressBegan()
        ptt.clearLog()
        ptt.transport.reset()
        await ptt.store.startDefaultHandsFree()
        XCTAssertTrue(ptt.log.entries.isEmpty)
    }

    func testEnsureFollowupStreamReturnsEarlyWithoutConversationOrWithHandsFree() async {
        let handsFreeOn = SessionHarness()
        await handsFreeOn.store.ensureFollowupStream()
        XCTAssertTrue(handsFreeOn.log.entries.isEmpty)

        let noConversation = SessionHarness()
        await noConversation.turnHandsFreeOff()
        noConversation.clearLog()
        noConversation.transport.reset()
        await noConversation.store.ensureFollowupStream()
        XCTAssertTrue(noConversation.log.entries.isEmpty)
    }

    func testEnsureFollowupStreamFailureSetsConversationAndHandsFreeFalse() async {
        let h = SessionHarness()
        await h.turnHandsFreeOff()
        h.clearLog()
        h.transport.reset()
        h.toasts.clear()
        h.audio.startError = PlainTestError()

        await h.send("conversation_state", "{\"active\":true}")

        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertFalse(h.store.state.conversationActive)
        XCTAssertFalse(h.store.state.handsFreeWake)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertFalse(h.store.state.streamModeActive)
        XCTAssertEqual(h.toasts.items.last?.message, "无法继续监听，请重新点按说话")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 3.8, accuracy: 0.001)
    }

    func testOrbPressBeganStopsOldStreamThenStartsPtt() async {
        let h = SessionHarness()
        await h.send("init", "{\"conversation_active\":true}")
        await h.store.startDefaultHandsFree()
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        h.clearLog()
        h.transport.reset()

        await h.store.orbPressBegan()

        XCTAssertEqual(
            h.log.entries,
            ["audio.stop", "cmd:stream_mode_stop", "cmd:ptt_start", "audio.start:ptt"]
        )
        XCTAssertTrue(h.store.state.pttHolding)
        XCTAssertFalse(h.store.state.handsFreeWake)
        XCTAssertFalse(h.store.state.conversationActive)
        XCTAssertFalse(h.store.state.streamModeActive)
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .ptt)
    }

    func testOrbPressBeganWithoutStreamStartsPttAndSecondPressIsIgnored() async {
        let h = SessionHarness()
        await h.store.orbPressBegan()
        XCTAssertEqual(h.log.entries, ["cmd:ptt_start", "audio.start:ptt"])
        XCTAssertTrue(h.store.state.pttHolding)

        h.clearLog()
        h.transport.reset()
        await h.store.orbPressBegan()
        XCTAssertTrue(h.log.entries.isEmpty)
        XCTAssertEqual(h.audio.currentMode, .ptt)
    }

    func testOrbPressBeganFailureRollsBackAndToasts() async {
        let h = SessionHarness()
        h.audio.startError = TestLocalizedError(message: "当前设备无法使用麦克风")

        await h.store.orbPressBegan()

        XCTAssertEqual(h.log.entries, ["cmd:ptt_start", "audio.start:ptt"])
        XCTAssertFalse(h.store.state.pttHolding)
        XCTAssertFalse(h.store.state.handsFreeWake)
        XCTAssertFalse(h.audio.isActive)
        XCTAssertEqual(h.toasts.items.last?.message, "当前设备无法使用麦克风")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 4.0, accuracy: 0.001)
    }

    func testOrbPressEndedSendsPttStopThenReturnsToStream() async {
        let h = SessionHarness()
        await h.store.orbPressBegan()
        XCTAssertEqual(h.audio.currentMode, .ptt)
        h.clearLog()
        h.transport.reset()

        await h.store.orbPressEnded()

        XCTAssertEqual(
            h.log.entries,
            ["audio.stop", "cmd:ptt_stop", "cmd:stream_mode_start", "audio.start:stream"]
        )
        XCTAssertFalse(h.store.state.pttHolding)
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertTrue(h.store.state.streamModeActive)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
    }

    func testOrbPressEndedFailureRollsBackWithoutFollowingStreamStop() async {
        let h = SessionHarness()
        await h.store.orbPressBegan()
        h.clearLog()
        h.transport.reset()
        h.toasts.clear()
        h.audio.startError = PlainTestError()

        await h.store.orbPressEnded()

        XCTAssertEqual(
            h.log.entries,
            ["audio.stop", "cmd:ptt_stop", "cmd:stream_mode_start", "audio.start:stream"]
        )
        XCTAssertFalse(h.store.state.pttHolding)
        XCTAssertFalse(h.store.state.handsFreeWake)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertFalse(h.store.state.streamModeActive)
        XCTAssertFalse(h.audio.isActive)
        XCTAssertEqual(h.toasts.items.last?.message, "无法继续免提监听，请重新点按说话")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 3.6, accuracy: 0.001)
    }

    func testOrbPressEndedWithoutHoldDoesNothing() async {
        let h = SessionHarness()
        await h.store.orbPressEnded()
        XCTAssertTrue(h.log.entries.isEmpty)
        XCTAssertFalse(h.store.state.pttHolding)
        XCTAssertTrue(h.store.state.handsFreeWake)
    }

    func testToggleInterruptSuccessUpdatesStateAndToasts() async {
        let h = SessionHarness()
        await h.send("state_changed", "{\"state\":\"SPEAKING\"}")
        h.api.interruptResult = PlaybackControlResult(
            interactionState: "IDLE",
            playback: PlaybackSnapshot(status: "idle", volume: 0.4, outputDevice: "Speaker")
        )

        await h.store.toggleInterrupt()

        XCTAssertEqual(h.api.interruptPlaybackCallCount, 1)
        XCTAssertEqual(h.store.state.interactionState, .idle)
        XCTAssertEqual(h.store.state.playback.status, "idle")
        XCTAssertEqual(h.store.state.playback.volume, 0.4, accuracy: 0.0001)
        XCTAssertEqual(h.store.state.playback.outputDevice, "Speaker")
        XCTAssertEqual(h.toasts.items.last?.message, "已停止")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 1.6, accuracy: 0.001)
    }

    func testToggleInterruptFailureToastsLocalizedAndFallback() async {
        let localized = SessionHarness()
        localized.api.interruptError = TestLocalizedError(message: "停止接口失败")
        await localized.store.toggleInterrupt()
        XCTAssertEqual(localized.api.interruptPlaybackCallCount, 1)
        XCTAssertEqual(localized.toasts.items.last?.message, "停止接口失败")
        XCTAssertEqual(localized.toasts.items.last?.duration ?? 0, 3.0, accuracy: 0.001)

        let plain = SessionHarness()
        plain.api.interruptError = PlainTestError()
        await plain.store.toggleInterrupt()
        XCTAssertEqual(plain.toasts.items.last?.message, "停止失败")
        XCTAssertEqual(plain.toasts.items.last?.duration ?? 0, 3.0, accuracy: 0.001)
    }

    func testWithListeningPendingIncrementsAndRestoresOnSuccessAndThrow() async throws {
        let h = SessionHarness()
        XCTAssertEqual(h.store.state.effectiveState, .idle)

        let value: Int = try await h.store.withListeningPending {
            XCTAssertEqual(h.store.state.pendingListening, 1)
            XCTAssertEqual(h.store.state.effectiveState, .thinking)
            XCTAssertTrue(h.store.state.isStoppable)
            return 42
        }
        XCTAssertEqual(value, 42)
        XCTAssertEqual(h.store.state.pendingListening, 0)
        XCTAssertEqual(h.store.state.effectiveState, .idle)

        struct OpFailure: Error {}
        do {
            try await h.store.withListeningPending {
                XCTAssertEqual(h.store.state.pendingListening, 1)
                throw OpFailure()
            }
            XCTFail("应当抛出错误")
        } catch is OpFailure {
            // expected
        }
        XCTAssertEqual(h.store.state.pendingListening, 0)
        XCTAssertEqual(h.store.state.effectiveState, .idle)
    }

    func testEnterDockModeStartsStreamWhenHandsFreeOffAndIsIdempotent() async {
        let h = SessionHarness()
        await h.turnHandsFreeOff()
        XCTAssertFalse(h.store.state.handsFreeWake)

        await h.store.enterDockMode()

        XCTAssertTrue(h.store.state.isDockActive)
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])

        h.clearLog()
        h.transport.reset()
        await h.store.enterDockMode()
        XCTAssertTrue(h.store.state.isDockActive)
        XCTAssertTrue(h.log.entries.isEmpty)
    }

    func testEnterDockModeFailureDoesNotActivateAndToastsFallback() async {
        let h = SessionHarness()
        await h.turnHandsFreeOff()
        h.audio.startError = PlainTestError()

        await h.store.enterDockMode()

        XCTAssertFalse(h.store.state.isDockActive)
        XCTAssertFalse(h.store.state.handsFreeWake)
        XCTAssertFalse(h.audio.isActive)
        XCTAssertEqual(h.toasts.items.last?.message, "无法启动常驻收音")
        XCTAssertEqual(h.toasts.items.last?.duration ?? 0, 4.0, accuracy: 0.001)
    }

    func testExitDockModeRestoresStreamWhenAudioInactive() async {
        let h = SessionHarness()
        await h.store.enterDockMode()
        XCTAssertTrue(h.store.state.isDockActive)
        await h.audio.stop()
        h.clearLog()
        h.transport.reset()
        h.toasts.clear()

        await h.store.exitDockMode()

        XCTAssertFalse(h.store.state.isDockActive)
        XCTAssertEqual(h.toasts.messages.last, "已退出纯黑底座收音模式")
        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
    }

    func testExitDockModeDoesNotRestartWhenAudioStillActive() async {
        let h = SessionHarness()
        await h.store.enterDockMode()
        h.clearLog()
        h.transport.reset()

        await h.store.exitDockMode()

        XCTAssertFalse(h.store.state.isDockActive)
        XCTAssertTrue(h.log.entries.isEmpty)
        XCTAssertTrue(h.audio.isActive)
    }

    func testConnectDisconnectReconnectSemantics() async {
        let h = SessionHarness(baseURLString: "http://first.local:8686")
        h.store.connect()

        XCTAssertEqual(h.transport.connectedURLs, [URL(string: "http://first.local:8686")!])
        XCTAssertEqual(h.store.state.connectionState, .connecting)
        XCTAssertFalse(h.store.state.wsOnline)

        h.transport.fireConnection(true)
        XCTAssertEqual(h.store.state.connectionState, .connected)
        XCTAssertTrue(h.store.state.wsOnline)
        await waitUntil { h.audio.isActive && h.audio.currentMode == .stream }
        XCTAssertEqual(
            h.log.entries,
            ["connect:http://first.local:8686", "cmd:stream_mode_start", "audio.start:stream"]
        )

        h.urlBox.url = URL(string: "http://second.local:8686")!
        h.clearLog()
        h.transport.reset()
        h.store.reconnect()
        XCTAssertEqual(h.transport.disconnectCount, 1)
        XCTAssertEqual(h.transport.connectedURLs.last, URL(string: "http://second.local:8686")!)
        XCTAssertEqual(h.store.state.connectionState, .connecting)
        XCTAssertFalse(h.store.state.wsOnline)
        XCTAssertFalse(h.store.state.conversationActive)
        XCTAssertEqual(
            h.log.entries,
            ["disconnect", "connect:http://second.local:8686"]
        )

        h.clearLog()
        h.transport.fireConnection(true)
        await waitUntil { h.log.entries.contains("cmd:stream_mode_start") }
        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start"])
        XCTAssertTrue(h.store.state.wsOnline)
        XCTAssertTrue(h.store.state.handsFreeWake)

        h.clearLog()
        h.transport.reset()
        h.store.disconnect()
        await waitUntil { h.transport.disconnectCount == 2 }
        XCTAssertFalse(h.store.state.wsOnline)
        XCTAssertEqual(h.store.state.connectionState, .disconnected)
        XCTAssertFalse(h.audio.isActive)
        XCTAssertTrue(h.log.entries.contains("audio.stop"))
        XCTAssertTrue(h.transport.commands.contains(.streamModeStop))
        XCTAssertFalse(h.store.state.streamModeActive)
        let stopIndex = h.log.entries.firstIndex(of: "cmd:stream_mode_stop")
        let disconnectIndex = h.log.entries.firstIndex(of: "disconnect")
        XCTAssertNotNil(stopIndex)
        XCTAssertNotNil(disconnectIndex)
        if let stopIndex, let disconnectIndex {
            XCTAssertLessThan(stopIndex, disconnectIndex)
        }
    }

    func testConnectionOfflineStopsLoneFollowupStream() async {
        let h = SessionHarness()
        await h.turnHandsFreeOff()
        h.audio.isActive = true
        h.audio.currentMode = .stream
        h.clearLog()
        h.transport.reset()

        await h.store.handleConnectionChange(false)

        XCTAssertFalse(h.store.state.wsOnline)
        XCTAssertFalse(h.store.state.conversationActive)
        XCTAssertEqual(h.log.entries, ["audio.stop", "cmd:stream_mode_stop"])
        XCTAssertFalse(h.audio.isActive)
    }

    func testConnectionOfflineKeepsDefaultHandsFreeStream() async {
        let h = SessionHarness()
        await h.store.startDefaultHandsFree()
        h.clearLog()
        h.transport.reset()

        await h.store.handleConnectionChange(false)

        XCTAssertFalse(h.store.state.wsOnline)
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        XCTAssertTrue(h.log.entries.isEmpty)
    }

    func testConnectionOnlineRestoresDefaultHandsFreeAndResendsCommandWhenStreamActive() async {
        let h = SessionHarness()
        await h.store.handleConnectionChange(true)
        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        XCTAssertTrue(h.store.state.wsOnline)

        h.clearLog()
        h.transport.reset()
        await h.store.handleConnectionChange(true)
        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start"])
        XCTAssertTrue(h.store.state.streamModeActive)
    }

    func testConnectionOnlineSkipsWhenDockActiveOrHandsFreeOff() async {
        let dock = SessionHarness()
        await dock.store.enterDockMode()
        await dock.audio.stop()
        dock.clearLog()
        dock.transport.reset()
        await dock.store.handleConnectionChange(true)
        XCTAssertTrue(dock.log.entries.isEmpty)
        XCTAssertTrue(dock.store.state.isDockActive)

        let off = SessionHarness()
        await off.turnHandsFreeOff()
        off.clearLog()
        off.transport.reset()
        await off.store.handleConnectionChange(true)
        XCTAssertTrue(off.log.entries.isEmpty)
    }

    func testColdStartBecomeActiveBeforeConnectionDefersToConnectionOnline() async {
        let h = SessionHarness()
        h.transport.connectionState = .disconnected
        h.store.connect()
        h.clearLog()
        h.transport.reset()

        await h.store.appDidBecomeActive()
        XCTAssertFalse(h.audio.isActive)
        XCTAssertTrue(h.transport.commands.isEmpty)

        h.transport.fireConnection(true)
        await waitUntil { h.audio.isActive && h.audio.currentMode == .stream }

        XCTAssertEqual(h.transport.commands.filter { $0.type == "stream_mode_start" }.count, 1)
        XCTAssertEqual(h.log.entries, ["cmd:stream_mode_start", "audio.start:stream"])
        XCTAssertTrue(h.store.state.wsOnline)
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertTrue(h.store.state.streamModeActive)
        XCTAssertFalse(h.store.state.streamStarting)
    }

    func testStreamStartCommandDroppedWhileDisconnectedIsResentAfterAudioStarts() async {
        let h = SessionHarness()
        h.store.connect()
        h.transport.fireConnection(false)
        h.clearLog()
        h.transport.reset()
        h.audio.startDelayNanoseconds = 60_000_000
        let startTask = Task { await h.store.startDefaultHandsFree() }
        await waitUntil { h.store.state.streamStarting }
        XCTAssertTrue(h.transport.commands.isEmpty)

        h.transport.fireConnection(true)
        await startTask.value
        await waitUntil { h.audio.isActive && h.audio.currentMode == .stream }

        XCTAssertEqual(h.transport.commands.filter { $0.type == "stream_mode_start" }.count, 1)
        XCTAssertTrue(h.store.state.wsOnline)
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertTrue(h.store.state.streamModeActive)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertEqual(h.audio.currentMode, .stream)
    }

    func testConnectionOnlineResendsStreamStartWhileAudioAlreadyStreaming() async {
        let h = SessionHarness()
        h.store.connect()
        h.transport.fireConnection(true)
        await waitUntil { h.audio.isActive && h.audio.currentMode == .stream }
        h.transport.connectionState = .disconnected
        h.clearLog()
        h.transport.reset()

        h.transport.fireConnection(true)
        await waitUntil { h.transport.commands.contains(.streamModeStart) }

        XCTAssertEqual(h.transport.commands.filter { $0.type == "stream_mode_start" }.count, 1)
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        XCTAssertTrue(h.store.state.streamModeActive)
    }

    func testStartupHandsFreeFailureAllowsRetryAfterReconnect() async {
        let h = SessionHarness()
        h.audio.startError = TestLocalizedError(message: "麦克风权限未授权")
        await h.store.handleConnectionChange(true)
        XCTAssertFalse(h.store.state.handsFreeWake)
        XCTAssertFalse(h.audio.isActive)
        XCTAssertFalse(h.store.state.streamStarting)

        h.audio.startError = nil
        h.clearLog()
        h.transport.reset()
        h.toasts.clear()
        await h.store.handleConnectionChange(false)
        await h.store.handleConnectionChange(true)

        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertTrue(h.audio.isActive)
        XCTAssertEqual(h.audio.currentMode, .stream)
        XCTAssertTrue(h.store.state.streamModeActive)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertEqual(h.transport.commands.filter { $0.type == "stream_mode_start" }.count, 1)
        XCTAssertTrue(h.log.entries.contains("audio.start:stream"))
    }

    func testStreamStartSentThenReconnectDuringAudioStartResendsAfterAudioStarts() async {
        let h = SessionHarness()
        h.store.connect()
        h.transport.connectionState = .connected
        await h.store.handleConnectionChange(false)
        h.audio.startDelayNanoseconds = 120_000_000
        let startTask = Task { await h.store.startDefaultHandsFree() }
        await waitUntil {
            h.store.state.streamStarting && h.transport.commands.contains(.streamModeStart)
        }
        XCTAssertEqual(h.transport.commands.filter { $0.type == "stream_mode_start" }.count, 1)

        h.transport.reset()
        h.transport.fireConnection(false)
        h.transport.fireConnection(true)
        await startTask.value
        await waitUntil { h.audio.isActive && h.audio.currentMode == .stream }

        XCTAssertEqual(h.transport.commands.filter { $0.type == "stream_mode_start" }.count, 1)
        XCTAssertTrue(h.store.state.wsOnline)
        XCTAssertEqual(h.store.state.connectionState, .connected)
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertTrue(h.store.state.streamModeActive)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertEqual(h.audio.currentMode, .stream)
    }

    func testOrbPressEndedStreamStartSentThenReconnectDuringAudioStartResendsAfterAudioStarts() async {
        let h = SessionHarness()
        h.store.connect()
        h.transport.connectionState = .connected
        await h.store.handleConnectionChange(false)
        await h.store.orbPressBegan()
        XCTAssertEqual(h.audio.currentMode, .ptt)

        h.audio.startDelayNanoseconds = 120_000_000
        h.transport.reset()
        let endTask = Task { await h.store.orbPressEnded() }
        await waitUntil {
            h.store.state.streamStarting && h.transport.commands.contains(.streamModeStart)
        }
        XCTAssertEqual(h.transport.commands.filter { $0.type == "stream_mode_start" }.count, 1)

        h.transport.reset()
        h.transport.fireConnection(false)
        h.transport.fireConnection(true)
        await endTask.value
        await waitUntil { h.audio.isActive && h.audio.currentMode == .stream }

        XCTAssertEqual(h.transport.commands.filter { $0.type == "stream_mode_start" }.count, 1)
        XCTAssertTrue(h.store.state.wsOnline)
        XCTAssertEqual(h.store.state.connectionState, .connected)
        XCTAssertTrue(h.store.state.handsFreeWake)
        XCTAssertTrue(h.store.state.streamModeActive)
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertFalse(h.store.state.pttHolding)
        XCTAssertEqual(h.audio.currentMode, .stream)
    }

    func testAppDidEnterBackgroundInvalidatesInFlightStreamStart() async {
        let h = SessionHarness()
        h.store.connect()
        h.transport.connectionState = .connected
        await h.store.handleConnectionChange(false)
        h.audio.startDelayNanoseconds = 80_000_000
        let startTask = Task { await h.store.startDefaultHandsFree() }
        await waitUntil { h.store.state.streamStarting }
        let stopCountBefore = h.audio.stopCount

        await h.store.appDidEnterBackground()

        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertGreaterThan(h.audio.stopCount, stopCountBefore)

        await startTask.value
        XCTAssertFalse(h.store.state.streamStarting)
        XCTAssertFalse(h.store.state.streamModeActive)
        XCTAssertTrue(h.store.state.handsFreeWake)
    }
}
