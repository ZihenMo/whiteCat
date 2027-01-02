import XCTest
@testable import BaiMaoCore

final class LibraryModelsTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, from json: String) throws -> T {
        try JSONDecoder().decode(T.self, from: Data(json.utf8))
    }

    private func encodedObject<T: Encodable>(_ value: T) throws -> [String: Any] {
        let data = try JSONEncoder().encode(value)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    // MARK: - TracksResponse / WeeklyPlaylistResponse

    func testTracksResponseDecodesBackendShapeWithUnknownFields() throws {
        let json = #"""
        {
          "tracks": [
            {
              "id": 1,
              "title": "小星星",
              "category": "song",
              "author": "佚名",
              "lyrics_text": "一闪一闪亮晶晶",
              "audio_path": "/data/assets/a.mp3",
              "duration_sec": 65.5,
              "source_type": "local",
              "play_count": 3,
              "utterance_count": 1,
              "in_weekly": true,
              "future_field": {"ignored": true}
            }
          ],
          "count": 1,
          "server_time": "2027-01-01"
        }
        """#
        let response = try decode(TracksResponse.self, from: json)
        XCTAssertEqual(response.count, 1)
        XCTAssertEqual(response.tracks.count, 1)
        let track = try XCTUnwrap(response.tracks.first)
        XCTAssertEqual(track.id, 1)
        XCTAssertEqual(track.title, "小星星")
        XCTAssertEqual(track.category, "song")
        XCTAssertEqual(track.author, "佚名")
        XCTAssertEqual(track.lyricsText, "一闪一闪亮晶晶")
        XCTAssertEqual(track.audioPath, "/data/assets/a.mp3")
        XCTAssertEqual(track.durationSec, 65.5)
        XCTAssertEqual(track.playCount, 3)
        XCTAssertEqual(track.utteranceCount, 1)
        XCTAssertEqual(track.inWeekly, true)
    }

    func testTracksResponseToleratesMissingFields() throws {
        let empty = try decode(TracksResponse.self, from: "{}")
        XCTAssertEqual(empty.tracks, [])
        XCTAssertNil(empty.count)

        let missingCount = try decode(TracksResponse.self, from: #"{"tracks": [{"id": 2, "title": "静夜思"}]}"#)
        XCTAssertEqual(missingCount.tracks.count, 1)
        XCTAssertNil(missingCount.count)
        XCTAssertEqual(missingCount.tracks[0].category, "song")
    }

    func testWeeklyPlaylistResponseDecodesAndToleratesMissing() throws {
        let json = #"{"tracks": [{"id": 5, "title": "咏鹅", "category": "poem", "in_weekly": true, "position": 0}], "count": 1}"#
        let response = try decode(WeeklyPlaylistResponse.self, from: json)
        XCTAssertEqual(response.count, 1)
        XCTAssertEqual(response.tracks.first?.id, 5)
        XCTAssertEqual(response.tracks.first?.category, "poem")
        XCTAssertEqual(response.tracks.first?.position, 0)

        let empty = try decode(WeeklyPlaylistResponse.self, from: "{}")
        XCTAssertEqual(empty.tracks, [])
        XCTAssertNil(empty.count)
    }

    // MARK: - PlaybackControlResponse / PlayTrackResponse

    func testPlaybackControlResponseDecodesFullAndMinimal() throws {
        let full = try decode(PlaybackControlResponse.self, from: #"""
        {
          "ok": true,
          "interaction_state": "PLAYING_MEDIA",
          "playback": {
            "status": "playing",
            "mode": "audio",
            "queue_length": 3,
            "queue_index": 0,
            "current_track": {"id": 7, "title": "小星星", "category": "song"}
          }
        }
        """#)
        XCTAssertEqual(full.ok, true)
        XCTAssertEqual(full.interactionState, "PLAYING_MEDIA")
        XCTAssertEqual(full.playback?.status, "playing")
        XCTAssertEqual(full.playback?.queueLength, 3)
        XCTAssertEqual(full.playback?.currentTrack?.id, 7)

        let minimal = try decode(PlaybackControlResponse.self, from: "{}")
        XCTAssertNil(minimal.ok)
        XCTAssertNil(minimal.interactionState)
        XCTAssertNil(minimal.playback)
    }

    func testPlayTrackResponseDecodesFullAndMinimal() throws {
        let full = try decode(PlayTrackResponse.self, from: #"""
        {
          "ok": true,
          "track": {"id": 9, "title": "鹅鹅鹅", "category": "poem", "source_type": "tts_only"},
          "playback": {"status": "playing", "mode": "tts", "current_track": {"id": 9, "title": "鹅鹅鹅"}}
        }
        """#)
        XCTAssertEqual(full.ok, true)
        XCTAssertEqual(full.track?.id, 9)
        XCTAssertEqual(full.track?.title, "鹅鹅鹅")
        XCTAssertEqual(full.track?.sourceType, "tts_only")
        XCTAssertEqual(full.playback?.mode, "tts")
        XCTAssertEqual(full.playback?.currentTrack?.id, 9)

        let minimal = try decode(PlayTrackResponse.self, from: #"{"ok": false}"#)
        XCTAssertEqual(minimal.ok, false)
        XCTAssertNil(minimal.track)
        XCTAssertNil(minimal.playback)
    }

    // MARK: - Requests

    func testTrackUpdateRequestEncodesOnlyNonNilFieldsWithSnakeCaseKeys() throws {
        let body = try encodedObject(TrackUpdateRequest(title: "小星星", category: "song", author: "佚名"))
        XCTAssertEqual(body.count, 3)
        XCTAssertEqual(body["title"] as? String, "小星星")
        XCTAssertEqual(body["author"] as? String, "佚名")
        XCTAssertEqual(body["category"] as? String, "song")
        XCTAssertNil(body["lyrics_text"])
        XCTAssertNil(body["imagery_note"])
        XCTAssertNil(body["is_blacklisted"])

        let full = try encodedObject(TrackUpdateRequest(
            title: "t",
            category: "poem",
            author: "a",
            lyricsText: "床前明月光",
            imageryNote: "月光",
            isBlacklisted: true
        ))
        XCTAssertEqual(full["lyrics_text"] as? String, "床前明月光")
        XCTAssertEqual(full["imagery_note"] as? String, "月光")
        XCTAssertEqual(full["is_blacklisted"] as? Bool, true)

        let empty = try encodedObject(TrackUpdateRequest())
        XCTAssertTrue(empty.isEmpty)

        let decoded = try decode(TrackUpdateRequest.self, from: #"{"title": "新名字", "is_blacklisted": false}"#)
        XCTAssertEqual(decoded.title, "新名字")
        XCTAssertEqual(decoded.isBlacklisted, false)
        XCTAssertNil(decoded.author)
        XCTAssertNil(decoded.lyricsText)
    }

    func testWeeklyToggleRequestEncodesSnakeCase() throws {
        let off = try encodedObject(WeeklyToggleRequest(inWeekly: false))
        XCTAssertEqual(off.count, 1)
        XCTAssertEqual(off["in_weekly"] as? Bool, false)

        let on = try encodedObject(WeeklyToggleRequest(inWeekly: true))
        XCTAssertEqual(on["in_weekly"] as? Bool, true)

        let decoded = try decode(WeeklyToggleRequest.self, from: #"{"in_weekly": true}"#)
        XCTAssertEqual(decoded, WeeklyToggleRequest(inWeekly: true))
    }

    func testWeeklyPlaylistUpdateRequestEncodesTrackIdsAndPreservesOrder() throws {
        let object = try encodedObject(WeeklyPlaylistUpdateRequest(trackIds: [3, 1, 2]))
        XCTAssertEqual(object.count, 1)
        let ids = try XCTUnwrap(object["track_ids"] as? [Int])
        XCTAssertEqual(ids, [3, 1, 2])
        XCTAssertNil(object["trackIds"])

        let decoded = try decode(WeeklyPlaylistUpdateRequest.self, from: #"{"track_ids": [8, 4]}"#)
        XCTAssertEqual(decoded.trackIds, [8, 4])
    }

    // MARK: - LyricsFetchResponse

    func testLyricsFetchResponseDecodesSuccessFailureAndMinimal() throws {
        let success = try decode(LyricsFetchResponse.self, from: #"""
        {
          "ok": true,
          "cached": false,
          "source": "netease",
          "matched_title": "小星星",
          "matched_artist": "儿歌多多",
          "duration_diff_sec": 0.5,
          "track": {"id": 12, "title": "小星星", "category": "song", "lyrics_text": "[00:00]一闪一闪"}
        }
        """#)
        XCTAssertEqual(success.ok, true)
        XCTAssertEqual(success.cached, false)
        XCTAssertEqual(success.source, "netease")
        XCTAssertEqual(success.matchedTitle, "小星星")
        XCTAssertEqual(success.matchedArtist, "儿歌多多")
        XCTAssertEqual(success.durationDiffSec, 0.5)
        XCTAssertNil(success.detail)
        XCTAssertEqual(success.track?.lyricsText, "[00:00]一闪一闪")

        let failure = try decode(LyricsFetchResponse.self, from: #"""
        {"ok": false, "detail": "未找到匹配的歌词（纯音乐或冷门版本可能无歌词）", "track": {"id": 13, "title": "纯音乐"}}
        """#)
        XCTAssertEqual(failure.ok, false)
        XCTAssertEqual(failure.detail, "未找到匹配的歌词（纯音乐或冷门版本可能无歌词）")
        XCTAssertNil(failure.matchedTitle)
        XCTAssertNil(failure.durationDiffSec)
        XCTAssertEqual(failure.track?.id, 13)

        let cached = try decode(LyricsFetchResponse.self, from: #"{"ok": true, "cached": true, "track": {"id": 1}}"#)
        XCTAssertEqual(cached.ok, true)
        XCTAssertEqual(cached.cached, true)
        XCTAssertNil(cached.matchedTitle)

        let minimal = try decode(LyricsFetchResponse.self, from: "{}")
        XCTAssertEqual(minimal.ok, false)
        XCTAssertNil(minimal.cached)
        XCTAssertNil(minimal.track)
    }

    // MARK: - DeleteTrackResponse

    func testDeleteTrackResponseDecodesAndToleratesMissing() throws {
        let full = try decode(DeleteTrackResponse.self, from: #"{"deleted": true, "id": 9}"#)
        XCTAssertEqual(full.deleted, true)
        XCTAssertEqual(full.id, 9)

        let empty = try decode(DeleteTrackResponse.self, from: "{}")
        XCTAssertNil(empty.deleted)
        XCTAssertNil(empty.id)
    }
}
