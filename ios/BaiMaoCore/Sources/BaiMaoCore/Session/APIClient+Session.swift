import Foundation

extension APIClient: SessionAPI {
    private struct PlaybackControlBody: Encodable {
        let action: String
    }

    private struct SettingsSnapshotResponse: Decodable {
        let settings: SettingsDTO
    }

    /// 顶部状态胶囊停止：POST /api/playback/control {"action":"interrupt"}。
    public func interruptPlayback() async throws -> PlaybackControlResult {
        try await post("/api/playback/control", body: PlaybackControlBody(action: "interrupt"))
    }

    /// 拉取最新设置快照：GET /api/settings 并取 settings 字段。
    public func fetchSettingsSnapshot() async throws -> SettingsDTO {
        let response: SettingsSnapshotResponse = try await get("/api/settings")
        return response.settings
    }
}
