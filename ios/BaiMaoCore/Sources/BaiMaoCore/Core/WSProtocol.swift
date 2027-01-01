import Foundation

/// WebSocket 上行命令，编码结果必须与 app/api/ws_audio.py 识别的 type 字段完全一致。
public enum SocketCommand: Encodable, Equatable, Sendable {
    case ping
    case pttStart
    case pttStop
    case streamModeStart
    case streamModeStop
    case textCommand(String)
    case interrupt

    private enum CodingKeys: String, CodingKey {
        case type
        case text
    }

    public var type: String {
        switch self {
        case .ping: return "ping"
        case .pttStart: return "ptt_start"
        case .pttStop: return "ptt_stop"
        case .streamModeStart: return "stream_mode_start"
        case .streamModeStop: return "stream_mode_stop"
        case .textCommand: return "text_command"
        case .interrupt: return "interrupt"
        }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(type, forKey: .type)
        if case .textCommand(let text) = self {
            try container.encode(text, forKey: .text)
        }
    }

    public var jsonValue: JSONValue? {
        JSONValue.from(self)
    }
}

/// 服务端事件常量，覆盖 app/web/js/app.js 处理的事件；未知事件由调用方安全忽略。
public enum WSEvent: String, CaseIterable, Sendable {
    case initEvent = "init"
    case streamMode = "stream_mode"
    case commandResult = "command_result"
    case pong
    case stateChanged = "state_changed"
    case playbackState = "playback_state"
    case workingMemory = "working_memory"
    case taskQueued = "task_queued"
    case mediaSuspended = "media_suspended"
    case taskNotification = "task_notification"
    case backgroundTask = "background_task"
    case settingsUpdated = "settings_updated"
    case conversationState = "conversation_state"
    case wakeDetected = "wake_detected"
    case asrTranscript = "asr_transcript"
    case baimaoReply = "baimao_reply"
    case systemError = "system_error"
    case momentCaptured = "moment_captured"
    case listenRecorded = "listen_recorded"
    case animalGameState = "animal_game_state"
    case queueCleared = "queue_cleared"
    case streamStopped = "stream_stopped"
    case mediaDucked = "media_ducked"
    case echoFiltered = "echo_filtered"
    case remindersDelivered = "reminders_delivered"

    /// 规范要求覆盖的 24 个事件名（不含后续新增的 reminders_delivered）。
    public static let coreEventNames: [String] = [
        "init", "stream_mode", "command_result", "pong", "state_changed", "playback_state",
        "working_memory", "task_queued", "media_suspended", "task_notification", "background_task",
        "settings_updated", "conversation_state", "wake_detected", "asr_transcript", "baimao_reply",
        "system_error", "moment_captured", "listen_recorded", "animal_game_state", "queue_cleared",
        "stream_stopped", "media_ducked", "echo_filtered",
    ]
}

/// 服务端事件 envelope：{"event": "...", "data": {...}}。
public struct WSMessage: Equatable, Sendable {
    public let event: String
    public let data: JSONValue

    public init(event: String, data: JSONValue = .object([:])) {
        self.event = event
        self.data = data
    }

    public var knownEvent: WSEvent? {
        WSEvent(rawValue: event)
    }

    public var isKnownEvent: Bool {
        knownEvent != nil
    }

    /// 解析服务端文本帧；event 缺失或 JSON 非法返回 nil（调用方忽略该帧）。
    public static func decode(fromText text: String) -> WSMessage? {
        guard let data = text.data(using: .utf8) else { return nil }
        return decode(from: data)
    }

    public static func decode(from data: Data) -> WSMessage? {
        guard let root = JSONValue.parse(data) else { return nil }
        guard let event = root["event"]?.stringValue, !event.isEmpty else { return nil }
        let payload: JSONValue
        if let rawData = root["data"], !rawData.isNull {
            payload = rawData
        } else {
            payload = .object([:])
        }
        return WSMessage(event: event, data: payload)
    }
}

public enum SocketConnectionState: String, Equatable, Sendable {
    case disconnected
    case connecting
    case connected

    public var isConnected: Bool {
        self == .connected
    }
}

/// 连接生命周期事件，供纯逻辑状态机测试。
public enum SocketLifecycleEvent: Equatable, Sendable {
    case connectRequested
    case opened
    case closed
    case failed
    case disconnectRequested
}

public struct SocketTransition: Equatable, Sendable {
    public let state: SocketConnectionState
    public let shouldReconnect: Bool
    public let reconnectDelay: TimeInterval?
    public let notifyOnline: Bool?

    public init(
        state: SocketConnectionState,
        shouldReconnect: Bool = false,
        reconnectDelay: TimeInterval? = nil,
        notifyOnline: Bool? = nil
    ) {
        self.state = state
        self.shouldReconnect = shouldReconnect
        self.reconnectDelay = reconnectDelay
        self.notifyOnline = notifyOnline
    }
}

/// BaiMaoSocket 的连接/断线重连状态推导（可注入重连间隔，disconnect 后不再重连）。
public struct SocketConnectionMachine: Equatable, Sendable {
    public private(set) var state: SocketConnectionState
    public private(set) var manualDisconnect: Bool
    public var reconnectDelay: TimeInterval

    public init(reconnectDelay: TimeInterval = 2.0, state: SocketConnectionState = .disconnected) {
        self.reconnectDelay = reconnectDelay
        self.state = state
        self.manualDisconnect = false
    }

    public mutating func transition(for event: SocketLifecycleEvent) -> SocketTransition {
        switch event {
        case .connectRequested:
            manualDisconnect = false
            state = .connecting
            return SocketTransition(state: .connecting)
        case .opened:
            manualDisconnect = false
            state = .connected
            return SocketTransition(state: .connected, notifyOnline: true)
        case .closed, .failed:
            let previous = state
            state = .disconnected
            if manualDisconnect {
                return SocketTransition(state: .disconnected, shouldReconnect: false, notifyOnline: previous == .connected ? false : nil)
            }
            return SocketTransition(
                state: .disconnected,
                shouldReconnect: true,
                reconnectDelay: reconnectDelay,
                notifyOnline: previous == .connected ? false : nil
            )
        case .disconnectRequested:
            manualDisconnect = true
            state = .disconnected
            return SocketTransition(state: .disconnected, shouldReconnect: false, notifyOnline: false)
        }
    }
}
