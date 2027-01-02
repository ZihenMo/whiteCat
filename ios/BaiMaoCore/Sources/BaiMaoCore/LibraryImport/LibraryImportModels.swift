import Foundation

/// POST /api/tracks/search-bilibili 返回的候选条目。
/// 字段对齐后端 `search_candidates`，缺失字段提供容错默认值。
public struct BilibiliCandidateDTO: Codable, Equatable, Sendable {
    public var title: String
    public var url: String
    public var durationSec: Double
    public var uploader: String?
    public var score: Double?

    private enum CodingKeys: String, CodingKey {
        case title, url, uploader, score
        case durationSec = "duration_sec"
    }

    public init(
        title: String = "",
        url: String = "",
        durationSec: Double = 0,
        uploader: String? = nil,
        score: Double? = nil
    ) {
        self.title = title
        self.url = url
        self.durationSec = durationSec
        self.uploader = uploader
        self.score = score
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        title = try container.decodeIfPresent(String.self, forKey: .title) ?? ""
        url = try container.decodeIfPresent(String.self, forKey: .url) ?? ""
        durationSec = try container.decodeIfPresent(Double.self, forKey: .durationSec) ?? 0
        uploader = try container.decodeIfPresent(String.self, forKey: .uploader)
        score = try container.decodeIfPresent(Double.self, forKey: .score)
    }
}

/// POST /api/tracks/search-bilibili 返回体：`{"candidates": [...]}`。
public struct BilibiliSearchResponse: Codable, Equatable, Sendable {
    public var candidates: [BilibiliCandidateDTO]

    private enum CodingKeys: String, CodingKey {
        case candidates
    }

    public init(candidates: [BilibiliCandidateDTO] = []) {
        self.candidates = candidates
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        candidates = try container.decodeIfPresent([BilibiliCandidateDTO].self, forKey: .candidates) ?? []
    }
}

/// POST /api/tracks/import-url 返回体：`{"track": {...}}`。
public struct TrackImportResponse: Codable, Equatable, Sendable {
    public var track: TrackDTO

    private enum CodingKeys: String, CodingKey {
        case track
    }

    public init(track: TrackDTO = TrackDTO()) {
        self.track = track
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        track = try container.decodeIfPresent(TrackDTO.self, forKey: .track) ?? TrackDTO()
    }
}

/// multipart 上传的单个文件 part：纯值类型，供请求构造与测试断言。
public struct UploadedFilePart: Equatable, Sendable {
    public var filename: String
    public var data: Data
    public var contentType: String?

    public init(filename: String, data: Data, contentType: String? = nil) {
        self.filename = filename
        self.data = data
        self.contentType = contentType
    }
}

/// POST /api/tracks/upload 的单文件失败项。
public struct UploadErrorItem: Codable, Equatable, Sendable {
    public var filename: String
    public var error: String

    private enum CodingKeys: String, CodingKey {
        case filename, error
    }

    public init(filename: String = "", error: String = "") {
        self.filename = filename
        self.error = error
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        filename = try container.decodeIfPresent(String.self, forKey: .filename) ?? ""
        error = try container.decodeIfPresent(String.self, forKey: .error) ?? ""
    }
}

/// POST /api/tracks/upload 返回体：`{"created": [...], "errors": [...]}`。
public struct TrackUploadResponse: Codable, Equatable, Sendable {
    public var created: [TrackDTO]
    public var errors: [UploadErrorItem]

    private enum CodingKeys: String, CodingKey {
        case created, errors
    }

    public init(created: [TrackDTO] = [], errors: [UploadErrorItem] = []) {
        self.created = created
        self.errors = errors
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        created = try container.decodeIfPresent([TrackDTO].self, forKey: .created) ?? []
        errors = try container.decodeIfPresent([UploadErrorItem].self, forKey: .errors) ?? []
    }
}

/// POST /api/tracks/scan 返回体：`{"added": N}`。
public struct TrackScanResponse: Codable, Equatable, Sendable {
    public var added: Int

    private enum CodingKeys: String, CodingKey {
        case added
    }

    public init(added: Int = 0) {
        self.added = added
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        added = try container.decodeIfPresent(Int.self, forKey: .added) ?? 0
    }
}
