import XCTest
@testable import BaiMaoCore

final class LibraryLogicTests: XCTestCase {
    private func makeTrack(
        id: Int = 1,
        title: String = "小星星",
        category: String = "song",
        author: String = "",
        lyricsText: String = "",
        audioPath: String? = nil,
        durationSec: Double = 0,
        sourceType: String = "local",
        playCount: Int = 0,
        utteranceCount: Int = 0,
        inWeekly: Bool? = nil,
        position: Int? = nil,
        pinyin: String? = nil
    ) -> TrackDTO {
        TrackDTO(
            id: id,
            title: title,
            category: category,
            author: author,
            lyricsText: lyricsText,
            audioPath: audioPath,
            durationSec: durationSec,
            sourceType: sourceType,
            playCount: playCount,
            utteranceCount: utteranceCount,
            inWeekly: inWeekly,
            position: position,
            pinyin: pinyin
        )
    }

    // MARK: - Category labels

    func testCategoryTabsAndLabelsMatchPWA() {
        XCTAssertEqual(LibraryCategory.tabs.map(\.rawValue), ["all", "song", "poem", "story", "music"])
        XCTAssertEqual(LibraryCategory.tabs.map(\.label), ["全部", "儿歌", "诗词", "故事", "歌曲"])
        XCTAssertEqual(LibraryCategory.all.label, "全部")
        XCTAssertEqual(LibraryCategory.song.label, "儿歌")
        XCTAssertEqual(LibraryCategory.poem.label, "诗词")
        XCTAssertEqual(LibraryCategory.story.label, "故事")
        XCTAssertEqual(LibraryCategory.music.label, "歌曲")
    }

    func testCategoryLabelFallsBackToErgeForUnknownOrEmpty() {
        XCTAssertEqual(LibraryLogic.categoryLabel("song"), "儿歌")
        XCTAssertEqual(LibraryLogic.categoryLabel("poem"), "诗词")
        XCTAssertEqual(LibraryLogic.categoryLabel("story"), "故事")
        XCTAssertEqual(LibraryLogic.categoryLabel("music"), "歌曲")
        XCTAssertEqual(LibraryLogic.categoryLabel(""), "儿歌")
        XCTAssertEqual(LibraryLogic.categoryLabel("unknown"), "儿歌")
    }

    // MARK: - Filtering

    func testFilterWeeklyOnlyFiltersByCategory() {
        let tracks = [
            makeTrack(id: 1, title: "小星星", category: "song"),
            makeTrack(id: 2, title: "咏鹅", category: "poem"),
            makeTrack(id: 3, title: "龟兔赛跑", category: "story"),
            makeTrack(id: 4, title: "卡农", category: "music"),
        ]

        XCTAssertEqual(LibraryLogic.filterWeekly(tracks, filter: "all").map(\.id), [1, 2, 3, 4])
        XCTAssertEqual(LibraryLogic.filterWeekly(tracks, filter: "").map(\.id), [1, 2, 3, 4])
        XCTAssertEqual(LibraryLogic.filterWeekly(tracks, filter: "song").map(\.id), [1])
        XCTAssertEqual(LibraryLogic.filterWeekly(tracks, filter: "poem").map(\.id), [2])
        XCTAssertEqual(LibraryLogic.filterWeekly(tracks, filter: "story").map(\.id), [3])
        XCTAssertEqual(LibraryLogic.filterWeekly(tracks, filter: "music").map(\.id), [4])
        XCTAssertEqual(LibraryLogic.filterWeekly(tracks, filter: "other").map(\.id), [])
    }

