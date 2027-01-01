import Foundation

/// 首页纵向滑动手势调音量的纯计算模型，对齐 home.js 的 volume gesture moveVolumeGesture。
public struct VolumeGestureModel: Equatable, Sendable {
    public static let minPercent = 5
    public static let minSpanPoints = 180.0
    public static let screenHeightRatio = 0.32

    public let startVolumePercent: Int
    public let capPercent: Int
    public let screenHeight: Double
    public let startY: Double

    public init(
        startVolumePercent: Int,
        capPercent: Int,
        screenHeight: Double,
        startY: Double
    ) {
        self.startVolumePercent = startVolumePercent
        self.capPercent = capPercent
        self.screenHeight = screenHeight
        self.startY = startY
    }

    /// 手势有效滑动跨度：max(180, 屏幕高度 * 0.32)。
    public var span: Double {
        max(Self.minSpanPoints, screenHeight * Self.screenHeightRatio)
    }

    /// 未 clamp 的原始百分比：startVolume + (-dy / span) * (cap - 5)。
    public func rawPercent(atCurrentY currentY: Double) -> Double {
        let dy = currentY - startY
        let effectiveSpan = span
        guard dy.isFinite, effectiveSpan.isFinite, effectiveSpan > 0 else {
            return Double(startVolumePercent)
        }
        let raw = Double(startVolumePercent) + (-dy / effectiveSpan) * Double(capPercent - Self.minPercent)
        return raw.isFinite ? raw : Double(startVolumePercent)
    }

    /// clamp 到 5...cap 的整数百分比。
    public func percent(atCurrentY currentY: Double) -> Int {
        HomePresentation.clampVolumePercent(rawPercent(atCurrentY: currentY), capPercent: capPercent)
    }
}

/// 音量提交节流：至少间隔 80ms 才发送一次，开始/结束手势时重置。
public struct VolumeCommitThrottle: Equatable, Sendable {
    public static let defaultMinIntervalMs = 80.0

    public let minIntervalMs: Double
    private var lastCommitMs: Double?

    public init(minIntervalMs: Double = VolumeCommitThrottle.defaultMinIntervalMs) {
        self.minIntervalMs = minIntervalMs
    }

    public var lastCommittedAtMs: Double? {
        lastCommitMs
    }

    public mutating func reset() {
        lastCommitMs = nil
    }

    /// 首次调用必提交；之后需距上次提交 >= minIntervalMs。
    public mutating func shouldCommit(at nowMs: Double) -> Bool {
        if let last = lastCommitMs, nowMs - last < minIntervalMs {
            return false
        }
        lastCommitMs = nowMs
        return true
    }
}
