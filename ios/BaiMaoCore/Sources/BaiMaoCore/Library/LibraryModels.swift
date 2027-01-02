import Foundation

/// GET /api/tracks 返回体：`{"tracks": [...], "count": N}`。
public struct TracksResponse: Codable, Equatable, Sendable {
    public var tracks: [TrackDTO]
    public var count: Int?

    private enum CodingKeys: String, CodingKey {
        case tracks, count
    }

    public init(tracks: [TrackDTO] = [], count: Int? = nil) {
        self.tracks = tracks
        self.count = count
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        tracks = try container.decodeIfPresent([TrackDTO].self, forKey: .tracks) ?? []
        count = try container.decodeIfPresent(Int.self, forKey: .count)
    }
}

/// GET/POST/PUT /api/playlists/weekly 系列返回体：`{"tracks": [...], "count": N}`。
public struct WeeklyPlaylistResponse: Codable, Equatable, Sendable {
    public var tracks: [TrackDTO]
    public var count: Int?

    private enum CodingKeys: String, CodingKey {
        case tracks, count
    }

    public init(tracks: [TrackDTO] = [], count: Int? = nil) {
        self.tracks = tracks
        self.count = count
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        tracks = try container.decodeIfPresent([TrackDTO].self, forKey: .tracks) ?? []
        count = try container.decodeIfPresent(Int.self, forKey: .count)
    }
}

/// POST /api/playback/control 返回体。
public struct PlaybackControlResponse: Codable, Equatable, Sendable {
    public var ok: Bool?
    public var interactionState: String?
    public var playback: PlaybackSnapshot?

    private enum CodingKeys: String, CodingKey {
        case ok, playback
        case interactionState = "interaction_state"
    }

    public init(
        ok: Bool? = nil,
        interactionState: String? = nil,
        playback: PlaybackSnapshot? = nil
    ) {
        self.ok = ok
        self.interactionState = interactionState
        self.playback = playback
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        ok = try container.decodeIfPresent(Bool.self, forKey: .ok)
        interactionState = try container.decodeIfPresent(String.self, forKey: .interactionState)
        playback = try container.decodeIfPresent(PlaybackSnapshot.self, forKey: .playback)
    }
}

/// POST /api/tracks/{id}/play 返回体。
public struct PlayTrackResponse: Codable, Equatable, Sendable {
    public var ok: Bool?
    public var track: TrackDTO?
    public var playback: PlaybackSnapshot?

    private enum CodingKeys: String, CodingKey {
        case ok, track, playback
    }

    public init(ok: Bool? = nil, track: TrackDTO? = nil, playback: PlaybackSnapshot? = nil) {
        self.ok = ok
        self.track = track
        self.playback = playback
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        ok = try container.decodeIfPresent(Bool.self, forKey: .ok)
        track = try container.decodeIfPresent(TrackDTO.self, forKey: .track)
        playback = try container.decodeIfPresent(PlaybackSnapshot.self, forKey: .playback)
    }
}

/// PATCH /api/tracks/{id} 请求体；编码时仅发送非 nil 字段。
public struct TrackUpdateRequest: Codable, Equatable, Sendable {
    public var title: String?
    public var category: String?
    public var author: String?
    public var lyricsText: String?
    public var imageryNote: String?
    public var isBlacklisted: Bool?

    private enum CodingKeys: String, CodingKey {
        case title, category, author
        case lyricsText = "lyrics_text"
        case imageryNote = "imagery_note"
        case isBlacklisted = "is_blacklisted"
    }

