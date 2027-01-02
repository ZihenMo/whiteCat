import Foundation

/// 曲库分类标签，rawValue 与 label 对齐 app/web/js/views/library.js 的 CATEGORY_TABS。
public enum LibraryCategory: String, CaseIterable, Equatable, Sendable {
    case all
    case song
    case poem
    case story
    case music

    public static let tabs: [LibraryCategory] = [.all, .song, .poem, .story, .music]

    public var label: String {
        switch self {
        case .all: return "全部"
        case .song: return "儿歌"
        case .poem: return "诗词"
        case .story: return "故事"
        case .music: return "歌曲"
        }
    }

    /// 与 app/web/js/api.js 的 categoryLabel 一致：未知或空分类默认“儿歌”。
    public static func label(for category: String) -> String {
        switch category {
        case "poem": return "诗词"
        case "story": return "故事"
        case "music": return "歌曲"
        default: return "儿歌"
        }
    }
}

/// 磨耳朵曲库纯逻辑：筛选、排序、文案与校验，规则对齐 app/web/js/views/library.js。
public enum LibraryLogic {
    // MARK: - Filter / Search

    public static func categoryLabel(_ category: String) -> String {
        LibraryCategory.label(for: category)
    }

    /// 周清单仅按 category 过滤；“all”或空串返回全部。
    public static func filterWeekly(_ tracks: [TrackDTO], filter: String) -> [TrackDTO] {
        guard filter != LibraryCategory.all.rawValue, !filter.isEmpty else { return tracks }
        return tracks.filter { $0.category == filter }
    }

    /// 曲库先按 category 过滤，再按搜索词匹配 title / pinyin / lyrics_text（trim 后小写包含）。
    public static func filterTracks(_ tracks: [TrackDTO], filter: String, search: String) -> [TrackDTO] {
        let byCategory = filterWeekly(tracks, filter: filter)
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !query.isEmpty else { return byCategory }
        return byCategory.filter { track in
            track.title.lowercased().contains(query)
                || (track.pinyin ?? "").lowercased().contains(query)
                || track.lyricsText.lowercased().contains(query)
        }
    }

    // MARK: - Weekly order

    /// 交换两个合法 index 对应的 id；index 相同或越界时原样返回。
    public static func swapWeeklyIds(_ ids: [Int], from: Int, to: Int) -> [Int] {
        guard from != to, ids.indices.contains(from), ids.indices.contains(to) else { return ids }
        var result = ids
        result.swapAt(from, to)
        return result
    }

    public static func canMoveUp(index: Int, count: Int) -> Bool {
        count > 0 && index > 0 && index < count
    }

    public static func canMoveDown(index: Int, count: Int) -> Bool {
        count > 0 && index >= 0 && index < count - 1
    }

    // MARK: - Validation

    /// 歌名为空或纯空白时返回“歌名不能为空”，否则返回 nil。
    public static func validateTrackTitle(_ title: String) -> String? {
        title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "歌名不能为空" : nil
    }

    // MARK: - Badges & subtitles

    public static func audioBadgeText(track: TrackDTO, role: String) -> String {
        if let path = track.audioPath, !path.isEmpty {
            return "有音频"
        }
        return "\(role)朗读"
    }

    public static func weeklySubtitle(track: TrackDTO) -> String {
        "已听 \(track.playCount) 遍 · 宝宝开口 \(track.utteranceCount) 次"
    }

    public static func librarySubtitle(track: TrackDTO) -> String {
        let authorPrefix = track.author.isEmpty ? "" : "\(track.author) · "
        var text = "\(authorPrefix)听过 \(track.playCount) 遍 · 开口 \(track.utteranceCount) 次"
        if track.durationSec > 0 {
            text += " · \(formatSeconds(track.durationSec))"
        }
        return text
    }

    public static func canDelete(track: TrackDTO) -> Bool {
        track.sourceType != "tts_only"
    }

    public static func canRecite(track: TrackDTO) -> Bool {
        !track.lyricsText.isEmpty
    }

    /// 与 app/web/js/api.js 的 formatSeconds 一致：向下取整为 m:ss。
    public static func formatSeconds(_ seconds: Double) -> String {
        let safeSeconds = seconds.isFinite ? seconds : 0
        let total = max(0, Int(floor(safeSeconds)))
        let minutes = total / 60
        let remainder = total % 60
        return "\(minutes):\(remainder < 10 ? "0\(remainder)" : "\(remainder)")"
    }

    /// 对齐 PWA：已匹配歌词：<matched_title || fallbackTitle>（时长差 Xs）。
    public static func lyricsSuccessToast(response: LyricsFetchResponse, fallbackTitle: String) -> String {
        let matched = response.matchedTitle ?? ""
        let title = matched.isEmpty ? fallbackTitle : matched
        var text = "已匹配歌词：\(title)"
        if let diff = response.durationDiffSec {
            text += "（时长差 \(formatDurationDiff(diff))s）"
        }
        return text
    }

    /// 对齐 JS 数字模板插值：整数不带 .0（0.0 → "0"，1.5 → "1.5"）。
    private static func formatDurationDiff(_ value: Double) -> String {
        guard value.isFinite else { return "0" }
        if value == value.rounded(), abs(value) < 1e15 {
            return String(Int(value))
        }
        return String(value)
    }
}
