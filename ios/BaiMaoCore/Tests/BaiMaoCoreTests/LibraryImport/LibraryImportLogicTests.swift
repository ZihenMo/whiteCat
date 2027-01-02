import XCTest
@testable import BaiMaoCore

final class LibraryImportLogicTests: XCTestCase {
    // MARK: - Categories

    func testImportCategoriesMatchPWAAndDefaultIsSong() {
        XCTAssertEqual(LibraryImportLogic.importCategories.map(\.rawValue), ["song", "poem", "story", "music"])
        XCTAssertEqual(LibraryImportLogic.importCategories.map(\.label), ["儿歌", "诗词", "故事", "歌曲"])
        XCTAssertEqual(LibraryImportLogic.importCategories.map(\.id), ["song", "poem", "story", "music"])
        XCTAssertEqual(LibraryImportLogic.defaultImportCategory, "song")
    }

    // MARK: - Candidate import title

    func testCandidateImportTitleUsesTrimmedQueryOrFallsBackToCandidateTitle() {
        let candidate = BilibiliCandidateDTO(title: "候选标题", url: "https://b23.tv/x", durationSec: 10)
        XCTAssertEqual(LibraryImportLogic.candidateImportTitle(candidate: candidate, query: " 小燕子 "), "小燕子")
        XCTAssertEqual(LibraryImportLogic.candidateImportTitle(candidate: candidate, query: ""), "候选标题")
        XCTAssertEqual(LibraryImportLogic.candidateImportTitle(candidate: candidate, query: "   \n\t"), "候选标题")
    }

    // MARK: - Direct import request

    func testDirectImportRequestRejectsEmptyOrWhitespaceURL() {
        XCTAssertNil(LibraryImportLogic.directImportRequest(url: "", category: "song"))
        XCTAssertNil(LibraryImportLogic.directImportRequest(url: "   \n", category: "poem"))
    }

    func testDirectImportRequestTrimsURLAndForcesWeeklyTrue() {
        let request = LibraryImportLogic.directImportRequest(
            url: "  https://www.bilibili.com/video/BV1xx  ",
            category: "poem"
        )
        XCTAssertEqual(
            request,
            DirectImportRequest(
                url: "https://www.bilibili.com/video/BV1xx",
                title: nil,
                category: "poem",
                addToWeekly: true
            )
        )
    }

    // MARK: - Toasts

    func testSearchCandidatesToastOnlyShowsWhenEmpty() {
        XCTAssertEqual(LibraryImportLogic.searchCandidatesToast(count: 0), "未找到符合儿童安全过滤的结果")
        XCTAssertNil(LibraryImportLogic.searchCandidatesToast(count: 1))
        XCTAssertNil(LibraryImportLogic.searchCandidatesToast(count: 6))
    }

    func testAllToastCopiesMatchPWA() {
        XCTAssertEqual(LibraryImportLogic.missingQueryToast, "请输入搜索关键词")
        XCTAssertEqual(LibraryImportLogic.missingURLToast, "请先粘贴链接")
        XCTAssertEqual(LibraryImportLogic.searchProgressToast, "正在搜索 B站儿童音频...")
        XCTAssertEqual(LibraryImportLogic.directImportProgressToast, "正在下载并做护耳响度标准化，请稍候...")
        XCTAssertEqual(LibraryImportLogic.candidateImportSuccessToast(), "已标准化缓存并加入本周清单")
        XCTAssertEqual(LibraryImportLogic.directImportSuccessToast(title: "小星星"), "导入成功：《小星星》")
        XCTAssertEqual(LibraryImportLogic.uploadSuccessToast(createdCount: 0), "成功入库 0 首音频")
        XCTAssertEqual(LibraryImportLogic.uploadSuccessToast(createdCount: 3), "成功入库 3 首音频")
        XCTAssertEqual(LibraryImportLogic.scanSuccessToast(added: 0), "扫描完成，新发现 0 首音频")
        XCTAssertEqual(LibraryImportLogic.scanSuccessToast(added: 2), "扫描完成，新发现 2 首音频")
        XCTAssertEqual(LibraryImportLogic.uploadFilesDescription(count: 1), "正在上传 1 个音频...")
        XCTAssertEqual(LibraryImportLogic.uploadFilesDescription(count: 4), "正在上传 4 个音频...")
        XCTAssertEqual(LibraryImportLogic.unsupportedUploadFormatToast(filename: "a.txt"), "不支持的音频格式：a.txt")
        XCTAssertEqual(LibraryImportLogic.unsupportedUploadFormatToast(filename: ""), "不支持的音频格式")
    }

    // MARK: - Allowed extensions & filenames

    func testAllowedAudioExtensionsMatchPWAAcceptList() {
        XCTAssertEqual(
            LibraryImportLogic.allowedAudioExtensions,
            ["mp3", "m4a", "wav", "flac", "ogg", "opus", "aac"]
        )
    }