    public init(
        title: String? = nil,
        category: String? = nil,
        author: String? = nil,
        lyricsText: String? = nil,
        imageryNote: String? = nil,
        isBlacklisted: Bool? = nil
    ) {
        self.title = title
        self.category = category
        self.author = author
        self.lyricsText = lyricsText
        self.imageryNote = imageryNote
        self.isBlacklisted = isBlacklisted
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        title = try container.decodeIfPresent(String.self, forKey: .title)
        category = try container.decodeIfPresent(String.self, forKey: .category)
        author = try container.decodeIfPresent(String.self, forKey: .author)
        lyricsText = try container.decodeIfPresent(String.self, forKey: .lyricsText)
        imageryNote = try container.decodeIfPresent(String.self, forKey: .imageryNote)
        isBlacklisted = try container.decodeIfPresent(Bool.self, forKey: .isBlacklisted)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encodeIfPresent(title, forKey: .title)
        try container.encodeIfPresent(category, forKey: .category)
        try container.encodeIfPresent(author, forKey: .author)
        try container.encodeIfPresent(lyricsText, forKey: .lyricsText)
        try container.encodeIfPresent(imageryNote, forKey: .imageryNote)
        try container.encodeIfPresent(isBlacklisted, forKey: .isBlacklisted)
    }
}

/// POST /api/playlists/weekly/{id} 请求体：`{"in_weekly": bool}`。
public struct WeeklyToggleRequest: Codable, Equatable, Sendable {
    public var inWeekly: Bool

    private enum CodingKeys: String, CodingKey {
        case inWeekly = "in_weekly"
    }

    public init(inWeekly: Bool) {
        self.inWeekly = inWeekly
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        inWeekly = try container.decodeIfPresent(Bool.self, forKey: .inWeekly) ?? false
    }
}

/// PUT /api/playlists/weekly 请求体：`{"track_ids": [...]}`。
public struct WeeklyPlaylistUpdateRequest: Codable, Equatable, Sendable {
    public var trackIds: [Int]

    private enum CodingKeys: String, CodingKey {
        case trackIds = "track_ids"
    }

    public init(trackIds: [Int]) {
        self.trackIds = trackIds
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        trackIds = try container.decodeIfPresent([Int].self, forKey: .trackIds) ?? []
    }
}

/// POST /api/tracks/{id}/lyrics/fetch 返回体；未匹配时 `ok == false` 并带 `detail`。
public struct LyricsFetchResponse: Codable, Equatable, Sendable {
    public var ok: Bool
    public var cached: Bool?
    public var source: String?
    public var matchedTitle: String?
    public var matchedArtist: String?
    public var durationDiffSec: Double?
    public var detail: String?
    public var track: TrackDTO?

    private enum CodingKeys: String, CodingKey {
        case ok, cached, source, detail, track
        case matchedTitle = "matched_title"
        case matchedArtist = "matched_artist"
        case durationDiffSec = "duration_diff_sec"
    }

    public init(
        ok: Bool = false,
        cached: Bool? = nil,
        source: String? = nil,
        matchedTitle: String? = nil,
        matchedArtist: String? = nil,
        durationDiffSec: Double? = nil,
        detail: String? = nil,
        track: TrackDTO? = nil
    ) {
        self.ok = ok
        self.cached = cached
        self.source = source
        self.matchedTitle = matchedTitle
        self.matchedArtist = matchedArtist
        self.durationDiffSec = durationDiffSec
        self.detail = detail
        self.track = track
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        ok = try container.decodeIfPresent(Bool.self, forKey: .ok) ?? false
        cached = try container.decodeIfPresent(Bool.self, forKey: .cached)
        source = try container.decodeIfPresent(String.self, forKey: .source)
        matchedTitle = try container.decodeIfPresent(String.self, forKey: .matchedTitle)
        matchedArtist = try container.decodeIfPresent(String.self, forKey: .matchedArtist)
        durationDiffSec = try container.decodeIfPresent(Double.self, forKey: .durationDiffSec)
        detail = try container.decodeIfPresent(String.self, forKey: .detail)
        track = try container.decodeIfPresent(TrackDTO.self, forKey: .track)
    }
}

/// DELETE /api/tracks/{id} 返回体。
public struct DeleteTrackResponse: Codable, Equatable, Sendable {
    public var deleted: Bool?
    public var id: Int?

    private enum CodingKeys: String, CodingKey {
        case deleted, id
    }

    public init(deleted: Bool? = nil, id: Int? = nil) {
        self.deleted = deleted
        self.id = id
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        deleted = try container.decodeIfPresent(Bool.self, forKey: .deleted)
        id = try container.decodeIfPresent(Int.self, forKey: .id)
    }
}
