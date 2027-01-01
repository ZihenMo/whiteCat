import Foundation

private struct PlaybackVolumeBody: Encodable {
    let action: String
    let value: Double
}

public extension APIClient {
    /// 首页音量手势：POST /api/playback/control {"action":"volume","value":0...1}。
    /// 对齐 home.js 的 queueVolumeCommit，不包 withListeningPending。
    func setPlaybackVolume(_ value: Double) async throws -> PlaybackControlResult {
        try await post("/api/playback/control", body: PlaybackVolumeBody(action: "volume", value: value))
    }
}
