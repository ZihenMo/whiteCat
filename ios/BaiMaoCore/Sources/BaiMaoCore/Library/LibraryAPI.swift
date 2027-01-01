import Foundation

private struct PlaybackActionBody: Encodable {
    let action: String
}

private struct PlayTrackBody: Encodable {
    let preferMode: String

    private enum CodingKeys: String, CodingKey {
        case preferMode = "prefer_mode"
    }
}

private struct TrackEnvelope: Decodable {
    let track: TrackDTO
}

private struct LyricsFetchRequest: Encodable {
    let title: String
    let author: String
    let force: Bool
}

public extension APIClient {
    /// GET /api/tracks：默认无参拉取全量；可选参数按需附加 query。
    func fetchTracks(
        includeBlacklisted: Bool = false,
        category: String? = nil,
        search: String? = nil
    ) async throws -> [TrackDTO] {
        var query: [String: String] = [:]
        if includeBlacklisted {
            query["include_blacklisted"] = "true"
        }
        if let category, !category.isEmpty {
            query["category"] = category
        }
        if let search, !search.isEmpty {
            query["search"] = search
        }
        let response: TracksResponse = try await get("/api/tracks", query: query)
        return response.tracks
    }

    /// GET /api/playlists/weekly。
    func fetchWeeklyPlaylist() async throws -> [TrackDTO] {
        let response: WeeklyPlaylistResponse = try await get("/api/playlists/weekly")
        return response.tracks
    }

    /// POST /api/playback/control `{"action":"play_weekly"}`。
    func playWeekly() async throws -> PlaybackControlResponse {
        try await post("/api/playback/control", body: PlaybackActionBody(action: "play_weekly"))
    }

    /// POST /api/tracks/{id}/play `{"prefer_mode":"auto"|"tts"|"audio"}`。
    func playTrack(id: Int, preferMode: String = "auto") async throws -> PlayTrackResponse {
        try await post("/api/tracks/\(id)/play", body: PlayTrackBody(preferMode: preferMode))
    }

    /// POST /api/playlists/weekly/{id} `{"in_weekly": bool}`，返回最新周清单。
    func setTrackWeekly(id: Int, inWeekly: Bool) async throws -> [TrackDTO] {
        let response: WeeklyPlaylistResponse = try await post(
            "/api/playlists/weekly/\(id)",
            body: WeeklyToggleRequest(inWeekly: inWeekly)
        )
        return response.tracks
    }

    /// PUT /api/playlists/weekly `{"track_ids":[...]}`，返回重排后的周清单。
    func replaceWeekly(trackIds: [Int]) async throws -> [TrackDTO] {
        let response: WeeklyPlaylistResponse = try await put(
            "/api/playlists/weekly",
            body: WeeklyPlaylistUpdateRequest(trackIds: trackIds)
        )
        return response.tracks
    }

    /// PATCH /api/tracks/{id}，仅发送非 nil 字段；响应 `{"track": ...}` 解包为 TrackDTO。
    func updateTrack(
        id: Int,
        title: String? = nil,
        author: String? = nil,
        category: String? = nil,
        lyricsText: String? = nil
    ) async throws -> TrackDTO {
        let request = TrackUpdateRequest(
            title: title,
            category: category,
            author: author,
            lyricsText: lyricsText
        )
        let response: TrackEnvelope = try await patch("/api/tracks/\(id)", body: request)
        return response.track
    }

    /// DELETE /api/tracks/{id}。
    func deleteTrack(id: Int) async throws -> DeleteTrackResponse {
        try await delete("/api/tracks/\(id)")
    }

    /// POST /api/tracks/{id}/lyrics/fetch `{"title":..., "author":..., "force":true}`。
    func fetchLyrics(
        trackId: Int,
        title: String,
        author: String,
        force: Bool = true
    ) async throws -> LyricsFetchResponse {
        try await post(
            "/api/tracks/\(trackId)/lyrics/fetch",
            body: LyricsFetchRequest(title: title, author: author, force: force)
        )
    }
}
