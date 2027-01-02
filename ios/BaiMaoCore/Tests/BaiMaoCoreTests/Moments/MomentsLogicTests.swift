import XCTest
@testable import BaiMaoCore

final class MomentsLogicTests: XCTestCase {
    // MARK: - formatSeconds

    func testFormatSecondsMatchesPWA() {
        XCTAssertEqual(MomentsLogic.formatSeconds(0), "0:00")
        XCTAssertEqual(MomentsLogic.formatSeconds(4.2), "0:04")
        XCTAssertEqual(MomentsLogic.formatSeconds(59.9), "0:59")
        XCTAssertEqual(MomentsLogic.formatSeconds(60), "1:00")
        XCTAssertEqual(MomentsLogic.formatSeconds(61.9), "1:01")
        XCTAssertEqual(MomentsLogic.formatSeconds(3600), "60:00")
    }

    func testFormatSecondsHandlesNegativeAndNonFinite() {
        XCTAssertEqual(MomentsLogic.formatSeconds(-5), "0:00")
        XCTAssertEqual(MomentsLogic.formatSeconds(.nan), "0:00")
        XCTAssertEqual(MomentsLogic.formatSeconds(.infinity), "0:00")
        XCTAssertEqual(MomentsLogic.formatSeconds(-.infinity), "0:00")
    }

    func testFormatMinutes() {
        XCTAssertEqual(MomentsLogic.formatMinutes(0), "0")
        XCTAssertEqual(MomentsLogic.formatMinutes(12), "12")
        XCTAssertEqual(MomentsLogic.formatMinutes(12.5), "12.5")
        XCTAssertEqual(MomentsLogic.formatMinutes(-3), "0")
        XCTAssertEqual(MomentsLogic.formatMinutes(.nan), "0")
    }

    // MARK: - Title / type / subtitle / audio

    func testMomentTitleUsesTrackTitleOrFallback() {
        let withTitle = MomentDTO(trackTitle: "咏鹅")
        XCTAssertEqual(MomentsLogic.momentTitle(moment: withTitle), "《咏鹅》")

        XCTAssertEqual(MomentsLogic.momentTitle(moment: MomentDTO(trackTitle: nil)), "宝宝语音片段")
        XCTAssertEqual(MomentsLogic.momentTitle(moment: MomentDTO(trackTitle: "")), "宝宝语音片段")
        XCTAssertEqual(MomentsLogic.momentTitle(moment: MomentDTO(trackTitle: "   ")), "宝宝语音片段")
    }

    func testMomentTypeLabelAndBadgeKind() {
        let auto = MomentDTO(momentType: "auto_utterance")
        XCTAssertEqual(MomentsLogic.momentTypeLabel(moment: auto), "自动开口抓拍")
        XCTAssertEqual(MomentsLogic.momentTypeBadgeKind(moment: auto), .autoUtterance)

        let manual = MomentDTO(momentType: "manual_recording")
        XCTAssertEqual(MomentsLogic.momentTypeLabel(moment: manual), "家长手动录音")
        XCTAssertEqual(MomentsLogic.momentTypeBadgeKind(moment: manual), .manualRecording)

        let unknown = MomentDTO(momentType: "future_type")
        XCTAssertEqual(MomentsLogic.momentTypeLabel(moment: unknown), "家长手动录音")
        XCTAssertEqual(MomentsLogic.momentTypeBadgeKind(moment: unknown), .manualRecording)

        let empty = MomentDTO(momentType: "")
        XCTAssertEqual(MomentsLogic.momentTypeLabel(moment: empty), "家长手动录音")
        XCTAssertEqual(MomentsLogic.momentTypeBadgeKind(moment: empty), .manualRecording)
    }