    func testFilterTracksMatchesTitlePinyinAndLyricsCaseInsensitively() {
        let tracks = [
            makeTrack(id: 1, title: "Little Star", category: "song", lyricsText: "Twinkle twinkle", pinyin: "xiao xing xing"),
            makeTrack(id: 2, title: "咏鹅", category: "poem", lyricsText: "鹅鹅鹅，曲项向天歌", pinyin: "YONG E"),
            makeTrack(id: 3, title: "龟兔赛跑", category: "story", author: "伊索", lyricsText: ""),
        ]

        // 标题大小写不敏感。
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "little").map(\.id), [1])
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "STAR").map(\.id), [1])
        // 拼音大小写不敏感。
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "yong e").map(\.id), [2])
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "Xing Xing").map(\.id), [1])
        // 诗句匹配。
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "鹅鹅鹅").map(\.id), [2])
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "twinkle").map(\.id), [1])
        // 不额外匹配 author。
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "伊索").map(\.id), [])
    }

    func testFilterTracksTrimsSearchAndHandlesEmptyQuery() {
        let tracks = [
            makeTrack(id: 1, title: "咏鹅", category: "poem", lyricsText: "鹅鹅鹅"),
            makeTrack(id: 2, title: "静夜思", category: "poem", lyricsText: "床前明月光"),
            makeTrack(id: 3, title: "小星星", category: "song"),
        ]

        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "").map(\.id), [1, 2, 3])
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "   \n").map(\.id), [1, 2, 3])
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "  鹅鹅鹅  ").map(\.id), [1])
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "nothing").map(\.id), [])
        // 分类与搜索同时生效。
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "song", search: "鹅").map(\.id), [])
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "poem", search: "鹅").map(\.id), [1])
        // nil pinyin 不崩溃。
        XCTAssertEqual(LibraryLogic.filterTracks(tracks, filter: "all", search: "xiao").map(\.id), [])
    }

    // MARK: - Weekly order

    func testSwapWeeklyIdsSwapsValidIndicesAndKeepsInvalidUnchanged() {
        let ids = [10, 20, 30]
        XCTAssertEqual(LibraryLogic.swapWeeklyIds(ids, from: 0, to: 1), [20, 10, 30])
        XCTAssertEqual(LibraryLogic.swapWeeklyIds(ids, from: 1, to: 2), [10, 30, 20])
        XCTAssertEqual(LibraryLogic.swapWeeklyIds(ids, from: 1, to: 1), [10, 20, 30])
        XCTAssertEqual(LibraryLogic.swapWeeklyIds(ids, from: -1, to: 0), [10, 20, 30])
        XCTAssertEqual(LibraryLogic.swapWeeklyIds(ids, from: 0, to: 3), [10, 20, 30])
        XCTAssertEqual(LibraryLogic.swapWeeklyIds([], from: 0, to: 1), [])
    }

    func testCanMoveUpAndDownAtBoundaries() {
        XCTAssertFalse(LibraryLogic.canMoveUp(index: 0, count: 3))
        XCTAssertTrue(LibraryLogic.canMoveUp(index: 1, count: 3))
        XCTAssertTrue(LibraryLogic.canMoveUp(index: 2, count: 3))
        XCTAssertFalse(LibraryLogic.canMoveUp(index: 3, count: 3))

        XCTAssertTrue(LibraryLogic.canMoveDown(index: 0, count: 3))
        XCTAssertTrue(LibraryLogic.canMoveDown(index: 1, count: 3))
        XCTAssertFalse(LibraryLogic.canMoveDown(index: 2, count: 3))
        XCTAssertFalse(LibraryLogic.canMoveDown(index: -1, count: 3))

        XCTAssertFalse(LibraryLogic.canMoveUp(index: 0, count: 1))
        XCTAssertFalse(LibraryLogic.canMoveDown(index: 0, count: 1))
        XCTAssertFalse(LibraryLogic.canMoveUp(index: 0, count: 0))
        XCTAssertFalse(LibraryLogic.canMoveDown(index: 0, count: 0))
    }

    // MARK: - Validation

    func testValidateTrackTitleRejectsEmptyAndWhitespaceOnly() {
        XCTAssertEqual(LibraryLogic.validateTrackTitle(""), "歌名不能为空")
        XCTAssertEqual(LibraryLogic.validateTrackTitle("   "), "歌名不能为空")
        XCTAssertEqual(LibraryLogic.validateTrackTitle("\n\t "), "歌名不能为空")
        XCTAssertNil(LibraryLogic.validateTrackTitle("小星星"))
        XCTAssertNil(LibraryLogic.validateTrackTitle("  小星星  "))
    }

    // MARK: - Badges & subtitles

    func testAudioBadgeTextUsesAudioPathOrRoleFallback() {
        let withAudio = makeTrack(audioPath: "/data/assets/a.mp3")
        XCTAssertEqual(LibraryLogic.audioBadgeText(track: withAudio, role: "白猫"), "有音频")
        let emptyPath = makeTrack(audioPath: "")
        XCTAssertEqual(LibraryLogic.audioBadgeText(track: emptyPath, role: "白猫"), "白猫朗读")
        let nilPath = makeTrack(audioPath: nil)
        XCTAssertEqual(LibraryLogic.audioBadgeText(track: nilPath, role: "小白"), "小白朗读")
    }

    func testWeeklySubtitle() {
        let track = makeTrack(playCount: 8, utteranceCount: 2)
        XCTAssertEqual(LibraryLogic.weeklySubtitle(track: track), "已听 8 遍 · 宝宝开口 2 次")
        let zero = makeTrack(playCount: 0, utteranceCount: 0)
        XCTAssertEqual(LibraryLogic.weeklySubtitle(track: zero), "已听 0 遍 · 宝宝开口 0 次")
    }

    func testLibrarySubtitleWithAuthorDurationAndEmptyAuthor() {
        let full = makeTrack(author: "佚名", durationSec: 65, playCount: 5, utteranceCount: 3)
        XCTAssertEqual(LibraryLogic.librarySubtitle(track: full), "佚名 · 听过 5 遍 · 开口 3 次 · 1:05")

        let noAuthor = makeTrack(author: "", durationSec: 0, playCount: 1, utteranceCount: 0)
        XCTAssertEqual(LibraryLogic.librarySubtitle(track: noAuthor), "听过 1 遍 · 开口 0 次")

        let noDuration = makeTrack(author: "骆宾王", durationSec: 0, playCount: 2, utteranceCount: 1)
        XCTAssertEqual(LibraryLogic.librarySubtitle(track: noDuration), "骆宾王 · 听过 2 遍 · 开口 1 次")

        let fractional = makeTrack(author: "", durationSec: 0.9, playCount: 0, utteranceCount: 0)
        XCTAssertEqual(LibraryLogic.librarySubtitle(track: fractional), "听过 0 遍 · 开口 0 次 · 0:00")
    }

    func testCanDeleteAndCanRecite() {
        XCTAssertTrue(LibraryLogic.canDelete(track: makeTrack(sourceType: "local")))
        XCTAssertTrue(LibraryLogic.canDelete(track: makeTrack(sourceType: "bilibili_cache")))
        XCTAssertFalse(LibraryLogic.canDelete(track: makeTrack(sourceType: "tts_only")))

        XCTAssertTrue(LibraryLogic.canRecite(track: makeTrack(lyricsText: "床前明月光")))
        XCTAssertFalse(LibraryLogic.canRecite(track: makeTrack(lyricsText: "")))
    }

    // MARK: - Formatting

    func testFormatSecondsMatchesPWA() {
        XCTAssertEqual(LibraryLogic.formatSeconds(0), "0:00")
        XCTAssertEqual(LibraryLogic.formatSeconds(5), "0:05")
        XCTAssertEqual(LibraryLogic.formatSeconds(59.9), "0:59")
        XCTAssertEqual(LibraryLogic.formatSeconds(60), "1:00")
        XCTAssertEqual(LibraryLogic.formatSeconds(65), "1:05")
        XCTAssertEqual(LibraryLogic.formatSeconds(125.7), "2:05")
        XCTAssertEqual(LibraryLogic.formatSeconds(-3), "0:00")
        XCTAssertEqual(LibraryLogic.formatSeconds(.nan), "0:00")
        XCTAssertEqual(LibraryLogic.formatSeconds(.infinity), "0:00")
    }

    func testLyricsSuccessToast() {
        let withDiff = LyricsFetchResponse(ok: true, matchedTitle: "小星星", durationDiffSec: 0.5)
        XCTAssertEqual(
            LibraryLogic.lyricsSuccessToast(response: withDiff, fallbackTitle: "备用名"),
            "已匹配歌词：小星星（时长差 0.5s）"
        )

        let noDiff = LyricsFetchResponse(ok: true, matchedTitle: "小星星", durationDiffSec: nil)
        XCTAssertEqual(
            LibraryLogic.lyricsSuccessToast(response: noDiff, fallbackTitle: "备用名"),
            "已匹配歌词：小星星"
        )

        let fallback = LyricsFetchResponse(ok: true, matchedTitle: nil, durationDiffSec: 2)
        XCTAssertEqual(
            LibraryLogic.lyricsSuccessToast(response: fallback, fallbackTitle: "备用名"),
            "已匹配歌词：备用名（时长差 2s）"
        )

        let emptyMatched = LyricsFetchResponse(ok: true, matchedTitle: "", durationDiffSec: 0)
        XCTAssertEqual(
            LibraryLogic.lyricsSuccessToast(response: emptyMatched, fallbackTitle: "备用名"),
            "已匹配歌词：备用名（时长差 0s）"
        )
    }
}
