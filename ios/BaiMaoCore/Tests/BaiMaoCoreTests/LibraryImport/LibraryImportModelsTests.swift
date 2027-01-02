import XCTest
@testable import BaiMaoCore

final class LibraryImportModelsTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, from json: String) throws -> T {
        try JSONDecoder().decode(T.self, from: Data(json.utf8))
    }

    // MARK: - Bilibili candidates

    func testBilibiliSearchResponseDecodesRealCandidateSample() throws {
        let json = #"""
        {
          "candidates": [
            {
              "title": "小燕子儿歌",
              "url": "https://www.bilibili.com/video/BV1xx411c7mD",
              "duration_sec": 125.5,
              "uploader": "儿歌多多",
              "score": 0.92
            },
            {
              "title": "卡农",
              "url": "https://www.bilibili.com/video/BV2xx411c7mE",
              "duration_sec": 0,
              "uploader": null,
              "score": null,
              "future_field": {"ignored": true}
            }
          ]
        }
        """#
        let response = try decode(BilibiliSearchResponse.self, from: json)
        XCTAssertEqual(response.candidates.count, 2)
        let first = response.candidates[0]
        XCTAssertEqual(first.title, "小燕子儿歌")
        XCTAssertEqual(first.url, "https://www.bilibili.com/video/BV1xx411c7mD")
        XCTAssertEqual(first.durationSec, 125.5)
        XCTAssertEqual(first.uploader, "儿歌多多")
        XCTAssertEqual(first.score, 0.92)

        let second = response.candidates[1]
        XCTAssertEqual(second.title, "卡农")
        XCTAssertEqual(second.durationSec, 0)
        XCTAssertNil(second.uploader)
        XCTAssertNil(second.score)
    }

    func testBilibiliCandidateToleratesMissingFieldsAndEmptyResponse() throws {
        let response = try decode(BilibiliSearchResponse.self, from: #"{"candidates": [{"title": "只有标题"}]}"#)
        let candidate = try XCTUnwrap(response.candidates.first)
        XCTAssertEqual(candidate.title, "只有标题")
        XCTAssertEqual(candidate.url, "")
        XCTAssertEqual(candidate.durationSec, 0)
        XCTAssertNil(candidate.uploader)
        XCTAssertNil(candidate.score)

        let empty = try decode(BilibiliSearchResponse.self, from: "{}")
        XCTAssertEqual(empty.candidates, [])
    }

    // MARK: - Track import

    func testTrackImportResponseDecodesTrackEnvelope() throws {
        let json = #"""
        {
          "track": {
            "id": 18,
            "title": "小燕子",
            "category": "song",
            "author": "",
            "audio_path": "/data/assets/cache/xiaoyanzi.mp3",
            "duration_sec": 98.4,
            "source_type": "bilibili_cache",
            "source_url": "https://www.bilibili.com/video/BV1xx411c7mD",
            "in_weekly": true
          }
        }
        """#
        let response = try decode(TrackImportResponse.self, from: json)
        XCTAssertEqual(response.track.id, 18)
        XCTAssertEqual(response.track.title, "小燕子")
        XCTAssertEqual(response.track.category, "song")
        XCTAssertEqual(response.track.durationSec, 98.4)
        XCTAssertEqual(response.track.sourceType, "bilibili_cache")
        XCTAssertEqual(response.track.inWeekly, true)
    }

    func testTrackImportResponseToleratesMissingTrack() throws {
        let response = try decode(TrackImportResponse.self, from: "{}")
        XCTAssertEqual(response.track.id, 0)
        XCTAssertEqual(response.track.title, "")
    }

    // MARK: - Upload

    func testTrackUploadResponseDecodesCreatedAndErrors() throws {
        let json = #"""
        {
          "created": [
            {"id": 21, "title": "咏鹅", "category": "poem", "source_type": "local", "in_weekly": true}
          ],
          "errors": [
            {"filename": "坏文件.mp3", "error": "不支持的音频编码"}
          ]
        }
        """#
        let response = try decode(TrackUploadResponse.self, from: json)
        XCTAssertEqual(response.created.map(\.id), [21])
        XCTAssertEqual(response.created.first?.title, "咏鹅")
        XCTAssertEqual(response.created.first?.category, "poem")
        XCTAssertEqual(response.errors.count, 1)
        XCTAssertEqual(response.errors.first?.filename, "坏文件.mp3")
        XCTAssertEqual(response.errors.first?.error, "不支持的音频编码")
    }

    func testTrackUploadResponseToleratesMissingArrays() throws {
        let response = try decode(TrackUploadResponse.self, from: "{}")
        XCTAssertEqual(response.created, [])
        XCTAssertEqual(response.errors, [])

        let partial = try decode(TrackUploadResponse.self, from: #"{"errors": [{"error": "失败"}]}"#)
        XCTAssertEqual(partial.created, [])
        XCTAssertEqual(partial.errors, [UploadErrorItem(filename: "", error: "失败")])
    }

    // MARK: - Scan

    func testTrackScanResponseDecodesAddedAndToleratesMissing() throws {
        let response = try decode(TrackScanResponse.self, from: #"{"added": 3}"#)
        XCTAssertEqual(response.added, 3)

        let empty = try decode(TrackScanResponse.self, from: "{}")
        XCTAssertEqual(empty.added, 0)
    }

    // MARK: - UploadedFilePart

    func testUploadedFilePartIsValueTypeWithOptionalContentType() {
        let data = Data([0x49, 0x44, 0x33])
        let part = UploadedFilePart(filename: "a.mp3", data: data, contentType: "audio/mpeg")
        XCTAssertEqual(part.filename, "a.mp3")
        XCTAssertEqual(part.data, data)
        XCTAssertEqual(part.contentType, "audio/mpeg")

        let plain = UploadedFilePart(filename: "b.wav", data: Data())
        XCTAssertNil(plain.contentType)
        XCTAssertNotEqual(part, plain)
    }
}