    func testMomentSubtitleCombinesTimeDurationAndTranscript() {
        let full = MomentDTO(
            transcript: "鹅鹅鹅",
            durationSec: 4.2,
            recordedAt: "2027-01-02 10:00:00"
        )
        XCTAssertEqual(
            MomentsLogic.momentSubtitle(moment: full),
            "2027-01-02 10:00:00 · 0:04 · 识别：“鹅鹅鹅”"
        )

        let noAudioMeta = MomentDTO(transcript: "小燕子", durationSec: 0, recordedAt: "2027-01-02 10:00:00")
        XCTAssertEqual(MomentsLogic.momentSubtitle(moment: noAudioMeta), "2027-01-02 10:00:00 · 识别：“小燕子”")

        let noTranscript = MomentDTO(transcript: "", durationSec: 61, recordedAt: "2027-01-02 10:00:00")
        XCTAssertEqual(MomentsLogic.momentSubtitle(moment: noTranscript), "2027-01-02 10:00:00 · 1:01")

        let timestampOnly = MomentDTO(transcript: "", durationSec: -1, recordedAt: "2027-01-02 10:00:00")
        XCTAssertEqual(MomentsLogic.momentSubtitle(moment: timestampOnly), "2027-01-02 10:00:00")

        let emptyAll = MomentDTO()
        XCTAssertEqual(MomentsLogic.momentSubtitle(moment: emptyAll), "")
    }

    func testHasAudioClip() {
        XCTAssertTrue(MomentsLogic.hasAudioClip(moment: MomentDTO(audioClipPath: "data/recordings/a.wav")))
        XCTAssertFalse(MomentsLogic.hasAudioClip(moment: MomentDTO(audioClipPath: nil)))
        XCTAssertFalse(MomentsLogic.hasAudioClip(moment: MomentDTO(audioClipPath: "")))
    }

    // MARK: - Recording card

    func testRecordingHintAndButtonTitle() {
        XCTAssertEqual(
            MomentsLogic.recordingHint(isRecording: true),
            "正在录制宝宝原声... 念完后点“结束并保存”，或静默 4.5 秒自动保存。"
        )
        XCTAssertEqual(
            MomentsLogic.recordingHint(isRecording: false),
            "也可以直接对白猫说“下面背一下《咏鹅》”或“录一下《小燕子》”触发录音。"
        )
        XCTAssertEqual(MomentsLogic.recordButtonTitle(isRecording: true), "⏹️ 结束并保存")
        XCTAssertEqual(MomentsLogic.recordButtonTitle(isRecording: false), "🔴 开始录宝宝")
    }

    func testTrackPickerTitle() {
        XCTAssertEqual(MomentsLogic.trackPickerTitle(track: nil), "自动识别曲目（不指定）")
        XCTAssertEqual(MomentsLogic.trackPickerTitle(track: TrackDTO(id: 1, title: "咏鹅")), "《咏鹅》")
    }

    // MARK: - Stats card

    func testStatsTopTrackBadge() {
        let track = TopTrackDTO(id: 1, title: "咏鹅", playCount: 5, utteranceCount: 2)
        XCTAssertEqual(MomentsLogic.statsTopTrackBadge(track: track), "咏鹅 · 听5遍 / 开口2次")
    }

    func testVisibleTopTracksLimitsToEightByDefault() {
        let tracks = (0..<12).map { TopTrackDTO(id: $0, title: "曲目\($0)") }
        let visible = MomentsLogic.visibleTopTracks(tracks)
        XCTAssertEqual(visible.count, 8)
        XCTAssertEqual(visible.map(\.id), Array(0..<8))
        XCTAssertEqual(MomentsLogic.visibleTopTracks(Array(tracks.prefix(3))).count, 3)
        XCTAssertEqual(MomentsLogic.visibleTopTracks(tracks, limit: 2).count, 2)
        XCTAssertEqual(MomentsLogic.visibleTopTracks(tracks, limit: 0), [])
    }

    func testEmptyHintsAndConfirmText() {
        XCTAssertEqual(
            MomentsLogic.statsEmptyHint,
            "播完第一首古诗或儿歌后，这里会自动统计每首听过几遍。"
        )
        XCTAssertEqual(
            MomentsLogic.momentsEmptyHint,
            "还没有留声记录。当宝宝开口念“鹅鹅鹅”或家长点上方“开始录宝宝”时，原声会自动珍藏在这里。"
        )
        XCTAssertEqual(MomentsLogic.deleteConfirmMessage, "确定删除这条成长留声记录吗？")
    }

    // MARK: - Timeline controls

    func testFilterToggleTitle() {
        XCTAssertEqual(MomentsLogic.filterToggleTitle(starredOnly: true), "⭐ 只看珍藏")
        XCTAssertEqual(MomentsLogic.filterToggleTitle(starredOnly: false), "☆ 全部片段")
    }
}
