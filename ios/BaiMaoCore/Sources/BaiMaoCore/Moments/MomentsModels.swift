import Foundation

/// 宝宝留声记录 DTO，字段对齐 `toddler_moments` 表与 `list_moments`/`get_moment` 的 LEFT JOIN 列。
public struct MomentDTO: Codable, Equatable, Sendable {
    public var id: Int
    public var trackId: Int?
    public var trackTitle: String?
    public var trackCategory: String?
    public var momentType: String
    public var transcript: String
    public var audioClipPath: String?
    public var durationSec: Double
    public var note: String
    public var isStarred: Bool
    public var recordedAt: String

    private enum CodingKeys: String, CodingKey {
        case id, transcript, note
        case trackId = "track_id"
        case trackTitle = "track_title"
        case trackCategory = "track_category"
        case momentType = "moment_type"
        case audioClipPath = "audio_clip_path"
        case durationSec = "duration_sec"
        case isStarred = "is_starred"
        case recordedAt = "recorded_at"
    }

    public init(
        id: Int = 0,
        trackId: Int? = nil,
        trackTitle: String? = nil,
        trackCategory: String? = nil,
        momentType: String = "",
        transcript: String = "",
        audioClipPath: String? = nil,
        durationSec: Double = 0,
        note: String = "",
        isStarred: Bool = false,
        recordedAt: String = ""
    ) {
        self.id = id
        self.trackId = trackId
        self.trackTitle = trackTitle
        self.trackCategory = trackCategory
        self.momentType = momentType
        self.transcript = transcript
        self.audioClipPath = audioClipPath
        self.durationSec = durationSec
        self.note = note
        self.isStarred = isStarred
        self.recordedAt = recordedAt
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = container.flexibleInt(.id)
        trackId = container.flexibleOptionalInt(.trackId)
        trackTitle = (try? container.decodeIfPresent(String.self, forKey: .trackTitle)) ?? nil
        trackCategory = (try? container.decodeIfPresent(String.self, forKey: .trackCategory)) ?? nil
        momentType = (try? container.decodeIfPresent(String.self, forKey: .momentType)) ?? ""
        transcript = (try? container.decodeIfPresent(String.self, forKey: .transcript)) ?? ""
        audioClipPath = (try? container.decodeIfPresent(String.self, forKey: .audioClipPath)) ?? nil
        durationSec = container.flexibleDouble(.durationSec)
        note = (try? container.decodeIfPresent(String.self, forKey: .note)) ?? ""
        isStarred = container.flexibleBool(.isStarred)
        recordedAt = (try? container.decodeIfPresent(String.self, forKey: .recordedAt)) ?? ""
    }
}

/// GET /api/moments 返回体：`{"moments": [...], "count": N, "is_recording": bool}`。
public struct MomentsResponse: Codable, Equatable, Sendable {
    public var moments: [MomentDTO]
    public var count: Int?
    public var isRecording: Bool?

    private enum CodingKeys: String, CodingKey {
        case moments, count
        case isRecording = "is_recording"
    }

    public init(moments: [MomentDTO] = [], count: Int? = nil, isRecording: Bool? = nil) {
        self.moments = moments
        self.count = count
        self.isRecording = isRecording
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        moments = (try? container.decodeIfPresent([MomentDTO].self, forKey: .moments)) ?? []
        count = container.flexibleOptionalInt(.count)
        isRecording = container.flexibleOptionalBool(.isRecording)
    }
}

/// POST /api/moments/record/start 请求体；`track_id` 为 nil 时显式编码 null，对齐 PWA body。
public struct StartRecordingRequest: Encodable, Equatable, Sendable {
    public var trackId: Int?
    public var note: String
    public var announce: Bool

    private enum CodingKeys: String, CodingKey {
        case note, announce
        case trackId = "track_id"
    }

    public init(trackId: Int? = nil, note: String = "", announce: Bool = true) {
        self.trackId = trackId
        self.note = note
        self.announce = announce
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        if let trackId {
            try container.encode(trackId, forKey: .trackId)
        } else {
            try container.encodeNil(forKey: .trackId)
        }
        try container.encode(note, forKey: .note)
        try container.encode(announce, forKey: .announce)
    }
}

/// POST /api/moments/record/stop 返回体：`{"stopped": true, "moment": {...}|null}`。
public struct StopRecordingResponse: Codable, Equatable, Sendable {
    public var stopped: Bool?
    public var moment: MomentDTO?

    private enum CodingKeys: String, CodingKey {
        case stopped, moment
    }

    public init(stopped: Bool? = nil, moment: MomentDTO? = nil) {
        self.stopped = stopped
        self.moment = moment
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        stopped = container.flexibleOptionalBool(.stopped)
        moment = (try? container.decodeIfPresent(MomentDTO.self, forKey: .moment)) ?? nil
    }
}

/// PATCH /api/moments/{id} 请求体：仅发送 `is_starred`。
public struct UpdateMomentRequest: Encodable, Equatable, Sendable {
    public var isStarred: Bool?

    private enum CodingKeys: String, CodingKey {
        case isStarred = "is_starred"
    }

    public init(isStarred: Bool? = nil) {
        self.isStarred = isStarred
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        if let isStarred {
            try container.encode(isStarred, forKey: .isStarred)
        }
    }
}

/// DELETE /api/moments/{id} 返回体：`{"deleted": true, "id": N}`。
public struct DeleteMomentResponse: Codable, Equatable, Sendable {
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
        deleted = container.flexibleOptionalBool(.deleted)
        id = container.flexibleOptionalInt(.id)
    }
}

