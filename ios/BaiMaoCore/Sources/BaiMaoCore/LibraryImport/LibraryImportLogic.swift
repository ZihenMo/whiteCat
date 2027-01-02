import Foundation

/// 导入区下拉选项（歌曲分类），rawValue/label 对齐 PWA `#bili-cat` 与 `#upload-cat`。
public struct LibraryImportCategory: Equatable, Sendable, Identifiable {
    public let rawValue: String
    public let label: String

    public var id: String { rawValue }

    public init(rawValue: String, label: String) {
        self.rawValue = rawValue
        self.label = label
    }
}

/// 直接粘贴链接导入时提交给 API 的参数（已 trim，固定加入周清单）。
public struct DirectImportRequest: Equatable, Sendable {
    public var url: String
    public var title: String?
    public var category: String
    public var addToWeekly: Bool

    public init(url: String, title: String? = nil, category: String, addToWeekly: Bool = true) {
        self.url = url
        self.title = title
        self.category = category
        self.addToWeekly = addToWeekly
    }
}

/// 磨耳朵在线获取与上传的纯逻辑：分类选项、候选标题规则、URL 校验、toast 文案与文件名校验，
/// 规则对齐 app/web/js/views/library.js 的 B 站搜索 / 链接导入 / 多文件上传 / 本地扫描逻辑。
public enum LibraryImportLogic {
    // MARK: - Categories

    /// 导入可选分类（song/poem/story/music），默认 `song`（儿歌）。
    public static let importCategories: [LibraryImportCategory] = [
        LibraryImportCategory(rawValue: "song", label: "儿歌"),
        LibraryImportCategory(rawValue: "poem", label: "诗词"),
        LibraryImportCategory(rawValue: "story", label: "故事"),
        LibraryImportCategory(rawValue: "music", label: "歌曲"),
    ]

    public static let defaultImportCategory = "song"

    // MARK: - Import parameter rules

    /// 候选缓存入库标题：搜索词 trim 后非空取搜索词，否则回退候选标题（对齐 `biliQuery.trim() || cand.title`）。
    public static func candidateImportTitle(candidate: BilibiliCandidateDTO, query: String) -> String {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? candidate.title : trimmed
    }

    /// 直接粘贴链接导入：URL trim 后为空返回 nil；固定 `add_to_weekly: true`、不传 title。
    public static func directImportRequest(url: String, category: String) -> DirectImportRequest? {
        let trimmed = url.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        return DirectImportRequest(url: trimmed, title: nil, category: category, addToWeekly: true)
    }

    // MARK: - Toasts

    public static let missingQueryToast = "请输入搜索关键词"
    public static let missingURLToast = "请先粘贴链接"
    public static let searchProgressToast = "正在搜索 B站儿童音频..."
    public static let directImportProgressToast = "正在下载并做护耳响度标准化，请稍候..."

    /// 搜索候选结果提示：0 条提示过滤为空，>0 返回 nil（不额外 toast）。
    public static func searchCandidatesToast(count: Int) -> String? {
        count == 0 ? "未找到符合儿童安全过滤的结果" : nil
    }

    public static func candidateImportSuccessToast() -> String {
        "已标准化缓存并加入本周清单"
    }

    public static func directImportSuccessToast(title: String) -> String {
        "导入成功：《\(title)》"
    }

    public static func uploadSuccessToast(createdCount: Int) -> String {
        "成功入库 \(createdCount) 首音频"
    }

    public static func scanSuccessToast(added: Int) -> String {
        "扫描完成，新发现 \(added) 首音频"
    }

    public static func uploadFilesDescription(count: Int) -> String {
        "正在上传 \(count) 个音频..."
    }

    public static func unsupportedUploadFormatToast(filename: String) -> String {
        filename.isEmpty ? "不支持的音频格式" : "不支持的音频格式：\(filename)"
    }

    // MARK: - Upload files

    /// 与 PWA `accept=".mp3,.m4a,.wav,.flac,.ogg,.opus,.aac"` 一致。
    public static let allowedAudioExtensions: [String] = ["mp3", "m4a", "wav", "flac", "ogg", "opus", "aac"]

    /// 扩展名大小写不敏感匹配允许列表。
    public static func isAllowedAudio(filename: String) -> Bool {
        let ext = (filename as NSString).pathExtension.lowercased()
        guard !ext.isEmpty else { return false }
        return allowedAudioExtensions.contains(ext)
    }

    /// 取路径最后一段作为上传文件名。
    public static func sanitizeUploadFilename(path: String) -> String {
        (path as NSString).lastPathComponent
    }

    /// 过滤出扩展名合法的文件 URL，保持原始顺序。
    public static func allowedAudioURLs(from urls: [URL]) -> [URL] {
        urls.filter { isAllowedAudio(filename: $0.lastPathComponent) }
    }

    /// 构造单个上传 part；扩展名不合法返回 nil。
    public static func uploadedFilePart(
        filename: String,
        data: Data,
        contentType: String? = nil
    ) -> UploadedFilePart? {
        let sanitized = sanitizeUploadFilename(path: filename)
        guard isAllowedAudio(filename: sanitized) else { return nil }
        return UploadedFilePart(filename: sanitized, data: data, contentType: contentType)
    }

    /// 按顺序读取合法音频 URL 为上传 part；扩展名不合法的 URL 跳过。
    /// `readData` 由调用方注入（UI 侧负责 security-scoped 资源访问与后台读取）。
    public static func uploadedFileParts(
        from urls: [URL],
        readData: (URL) throws -> Data
    ) rethrows -> [UploadedFilePart] {
        var parts: [UploadedFilePart] = []
        for url in urls {
            let filename = url.lastPathComponent
            guard isAllowedAudio(filename: filename) else { continue }
            let data = try readData(url)
            if let part = uploadedFilePart(filename: filename, data: data) {
                parts.append(part)
            }
        }
        return parts
    }

    // MARK: - Presentation

    /// 候选副标题：`时长 m:ss`，uploader 非空时追加 ` · uploader`。
    public static func candidateSubtitle(candidate: BilibiliCandidateDTO) -> String {
        let base = "时长 \(LibraryLogic.formatSeconds(candidate.durationSec))"
        guard let uploader = candidate.uploader, !uploader.isEmpty else { return base }
        return "\(base) · \(uploader)"
    }
}
