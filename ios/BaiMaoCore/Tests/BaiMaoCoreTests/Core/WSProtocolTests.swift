import XCTest
@testable import BaiMaoCore

final class WSProtocolTests: XCTestCase {
    private func encodeCommand(_ command: SocketCommand) throws -> [String: Any] {
        let data = try JSONEncoder().encode(command)
        let object = try JSONSerialization.jsonObject(with: data)
        return try XCTUnwrap(object as? [String: Any])
    }

    func testSocketCommandEncodingMatchesBackendProtocol() throws {
        XCTAssertEqual(try encodeCommand(.ping) as NSDictionary, ["type": "ping"] as NSDictionary)
        XCTAssertEqual(try encodeCommand(.pttStart) as NSDictionary, ["type": "ptt_start"] as NSDictionary)
        XCTAssertEqual(try encodeCommand(.pttStop) as NSDictionary, ["type": "ptt_stop"] as NSDictionary)
        XCTAssertEqual(try encodeCommand(.streamModeStart) as NSDictionary, ["type": "stream_mode_start"] as NSDictionary)
        XCTAssertEqual(try encodeCommand(.streamModeStop) as NSDictionary, ["type": "stream_mode_stop"] as NSDictionary)
        XCTAssertEqual(try encodeCommand(.interrupt) as NSDictionary, ["type": "interrupt"] as NSDictionary)
        XCTAssertEqual(
            try encodeCommand(.textCommand("播放小星星")) as NSDictionary,
            ["type": "text_command", "text": "播放小星星"] as NSDictionary
        )
        // 除 text_command 外不得出现多余字段。
        for command in [SocketCommand.ping, .pttStart, .pttStop, .streamModeStart, .streamModeStop, .interrupt] {
            XCTAssertEqual(try encodeCommand(command).keys.count, 1)
        }
    }

    func testSocketCommandTypes() {
        XCTAssertEqual(SocketCommand.ping.type, "ping")
        XCTAssertEqual(SocketCommand.pttStart.type, "ptt_start")
        XCTAssertEqual(SocketCommand.pttStop.type, "ptt_stop")
        XCTAssertEqual(SocketCommand.streamModeStart.type, "stream_mode_start")
        XCTAssertEqual(SocketCommand.streamModeStop.type, "stream_mode_stop")
        XCTAssertEqual(SocketCommand.textCommand("你好").type, "text_command")
        XCTAssertEqual(SocketCommand.interrupt.type, "interrupt")
    }

    func testWSEventCoversAllPWAEvents() {
        let eventNames = Set(WSEvent.allCases.map { $0.rawValue })
        for required in WSEvent.coreEventNames {
            XCTAssertTrue(eventNames.contains(required), "缺少事件 \(required)")
        }
        XCTAssertEqual(WSEvent.coreEventNames.count, 24)
        XCTAssertEqual(WSEvent(rawValue: "init"), .initEvent)
        XCTAssertEqual(WSEvent(rawValue: "state_changed"), .stateChanged)
        XCTAssertEqual(WSEvent(rawValue: "echo_filtered"), .echoFiltered)
        XCTAssertEqual(WSEvent(rawValue: "reminders_delivered"), .remindersDelivered)
        XCTAssertNil(WSEvent(rawValue: "unknown_future_event"))
    }

    func testWSMessageDecodeEnvelope() throws {
        let text = #"{"event": "baimao_reply", "data": {"text": "好的"}}"#
        let message = try XCTUnwrap(WSMessage.decode(fromText: text))
        XCTAssertEqual(message.event, "baimao_reply")
        XCTAssertEqual(message.knownEvent, .baimaoReply)
        XCTAssertTrue(message.isKnownEvent)
        XCTAssertEqual(message.data["text"]?.stringValue, "好的")
    }

    func testWSMessageUnknownEventIsDecodedAndIgnoredSafely() throws {
        let text = #"{"event": "some_future_event", "data": {"x": 1}}"#
        let message = try XCTUnwrap(WSMessage.decode(fromText: text))
        XCTAssertEqual(message.event, "some_future_event")
        XCTAssertNil(message.knownEvent)
        XCTAssertFalse(message.isKnownEvent)
        XCTAssertEqual(message.data["x"]?.intValue, 1)
    }