    func testIsAllowedAudioIsCaseInsensitiveAndRejectsOthers() {
        for ext in LibraryImportLogic.allowedAudioExtensions {
            XCTAssertTrue(LibraryImportLogic.isAllowedAudio(filename: "song.\(ext)"))
            XCTAssertTrue(LibraryImportLogic.isAllowedAudio(filename: "SONG.\(ext.uppercased())"))
        }
        XCTAssertTrue(LibraryImportLogic.isAllowedAudio(filename: "咏鹅.Mp3"))
        XCTAssertFalse(LibraryImportLogic.isAllowedAudio(filename: "song.txt"))
        XCTAssertFalse(LibraryImportLogic.isAllowedAudio(filename: "song.mp3.bak"))
        XCTAssertFalse(LibraryImportLogic.isAllowedAudio(filename: "song"))
        XCTAssertFalse(LibraryImportLogic.isAllowedAudio(filename: ".mp3"))
        XCTAssertFalse(LibraryImportLogic.isAllowedAudio(filename: ""))
    }

    func testSanitizeUploadFilenameTakesLastPathComponent() {
        XCTAssertEqual(LibraryImportLogic.sanitizeUploadFilename(path: "/var/mobile/a/咏鹅.MP3"), "咏鹅.MP3")
        XCTAssertEqual(LibraryImportLogic.sanitizeUploadFilename(path: "relative/dir/b.wav"), "b.wav")
        XCTAssertEqual(LibraryImportLogic.sanitizeUploadFilename(path: "plain.m4a"), "plain.m4a")
    }

    func testAllowedAudioURLsFiltersByExtensionAndPreservesOrder() {
        let urls = [
            URL(fileURLWithPath: "/tmp/a.mp3"),
            URL(fileURLWithPath: "/tmp/notes.txt"),
            URL(fileURLWithPath: "/tmp/B.FLAC"),
            URL(fileURLWithPath: "/tmp/c"),
        ]
        XCTAssertEqual(
            LibraryImportLogic.allowedAudioURLs(from: urls).map(\.lastPathComponent),
            ["a.mp3", "B.FLAC"]
        )
    }

    func testUploadedFilePartSanitizesAndValidatesExtension() {
        let data = Data([0x01, 0x02])
        let part = LibraryImportLogic.uploadedFilePart(
            filename: "/tmp/dir/咏鹅.mp3",
            data: data,
            contentType: "audio/mpeg"
        )
        XCTAssertEqual(part, UploadedFilePart(filename: "咏鹅.mp3", data: data, contentType: "audio/mpeg"))

        let noContentType = LibraryImportLogic.uploadedFilePart(filename: "a.wav", data: data)
        XCTAssertEqual(noContentType, UploadedFilePart(filename: "a.wav", data: data, contentType: nil))
        XCTAssertNil(LibraryImportLogic.uploadedFilePart(filename: "/tmp/a.txt", data: data))
    }

    func testUploadedFilePartsReadsAllowedURLsInOrderAndSkipsInvalid() throws {
        let allowed = [
            URL(fileURLWithPath: "/tmp/a.mp3"),
            URL(fileURLWithPath: "/tmp/b.txt"),
            URL(fileURLWithPath: "/tmp/c.OPUS"),
        ]
        var readPaths: [String] = []
        let parts = try LibraryImportLogic.uploadedFileParts(from: allowed) { url in
            readPaths.append(url.lastPathComponent)
            return Data(url.lastPathComponent.utf8)
        }

        XCTAssertEqual(readPaths, ["a.mp3", "c.OPUS"])
        XCTAssertEqual(parts.map(\.filename), ["a.mp3", "c.OPUS"])
        XCTAssertEqual(parts.map(\.data), [Data("a.mp3".utf8), Data("c.OPUS".utf8)])
    }

    func testUploadedFilePartsPropagatesReadError() {
        let urls = [URL(fileURLWithPath: "/tmp/missing.mp3")]
        struct ReadFailure: Error {}
        XCTAssertThrowsError(
            try LibraryImportLogic.uploadedFileParts(from: urls) { _ in throw ReadFailure() }
        ) { error in
            XCTAssertTrue(error is ReadFailure)
        }
    }

    // MARK: - Candidate subtitle

    func testCandidateSubtitleFormatsDurationAndOptionalUploader() {
        let withUploader = BilibiliCandidateDTO(title: "t", url: "u", durationSec: 125.7, uploader: "儿歌多多")
        XCTAssertEqual(LibraryImportLogic.candidateSubtitle(candidate: withUploader), "时长 2:05 · 儿歌多多")

        let noUploader = BilibiliCandidateDTO(title: "t", url: "u", durationSec: 65, uploader: nil)
        XCTAssertEqual(LibraryImportLogic.candidateSubtitle(candidate: noUploader), "时长 1:05")

        let emptyUploader = BilibiliCandidateDTO(title: "t", url: "u", durationSec: 0, uploader: "")
        XCTAssertEqual(LibraryImportLogic.candidateSubtitle(candidate: emptyUploader), "时长 0:00")

        let fractional = BilibiliCandidateDTO(title: "t", url: "u", durationSec: 59.9, uploader: "A")
        XCTAssertEqual(LibraryImportLogic.candidateSubtitle(candidate: fractional), "时长 0:59 · A")

        let invalidDuration = BilibiliCandidateDTO(title: "t", url: "u", durationSec: .nan, uploader: "A")
        XCTAssertEqual(LibraryImportLogic.candidateSubtitle(candidate: invalidDuration), "时长 0:00 · A")
    }
}
