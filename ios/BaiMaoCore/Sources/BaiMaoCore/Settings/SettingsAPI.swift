import Foundation

private struct SettingsEnvelope: Decodable {
    let settings: SettingsDTO
}

public extension APIClient {
    /// `GET /api/health`：引擎状态、版本、局域网 IP 等摘要。
    func fetchHealth() async throws -> HealthResponse {
        try await get("/api/health")
    }

    /// `GET /api/settings`：取 `settings` 字段返回完整设置对象。
    func fetchSettings() async throws -> SettingsDTO {
        let response: SettingsEnvelope = try await get("/api/settings")
        return response.settings
    }

    /// `PATCH /api/settings`：提交部分字段并返回后端回写的完整 `settings`。
    func patchSettings(_ patch: [String: JSONValue]) async throws -> SettingsDTO {
        let response: SettingsEnvelope = try await self.patch("/api/settings", json: .object(patch))
        return response.settings
    }

    /// `POST /api/settings/test-llm`：探测 LM Studio 连接并返回延迟与示例回复。
    func testLLMConnection() async throws -> TestLLMResponse {
        try await post("/api/settings/test-llm")
    }

    /// `POST /api/settings/test-tts`：在后端音箱试听当前 TTS 音色。
    func testTTSVoice() async throws -> TestTTSResponse {
        try await post("/api/settings/test-tts")
    }

    /// `GET /api/audio/devices`：枚举输出与输入设备（含 hostapi、HFP 提示）。
    func fetchAudioDevices() async throws -> AudioDevicesResponse {
        try await get("/api/audio/devices")
    }
}