    func testWSMessageDecodeInitPayload() throws {
        let text = """
        {
          "event": "init",
          "data": {
            "client_id": "ws_12345678",
            "interaction_state": "IDLE",
            "playback": {"status": "idle", "mode": "audio", "queue_length": 0, "queue_index": -1, "repeat_mode": "off", "position_sec": 0, "duration_sec": 0, "volume": 0.5, "max_volume_cap": 0.7, "output_device": "System Default", "duck": 1.0},
            "settings": {"role_name": "白猫", "wake_word": "白猫白猫"},
            "animal_game": {"active": false, "phase": "idle", "total": 0, "current_index": -1, "status_text": "", "animals": []},
            "conversation_active": false,
            "working_memory": {"suspended_media": null, "pending_action": null, "recent_turns": [], "queued_turns": [], "background_tasks": {}, "notifications": []}
          }
        }
        """
        let message = try XCTUnwrap(WSMessage.decode(fromText: text))
        XCTAssertEqual(message.knownEvent, .initEvent)
        let payload = try XCTUnwrap(message.data.decode(InitPayload.self))
        XCTAssertEqual(payload.clientId, "ws_12345678")
        XCTAssertEqual(payload.interactionState, "IDLE")
        XCTAssertEqual(payload.settings.roleName, "白猫")
        XCTAssertEqual(payload.playback.volume, 0.5)
        XCTAssertFalse(payload.conversationActive)
        XCTAssertTrue(payload.animalGame.animals.isEmpty)
        XCTAssertEqual(payload.workingMemory.recentTurns.count, 0)
    }

    func testWSMessageDecodeEdgeCases() {
        XCTAssertNil(WSMessage.decode(fromText: "not json"))
        XCTAssertNil(WSMessage.decode(fromText: #"{"data": {}}"#))
        XCTAssertNil(WSMessage.decode(fromText: #"{"event": ""}"#))

        let missingData = WSMessage.decode(fromText: #"{"event": "pong"}"#)
        XCTAssertEqual(missingData?.data, .object([:]))

        let nullData = WSMessage.decode(fromText: #"{"event": "pong", "data": null}"#)
        XCTAssertEqual(nullData?.data, .object([:]))

        let fromData = WSMessage.decode(from: Data(#"{"event": "stream_mode", "data": {"active": true}}"#.utf8))
        XCTAssertEqual(fromData?.knownEvent, .streamMode)
        XCTAssertEqual(fromData?.data["active"]?.boolValue, true)
    }

    func testSocketConnectionMachineTransitionsAndReconnect() {
        var machine = SocketConnectionMachine(reconnectDelay: 2.0)
        XCTAssertEqual(machine.state, .disconnected)

        let connecting = machine.transition(for: .connectRequested)
        XCTAssertEqual(connecting.state, .connecting)
        XCTAssertFalse(connecting.shouldReconnect)
        XCTAssertEqual(machine.state, .connecting)

        let opened = machine.transition(for: .opened)
        XCTAssertEqual(opened.state, .connected)
        XCTAssertEqual(opened.notifyOnline, true)
        XCTAssertEqual(machine.state, .connected)

        let closed = machine.transition(for: .closed)
        XCTAssertEqual(closed.state, .disconnected)
        XCTAssertTrue(closed.shouldReconnect)
        XCTAssertEqual(closed.reconnectDelay, 2.0)
        XCTAssertEqual(closed.notifyOnline, false)
        XCTAssertEqual(machine.state, .disconnected)
    }

    func testSocketConnectionMachineFailedSchedulesReconnectWithInjectedDelay() {
        var machine = SocketConnectionMachine(reconnectDelay: 0.25)
        _ = machine.transition(for: .connectRequested)
        let failed = machine.transition(for: .failed)
        XCTAssertTrue(failed.shouldReconnect)
        XCTAssertEqual(failed.reconnectDelay, 0.25)
        XCTAssertEqual(failed.state, .disconnected)
        XCTAssertNil(failed.notifyOnline)
    }

    func testSocketConnectionMachineDisconnectStopsReconnect() {
        var machine = SocketConnectionMachine(reconnectDelay: 2.0)
        _ = machine.transition(for: .connectRequested)
        _ = machine.transition(for: .opened)

        let disconnected = machine.transition(for: .disconnectRequested)
        XCTAssertEqual(disconnected.state, .disconnected)
        XCTAssertFalse(disconnected.shouldReconnect)
        XCTAssertEqual(disconnected.notifyOnline, false)
        XCTAssertTrue(machine.manualDisconnect)

        let closedAfterManual = machine.transition(for: .closed)
        XCTAssertFalse(closedAfterManual.shouldReconnect)
        XCTAssertEqual(closedAfterManual.state, .disconnected)

        let failedAfterManual = machine.transition(for: .failed)
        XCTAssertFalse(failedAfterManual.shouldReconnect)

        // 重新 connect 后恢复自动重连能力。
        _ = machine.transition(for: .connectRequested)
        XCTAssertFalse(machine.manualDisconnect)
        let failedAgain = machine.transition(for: .failed)
        XCTAssertTrue(failedAgain.shouldReconnect)
    }

    func testSocketInitialStateAndDisconnectAreSafeWithoutConnection() {
        let socket = BaiMaoSocket(reconnectDelay: 0.1)
        XCTAssertEqual(socket.connectionState, .disconnected)
        XCTAssertNil(socket.onConnectionChange)
        socket.disconnect()
        XCTAssertEqual(socket.connectionState, .disconnected)
        socket.sendJSON(.ping)
        socket.sendBinary(Data([0x00, 0x01]))
        _ = socket.events
    }
}
