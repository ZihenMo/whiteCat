import XCTest
@testable import BaiMaoCore

final class LyricsParserTests: XCTestCase {
    func testParseMultipleTimeTagsPerLine() {
        let lines = LyricsParser.parseLrcLines("[00:01.00][00:05.50]你好\n[00:10]再见")
        XCTAssertEqual(lines.count, 3)
        XCTAssertEqual(lines[0].time, 1.0, accuracy: 0.0001)
        XCTAssertEqual(lines[0].text, "你好")
        XCTAssertEqual(lines[1].time, 5.5, accuracy: 0.0001)
        XCTAssertEqual(lines[1].text, "你好")
        XCTAssertEqual(lines[2].time, 10.0, accuracy: 0.0001)
        XCTAssertEqual(lines[2].text, "再见")
    }

    func testParseFractionFormats() {
        let lines = LyricsParser.parseLrcLines("[01:02.3]A\n[01:02.34]B\n[001:02.345]C\n[00:00.00]前奏")
        XCTAssertEqual(lines.count, 4)
        XCTAssertEqual(lines[0].text, "前奏")
        XCTAssertEqual(lines[0].time, 0.0, accuracy: 0.0001)
        XCTAssertEqual(lines[1].time, 62.3, accuracy: 0.0001)
        XCTAssertEqual(lines[2].time, 62.34, accuracy: 0.0001)
        XCTAssertEqual(lines[3].time, 62.345, accuracy: 0.0001)
    }

    func testParseSortsOutOfOrderLinesStably() {
        let lines = LyricsParser.parseLrcLines("[00:10]B\n[00:02]A\n[00:02]A2")
        XCTAssertEqual(lines.map(\.text), ["A", "A2", "B"])
        XCTAssertEqual(lines.map(\.time), [2.0, 2.0, 10.0])
    }

    func testParseSkipsEmptyTextAndLinesWithoutTimeTags() {
        let lines = LyricsParser.parseLrcLines("无时间标签\n[00:01.00]\n[00:02.00] 有效 \n[00:03.00]   ")
        XCTAssertEqual(lines.count, 1)
        XCTAssertEqual(lines[0].text, "有效")
        XCTAssertEqual(lines[0].time, 2.0, accuracy: 0.0001)
    }

    func testParseStripsAllTagsFromTextAndHandlesCRLF() {
        let lines = LyricsParser.parseLrcLines("[00:01]你[00:03]好\r\n[00:04]世界\r\n")
        XCTAssertEqual(lines.count, 3)
        XCTAssertEqual(lines.map(\.text), ["你好", "你好", "世界"])
        XCTAssertEqual(lines.map(\.time), [1.0, 3.0, 4.0])
    }

    func testParseEmptyRawReturnsEmpty() {
        XCTAssertEqual(LyricsParser.parseLrcLines(""), [])
        XCTAssertEqual(LyricsParser.parseLrcLines("纯文本没有时间"), [])
    }

    func testSyncedViewReturnsNilWithoutTrackOrLyrics() {
        XCTAssertNil(LyricsParser.syncedView(track: nil, positionSec: 0))
        let empty = TrackDTO(title: "空", lyricsText: "")
        XCTAssertNil(LyricsParser.syncedView(track: empty, positionSec: 0))
        let whitespace = TrackDTO(title: "空", lyricsText: "   \n\t  ")
        XCTAssertNil(LyricsParser.syncedView(track: whitespace, positionSec: 0))
    }

    func testSyncedViewHeaderIncludesAuthorWhenPresent() {
        let withAuthor = TrackDTO(title: "小星星", author: "佚名", lyricsText: "[00:00]一闪一闪")
        let view = LyricsParser.syncedView(track: withAuthor, positionSec: 0)
        XCTAssertEqual(view?.header, "小星星 · 佚名")

        let withoutAuthor = TrackDTO(title: "小星星", author: "", lyricsText: "[00:00]一闪一闪")
        let plainView = LyricsParser.syncedView(track: withoutAuthor, positionSec: 0)
        XCTAssertEqual(plainView?.header, "小星星")
    }

    func testSyncedViewUsesQuarterSecondOffsetAndShowsNextLine() {
        let track = TrackDTO(
            title: "歌",
            author: "人",
            lyricsText: "[00:01.00]第一句\n[00:01.25]第二句\n[00:05.00]第三句"
        )
        // position 0.99 + 0.25 = 1.24 → 命中的仍是第一句。
        let beforeBoundary = LyricsParser.syncedView(track: track, positionSec: 0.99)
        XCTAssertEqual(beforeBoundary, SyncedLyricView(header: "歌 · 人", current: "第一句", next: "第二句"))

        // position 1.00 + 0.25 = 1.25 → 命中第二句（<= 边界）。
        let atBoundary = LyricsParser.syncedView(track: track, positionSec: 1.0)
        XCTAssertEqual(atBoundary, SyncedLyricView(header: "歌 · 人", current: "第二句", next: "第三句"))

        // 越界位置 → 最后一句，next 为空。
        let beyond = LyricsParser.syncedView(track: track, positionSec: 999)
        XCTAssertEqual(beyond, SyncedLyricView(header: "歌 · 人", current: "第三句", next: ""))

        // 位置早于第一句 → 默认第一句（对齐 PWA activeIdx 初始为 0）。
        let beforeFirst = LyricsParser.syncedView(track: track, positionSec: 0)
        XCTAssertEqual(beforeFirst, SyncedLyricView(header: "歌 · 人", current: "第一句", next: "第二句"))
    }

    func testSyncedViewNegativeAndNonFinitePositionFallBackToFirstLine() {
        let track = TrackDTO(title: "歌", lyricsText: "[00:01.00]第一句\n[00:05.00]第二句")
        let negative = LyricsParser.syncedView(track: track, positionSec: -10)
        XCTAssertEqual(negative?.current, "第一句")
        XCTAssertEqual(negative?.next, "第二句")

        let nonFinite = LyricsParser.syncedView(track: track, positionSec: .nan)
        XCTAssertEqual(nonFinite?.current, "第一句")
        XCTAssertEqual(nonFinite?.next, "第二句")
    }

    func testSyncedViewPlainTextFallbackPrefixes72Characters() {
        let poem = TrackDTO(title: "静夜思", author: "李白", lyricsText: "  床前明月光，疑是地上霜。举头望明月，低头思故乡。  ")
        let view = LyricsParser.syncedView(track: poem, positionSec: 0)
        XCTAssertEqual(view?.header, "静夜思 · 李白")
        XCTAssertEqual(view?.current, "床前明月光，疑是地上霜。举头望明月，低头思故乡。")
        XCTAssertEqual(view?.next, "")

        let longText = String(repeating: "字", count: 100)
        let longTrack = TrackDTO(title: "长", lyricsText: longText)
        let longView = LyricsParser.syncedView(track: longTrack, positionSec: 0)
        XCTAssertEqual(longView?.current.count, 72)
        XCTAssertEqual(longView?.current, String(longText.prefix(72)))
        XCTAssertEqual(longView?.next, "")
    }
}
