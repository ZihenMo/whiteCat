import Foundation

private struct MomentsTracksPayload: Decodable {
    let tracks: [TrackDTO]
}

public extension APIClient {
    /// GET /api/moments?starred_only=<true|false>&limit=N。
    func fetchMoments(starredOnly: Bool = false, limit: Int = 50) async throws -> MomentsResponse {
        try await get(
            "/api/moments",
            query: [
                "starred_only": starredOnly ? "true" : "false",
                "limit": String(limit),
            ]
        )
    }

    /// POST /api/moments/record/start `{"track_id": id|null, "note": "", "announce": true}`。
    func startRecording(trackId: Int?, note: String = "", announce: Bool = true) async throws {
        let body = StartRecordingRequest(trackId: trackId, note: note, announce: announce)
        let _: EmptyResponse = try await post("/api/moments/record/start", body: body)
    }

    /// POST /api/moments/record/stop，返回新保存的 moment（可能为 nil）。
    func stopRecording() async throws -> MomentDTO? {
        let response: StopRecordingResponse = try await post("/api/moments/record/stop")
        return response.moment
    }

    /// PATCH /api/moments/{id} `{"is_starred": bool}`。
    func updateMoment(id: Int, isStarred: Bool) async throws {
        let _: EmptyResponse = try await patch("/api/moments/\(id)", body: UpdateMomentRequest(isStarred: isStarred))
    }

    /// DELETE /api/moments/{id}，响应 `{"deleted": true, "id": N}`。
    func deleteMoment(id: Int) async throws {
        let _: DeleteMomentResponse = try await delete("/api/moments/\(id)")
    }

    /// GET /api/stats/summary?days=N。
    func fetchStatsSummary(days: Int = 7) async throws -> StatsSummaryDTO {
        try await get("/api/stats/summary", query: ["days": String(days)])
    }

    /// 拼接留声机音频地址：`{baseURL}/api/moments/{id}/audio`（保留基础路径前缀）。
    func momentAudioURL(id: Int, baseURL: URL) -> URL {
        ServerConfig.httpURL(baseURL: baseURL, path: "/api/moments/\(id)/audio")
    }

    /// GET /api/tracks，供留声机手动录制曲目下拉使用。
    func fetchTracks() async throws -> [TrackDTO] {
        let response: MomentsTracksPayload = try await get("/api/tracks")
        return response.tracks
    }
}
