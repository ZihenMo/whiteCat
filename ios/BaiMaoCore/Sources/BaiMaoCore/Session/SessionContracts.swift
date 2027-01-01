import Foundation

/// 采集模式：按下说话或免提/连续对话流。
public enum CaptureMode: Equatable, Sendable {
    case ptt
    case stream
}

/// 采集服务抽象，iOS 由 AVAudioEngine 实现，测试用假实现。
public protocol AudioCaptureControlling: AnyObject {
    var isActive: Bool { get }
    var currentMode: CaptureMode? { get }

    /// 16kHz 单声道 Int16 小端 PCM 块。
    var onPCM: ((Data) -> Void)? { get set }
    /// 0…1 电平，采集层按约 90ms 节流。
    var onLevel: ((Double) -> Void)? { get set }
    /// 系统电话/音频中断开始。
    var onInterruptionBegan: (() -> Void)? { get set }
    /// 系统中断结束。
    var onInterruptionEnded: (() -> Void)? { get set }

    func start(mode: CaptureMode) async throws
    func stop() async
}

/// POST /api/playback/control 返回体：interaction_state 与 playback。
public struct PlaybackControlResult: Codable, Equatable, Sendable {
    public var interactionState: String?
    public var playback: PlaybackSnapshot?

    private enum CodingKeys: String, CodingKey {
        case interactionState = "interaction_state"
        case playback
    }

    public init(interactionState: String? = nil, playback: PlaybackSnapshot? = nil) {
        self.interactionState = interactionState
        self.playback = playback
    }
}

/// 会话层依赖的 REST 能力；由 APIClient 扩展实现，测试可注入假实现。
public protocol SessionAPI: AnyObject {
    func interruptPlayback() async throws -> PlaybackControlResult
    func fetchSettingsSnapshot() async throws -> SettingsDTO
}