/// 近 N 天热门曲目统计行，对齐 `get_stats_summary` 的 top_tracks 查询列。
public struct TopTrackDTO: Codable, Equatable, Sendable {
    public var id: Int
    public var title: String
    public var category: String?
    public var playCount: Int
    public var utteranceCount: Int
    public var recentPlays: Int?
    public var lastPlayedAt: String?

    private enum CodingKeys: String, CodingKey {
        case id, title, category
        case playCount = "play_count"
        case utteranceCount = "utterance_count"
        case recentPlays = "recent_plays"
        case lastPlayedAt = "last_played_at"
    }

    public init(
        id: Int = 0,
        title: String = "",
        category: String? = nil,
        playCount: Int = 0,
        utteranceCount: Int = 0,
        recentPlays: Int? = nil,
        lastPlayedAt: String? = nil
    ) {
        self.id = id
        self.title = title
        self.category = category
        self.playCount = playCount
        self.utteranceCount = utteranceCount
        self.recentPlays = recentPlays
        self.lastPlayedAt = lastPlayedAt
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = container.flexibleInt(.id)
        title = (try? container.decodeIfPresent(String.self, forKey: .title)) ?? ""
        category = (try? container.decodeIfPresent(String.self, forKey: .category)) ?? nil
        playCount = container.flexibleInt(.playCount)
        utteranceCount = container.flexibleInt(.utteranceCount)
        recentPlays = container.flexibleOptionalInt(.recentPlays)
        lastPlayedAt = (try? container.decodeIfPresent(String.self, forKey: .lastPlayedAt)) ?? nil
    }
}

/// GET /api/stats/summary 返回体，对齐 `Repository.get_stats_summary` 的字段。
public struct StatsSummaryDTO: Codable, Equatable, Sendable {
    public var windowDays: Int?
    public var recentEffectivePlays: Int
    public var recentListenedMinutes: Double
    public var recentUniqueTracks: Int?
    public var totalMoments: Int
    public var recentMoments: Int?
    public var topTracks: [TopTrackDTO]

    private enum CodingKeys: String, CodingKey {
        case windowDays = "window_days"
        case recentEffectivePlays = "recent_effective_plays"
        case recentListenedMinutes = "recent_listened_minutes"
        case recentUniqueTracks = "recent_unique_tracks"
        case totalMoments = "total_moments"
        case recentMoments = "recent_moments"
        case topTracks = "top_tracks"
    }

    public init(
        windowDays: Int? = nil,
        recentEffectivePlays: Int = 0,
        recentListenedMinutes: Double = 0,
        recentUniqueTracks: Int? = nil,
        totalMoments: Int = 0,
        recentMoments: Int? = nil,
        topTracks: [TopTrackDTO] = []
    ) {
        self.windowDays = windowDays
        self.recentEffectivePlays = recentEffectivePlays
        self.recentListenedMinutes = recentListenedMinutes
        self.recentUniqueTracks = recentUniqueTracks
        self.totalMoments = totalMoments
        self.recentMoments = recentMoments
        self.topTracks = topTracks
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        windowDays = container.flexibleOptionalInt(.windowDays)
        recentEffectivePlays = container.flexibleInt(.recentEffectivePlays)
        recentListenedMinutes = container.flexibleDouble(.recentListenedMinutes)
        recentUniqueTracks = container.flexibleOptionalInt(.recentUniqueTracks)
        totalMoments = container.flexibleInt(.totalMoments)
        recentMoments = container.flexibleOptionalInt(.recentMoments)
        topTracks = (try? container.decodeIfPresent([TopTrackDTO].self, forKey: .topTracks)) ?? []
    }
}

// MARK: - Lenient decoding helpers

/// SQLite 行常把 bool 输出为 0/1、数字输出为小数或字符串；以下助手统一容错。
private extension KeyedDecodingContainer {
    func flexibleBool(_ key: Key, default defaultValue: Bool = false) -> Bool {
        flexibleOptionalBool(key) ?? defaultValue
    }

    func flexibleOptionalBool(_ key: Key) -> Bool? {
        if let value = try? decodeIfPresent(Bool.self, forKey: key) {
            return value
        }
        if let value = try? decodeIfPresent(Int.self, forKey: key) {
            return value != 0
        }
        if let value = try? decodeIfPresent(Double.self, forKey: key) {
            return value != 0
        }
        if let value = try? decodeIfPresent(String.self, forKey: key) {
            switch value.lowercased() {
            case "true", "1", "yes": return true
            case "false", "0", "no": return false
            default: return nil
            }
        }
        return nil
    }

    func flexibleInt(_ key: Key, default defaultValue: Int = 0) -> Int {
        flexibleOptionalInt(key) ?? defaultValue
    }

    func flexibleOptionalInt(_ key: Key) -> Int? {
        if let value = try? decodeIfPresent(Int.self, forKey: key) {
            return value
        }
        if let value = try? decodeIfPresent(Double.self, forKey: key) {
            return Int(value)
        }
        if let value = try? decodeIfPresent(String.self, forKey: key), let parsed = Int(value) {
            return parsed
        }
        return nil
    }

    func flexibleDouble(_ key: Key, default defaultValue: Double = 0) -> Double {
        if let value = try? decodeIfPresent(Double.self, forKey: key) {
            return value.isFinite ? value : defaultValue
        }
        if let value = try? decodeIfPresent(Int.self, forKey: key) {
            return Double(value)
        }
        if let value = try? decodeIfPresent(String.self, forKey: key), let parsed = Double(value), parsed.isFinite {
            return parsed
        }
        return defaultValue
    }
}
