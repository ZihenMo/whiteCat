import Foundation

private struct BilibiliSearchRequest: Encodable {
    let query: String
    let category: String
    let autoCacheFirst: Bool

    private enum CodingKeys: String, CodingKey {
        case query, category
        case autoCacheFirst = "auto_cache_first"
    }
}

private struct ImportURLRequest: Encodable {
    let url: String
    let title: String?
    let category: String
    let addToWeekly: Bool

    private enum CodingKeys: String, CodingKey {
        case url, title, category
        case addToWeekly = "add_to_weekly"
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(url, forKey: .url)
        try container.encodeIfPresent(title, forKey: .title)
        try container.encode(category, forKey: .category)
        try container.encode(addToWeekly, forKey: .addToWeekly)
    }
}

public extension APIClient {
    /// 导入 / 上传类接口在服务端需要下载、转码或响度标准化，统一使用长超时（≥120s）。
    static let libraryImportTimeout: TimeInterval = 180

    /// POST /api/tracks/search-bilibili，`auto_cache_first` 固定 false，只拉候选列表。
    func searchBilibiliCandidates(query: String, category: String) async throws -> [BilibiliCandidateDTO] {
        let response: BilibiliSearchResponse = try await post(
            "/api/tracks/search-bilibili",
            body: BilibiliSearchRequest(query: query, category: category, autoCacheFirst: false)
        )
        return response.candidates
    }

    /// POST /api/tracks/import-url，长耗时（服务端下载/转码/响度标准化）；title 为 nil 时不发送该字段。
    func importTrackURL(
        url: String,
        title: String? = nil,
        category: String,
        addToWeekly: Bool = true
    ) async throws -> TrackDTO {
        let response: TrackImportResponse = try await transfer(
            "/api/tracks/import-url",
            body: ImportURLRequest(url: url, title: title, category: category, addToWeekly: addToWeekly),
            timeout: Self.libraryImportTimeout
        )
        return response.track
    }

    /// POST /api/tracks/upload：multipart/form-data，每个文件 part 的字段名均为 `files`，
    /// 追加文本字段 `category` 与 `add_to_weekly`（`"true"`/`"false"`）。
    func uploadTracks(
        files: [UploadedFilePart],
        category: String,
        addToWeekly: Bool
    ) async throws -> TrackUploadResponse {
        let uploadFiles = files.map { part in
            UploadFile(
                filename: part.filename,
                data: part.data,
                mimeType: part.contentType ?? "application/octet-stream"
            )
        }
        let fields = [
            "category": category,
            "add_to_weekly": addToWeekly ? "true" : "false",
        ]
        return try await upload(
            "/api/tracks/upload",
            fields: fields,
            files: uploadFiles,
            fieldName: "files",
            timeout: Self.libraryImportTimeout
        )
    }

    /// POST /api/tracks/scan，返回新发现的音频数量。
    func scanLocalTracks() async throws -> Int {
        let response: TrackScanResponse = try await post("/api/tracks/scan")
        return response.added
    }
}
