import Foundation

/// 留声机页类型的徽标样式分类，供 UI 映射颜色。
public enum MomentTypeBadgeKind: Equatable, Sendable {
    case autoUtterance
    case manualRecording
}

/// 留声机纯逻辑：文案、格式化与过滤规则，逐项对齐 app/web/js/views/moments.js。
public enum MomentsLogic {
    // MARK: - Formatting

    /// 对齐 api.js formatSeconds：`m:ss`，负数/非有限值按 0 处理。
    public static func formatSeconds(_ seconds: Double) -> String {
        guard seconds.isFinite else { return "0:00" }
        let total = max(0, Int(floor(seconds)))
        let minutes = total / 60
        let remainder = total % 60
        return "\(minutes):\(String(format: "%02d", remainder))"
    }

    /// 概览分钟数展示：整数不补小数位，非整数保留一位（后端已 round 到 1 位）。
    public static func formatMinutes(_ minutes: Double) -> String {
        guard minutes.isFinite, minutes > 0 else { return "0" }
        if minutes == minutes.rounded() {
            return String(Int(minutes))
        }
        return String(format: "%.1f", minutes)
    }

    // MARK: - Moment display

    public static func momentTitle(moment: MomentDTO) -> String {
        let title = (moment.trackTitle ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return title.isEmpty ? "宝宝语音片段" : "《\(title)》"
    }

    public static func momentTypeLabel(moment: MomentDTO) -> String {
        switch moment.momentType {
        case "auto_utterance":
            return "自动开口抓拍"
        case "manual_recording":
            return "家长手动录音"
        default:
            return "家长手动录音"
        }
    }

    public static func momentTypeBadgeKind(moment: MomentDTO) -> MomentTypeBadgeKind {
        moment.momentType == "auto_utterance" ? .autoUtterance : .manualRecording
    }

    public static func momentSubtitle(moment: MomentDTO) -> String {
        var text = moment.recordedAt
        if moment.durationSec > 0 {
            text += " · \(formatSeconds(moment.durationSec))"
        }
        if !moment.transcript.isEmpty {
            text += " · 识别：“\(moment.transcript)”"
        }
        return text
    }

    public static func hasAudioClip(moment: MomentDTO) -> Bool {
        guard let path = moment.audioClipPath else { return false }
        return !path.isEmpty
    }

    // MARK: - Recording card

    public static func recordingHint(isRecording: Bool) -> String {
        if isRecording {
            return "正在录制宝宝原声... 念完后点“结束并保存”，或静默 4.5 秒自动保存。"
        }
        return "也可以直接对白猫说“下面背一下《咏鹅》”或“录一下《小燕子》”触发录音。"
    }

    public static func recordButtonTitle(isRecording: Bool) -> String {
        isRecording ? "⏹️ 结束并保存" : "🔴 开始录宝宝"
    }

    /// 曲目 Picker 显示标题：nil 为空选项“自动识别曲目（不指定）”，否则《标题》。
    public static func trackPickerTitle(track: TrackDTO?) -> String {
        guard let track else { return "自动识别曲目（不指定）" }
        return "《\(track.title)》"
    }

    // MARK: - Stats card

    public static let maxTopTrackBadges = 8

    public static func visibleTopTracks(_ tracks: [TopTrackDTO], limit: Int = MomentsLogic.maxTopTrackBadges) -> [TopTrackDTO] {
        guard limit > 0 else { return [] }
        return Array(tracks.prefix(limit))
    }

    public static func statsTopTrackBadge(track: TopTrackDTO) -> String {
        "\(track.title) · 听\(track.playCount)遍 / 开口\(track.utteranceCount)次"
    }

    public static let statsEmptyHint = "播完第一首古诗或儿歌后，这里会自动统计每首听过几遍。"
    public static let momentsEmptyHint = "还没有留声记录。当宝宝开口念“鹅鹅鹅”或家长点上方“开始录宝宝”时，原声会自动珍藏在这里。"

    // MARK: - Timeline controls

    public static func filterToggleTitle(starredOnly: Bool) -> String {
        starredOnly ? "⭐ 只看珍藏" : "☆ 全部片段"
    }

    public static let deleteConfirmMessage = "确定删除这条成长留声记录吗？"
}
