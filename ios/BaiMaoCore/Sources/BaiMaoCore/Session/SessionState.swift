import Foundation

/// 交互状态枚举，rawValue 与 app.js STATE_MAP 的键一致。
public enum InteractionState: String, CaseIterable, Sendable {
    case idle = "IDLE"
    case listening = "LISTENING"
    case thinking = "THINKING"
    case speaking = "SPEAKING"
    case playingMedia = "PLAYING_MEDIA"
    case recordingClip = "RECORDING_CLIP"

    /// 中文状态标签，对齐 app.js STATE_MAP。
    public var label: String {
        switch self {
        case .idle: return "待唤醒"
        case .listening: return "聆听中"
        case .thinking: return "正在思考"
        case .speaking: return "播报中"
        case .playingMedia: return "播放中"
        case .recordingClip: return "录制宝宝中"
        }
    }
}

/// 全局会话状态，字段对齐 app/web/js/app.js 的 store 与 PWA 增加的状态位。
public struct SessionState: Equatable, Sendable {
    public var connectionState: SocketConnectionState
    public var wsOnline: Bool
    public var interactionState: InteractionState
    public var playback: PlaybackSnapshot
    public var settings: SettingsDTO
    public var workingMemory: WorkingMemoryDTO
    public var animalGame: AnimalGameState
    public var conversationActive: Bool
    public var handsFreeWake: Bool
    public var pttHolding: Bool
    public var streamStarting: Bool
    public var streamModeActive: Bool
    public var isDockActive: Bool
    public var pendingListening: Int
    public var audioLevel: Double
    public var lastTranscript: String
    public var lastReply: String
    public var lastError: String?
    public var wakeAnimationToken: Int

    public init(
        connectionState: SocketConnectionState = .disconnected,
        wsOnline: Bool = false,
        interactionState: InteractionState = .idle,
        playback: PlaybackSnapshot = PlaybackSnapshot(),
        settings: SettingsDTO = SettingsDTO(),
        workingMemory: WorkingMemoryDTO = WorkingMemoryDTO(),
        animalGame: AnimalGameState = AnimalGameState(),
        conversationActive: Bool = false,
        handsFreeWake: Bool = true,
        pttHolding: Bool = false,
        streamStarting: Bool = false,
        streamModeActive: Bool = false,
        isDockActive: Bool = false,
        pendingListening: Int = 0,
        audioLevel: Double = 0,
        lastTranscript: String = "",
        lastReply: String = "",
        lastError: String? = nil,
        wakeAnimationToken: Int = 0
    ) {
        self.connectionState = connectionState
        self.wsOnline = wsOnline
        self.interactionState = interactionState
        self.playback = playback
        self.settings = settings
        self.workingMemory = workingMemory
        self.animalGame = animalGame
        self.conversationActive = conversationActive
        self.handsFreeWake = handsFreeWake
        self.pttHolding = pttHolding
        self.streamStarting = streamStarting
        self.streamModeActive = streamModeActive
        self.isDockActive = isDockActive
        self.pendingListening = pendingListening
        self.audioLevel = audioLevel
        self.lastTranscript = lastTranscript
        self.lastReply = lastReply
        self.lastError = lastError
        self.wakeAnimationToken = wakeAnimationToken
    }

    /// 生效状态，逐条对齐 app.js getEffectiveState。
    public var effectiveState: InteractionState {
        if playback.status == "playing" &&
            interactionState != .listening &&
            interactionState != .speaking &&
            interactionState != .recordingClip {
            return .playingMedia
        }
        if pendingListening > 0 && interactionState == .idle && playback.status != "playing" {
            return .thinking
        }
        return interactionState
    }

    /// 是否可被顶部状态胶囊打断，对齐 app.js STOPPABLE_STATES。
    public var isStoppable: Bool {
        switch effectiveState {
        case .speaking, .playingMedia, .thinking:
            return true
        case .idle, .listening, .recordingClip:
            return false
        }
    }
}
