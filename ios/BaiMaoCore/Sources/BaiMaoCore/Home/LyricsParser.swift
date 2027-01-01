import Foundation

/// 一条带时间标签的歌词行。
public struct LyricLine: Equatable, Sendable {
    public let time: TimeInterval
    public let text: String

    public init(time: TimeInterval, text: String) {
        self.time = time
        self.text = text
    }
}

/// 歌词条两行展示视图：当前句 + 下一句。
public struct SyncedLyricView: Equatable, Sendable {
    public let header: String
    public let current: String
    public let next: String

    public init(header: String, current: String, next: String) {
        self.header = header
        self.current = current
        self.next = next
    }
}

/// LRC 解析与同步高亮，逐条对齐 app/web/js/views/home.js 的 parseLrcLines / getSyncedLyricView。
public enum LyricsParser {
    /// 高亮偏移：与 PWA 一致，用 position + 0.25s 选择当前句。
    public static let highlightOffsetSec: TimeInterval = 0.25
    /// 纯文本无时间标签歌词的当前句前缀长度。
    public static let plainTextPrefixLength = 72

    private static let timeTagRegex: NSRegularExpression = {
        // 与 home.js 的 /\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]/g 一致。
        let pattern = "\\[(\\d{1,3}):(\\d{2})(?:\\.(\\d{1,3}))?\\]"
        return try! NSRegularExpression(pattern: pattern)
    }()

    /// 解析多行 LRC：支持一行多个时间标签；跳过无时间标签与去标签后为空的行；按时间升序（同时间保持原顺序）。
    public static func parseLrcLines(_ raw: String) -> [LyricLine] {
        guard !raw.isEmpty else { return [] }
        let lines = splitLines(raw)
        var collected: [(time: TimeInterval, text: String, order: Int)] = []
        var order = 0
        let regex = timeTagRegex

        for line in lines {
            let nsLine = line as NSString
            let fullRange = NSRange(location: 0, length: nsLine.length)
            let matches = regex.matches(in: line, range: fullRange)
            guard !matches.isEmpty else { continue }

            var times: [TimeInterval] = []
            times.reserveCapacity(matches.count)
            for match in matches {
                let minutes = Int(nsLine.substring(with: match.range(at: 1))) ?? 0
                let seconds = Int(nsLine.substring(with: match.range(at: 2))) ?? 0
                let fracRange = match.range(at: 3)
                let frac: String
                if fracRange.location != NSNotFound {
                    frac = nsLine.substring(with: fracRange)
                } else {
                    frac = "0"
                }
                let ms = Int(String((frac + "000").prefix(3))) ?? 0
                times.append(TimeInterval(minutes * 60 + seconds) + TimeInterval(ms) / 1000)
            }

            let text = regex
                .stringByReplacingMatches(in: line, range: fullRange, withTemplate: "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty else { continue }

            for time in times {
                collected.append((time: time, text: text, order: order))
                order += 1
            }
        }

        collected.sort { lhs, rhs in
            if lhs.time == rhs.time {
                return lhs.order < rhs.order
            }
            return lhs.time < rhs.time
        }
        return collected.map { LyricLine(time: $0.time, text: $0.text) }
    }

    /// 根据播放位置计算歌词条视图；无歌词/空文本返回 nil。
    public static func syncedView(track: TrackDTO?, positionSec: Double) -> SyncedLyricView? {
        guard let track else { return nil }
        let raw = track.lyricsText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else { return nil }

        let authorSuffix = track.author.isEmpty ? "" : " · \(track.author)"
        let header = "\(track.title)\(authorSuffix)"

        let parsed = parseLrcLines(raw)
        if !parsed.isEmpty {
            let basePosition = positionSec.isFinite ? positionSec : 0
            let position = basePosition + highlightOffsetSec
            var activeIndex = 0
            for (index, line) in parsed.enumerated() {
                if line.time <= position {
                    activeIndex = index
                } else {
                    break
                }
            }
            let current = parsed[activeIndex].text
            let next = activeIndex + 1 < parsed.count ? parsed[activeIndex + 1].text : ""
            return SyncedLyricView(header: header, current: current, next: next)
        }

        let current = String(raw.prefix(plainTextPrefixLength))
        return SyncedLyricView(header: header, current: current, next: "")
    }

    private static func splitLines(_ raw: String) -> [String] {
        // 对齐 /\r?\n/：按 \n 切分并去掉行尾 \r。
        raw.components(separatedBy: "\n").map { line in
            if line.hasSuffix("\r") {
                return String(line.dropLast())
            }
            return line
        }
    }
}
