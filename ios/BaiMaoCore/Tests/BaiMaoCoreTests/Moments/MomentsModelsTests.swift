import XCTest
@testable import BaiMaoCore

final class MomentsModelsTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try JSONDecoder().decode(T.self, from: Data(json.utf8))
    }

    // MARK: - MomentsResponse / MomentDTO

    func testMomentsResponseDecodesRealBackendPayload() throws {
        let json = #"""
        {
          "moments": [
            {
              "id": 3,
              "track_id": 2,
              "moment_type": "auto_utterance",
              "transcript": "鹅鹅鹅",
              "audio_clip_path": "/Users/x/data/recordings/m3.wav",
              "duration_sec": 4.2,
              "note": "",
              "is_starred": 1,
              "recorded_at": "2027-01-02 10:00:00",
              "track_title": "咏鹅",
              "track_category": "poem"
            },
            {
              "id": 4,
              "track_id": null,
              "moment_type": "manual_recording",
              "transcript": "",
              "audio_clip_path": null,
              "duration_sec": 0,
              "note": "宝宝背诗",
              "is_starred": 0,
              "recorded_at": "2027-01-02 10:05:00",
              "track_title": null,
              "track_category": null
            },
            {
              "id": 5,
              "track_id": 7,
              "moment_type": "unknown_future_type",
              "transcript": "小燕子",
              "audio_clip_path": "",
              "duration_sec": 3,
              "note": "",
              "is_starred": true,
              "recorded_at": "2027-01-02 10:10:00",
              "track_title": "小燕子",
              "track_category": "song",
              "extra_unused_field": {"nested": [1, 2, 3]}
            }
          ],
          "count": 3,
          "is_recording": false
        }
        """#
        let response = try decode(MomentsResponse.self, json)

        XCTAssertEqual(response.count, 3)
        XCTAssertEqual(response.isRecording, false)
        XCTAssertEqual(response.moments.count, 3)

        let auto = response.moments[0]
        XCTAssertEqual(auto.id, 3)
        XCTAssertEqual(auto.trackId, 2)
        XCTAssertEqual(auto.trackTitle, "咏鹅")
        XCTAssertEqual(auto.trackCategory, "poem")
        XCTAssertEqual(auto.momentType, "auto_utterance")
        XCTAssertEqual(auto.transcript, "鹅鹅鹅")
        XCTAssertEqual(auto.audioClipPath, "/Users/x/data/recordings/m3.wav")
        XCTAssertEqual(auto.durationSec, 4.2, accuracy: 0.0001)
        XCTAssertEqual(auto.note, "")
        XCTAssertTrue(auto.isStarred)
        XCTAssertEqual(auto.recordedAt, "2027-01-02 10:00:00")

        let manual = response.moments[1]
        XCTAssertEqual(manual.id, 4)
        XCTAssertNil(manual.trackId)
        XCTAssertNil(manual.trackTitle)
        XCTAssertNil(manual.trackCategory)
        XCTAssertNil(manual.audioClipPath)
        XCTAssertEqual(manual.momentType, "manual_recording")
        XCTAssertEqual(manual.transcript, "")
        XCTAssertEqual(manual.durationSec, 0, accuracy: 0.0001)
        XCTAssertEqual(manual.note, "宝宝背诗")
        XCTAssertFalse(manual.isStarred)
        XCTAssertEqual(manual.recordedAt, "2027-01-02 10:05:00")

        let future = response.moments[2]
        XCTAssertEqual(future.id, 5)
        XCTAssertEqual(future.momentType, "unknown_future_type")
        XCTAssertEqual(future.audioClipPath, "")
        XCTAssertEqual(future.durationSec, 3, accuracy: 0.0001)
        XCTAssertTrue(future.isStarred)
        XCTAssertEqual(future.trackTitle, "小燕子")
    }

    func testMomentsResponseToleratesMissingAndMalformedFields() throws {
        let json = #"""
        {
          "moments": [
            {"id": 1, "is_starred": "true", "duration_sec": "2.5", "extra": 1},
            {"id": "2", "is_starred": "0"},
            {"is_starred": false}
          ]
        }
        """#
        let response = try decode(MomentsResponse.self, json)

        XCTAssertNil(response.count)
        XCTAssertNil(response.isRecording)
        XCTAssertEqual(response.moments.count, 3)

        let first = response.moments[0]
        XCTAssertEqual(first.id, 1)
        XCTAssertTrue(first.isStarred)
        XCTAssertEqual(first.durationSec, 2.5, accuracy: 0.0001)
        XCTAssertEqual(first.momentType, "")
        XCTAssertEqual(first.transcript, "")
        XCTAssertEqual(first.note, "")
        XCTAssertEqual(first.recordedAt, "")

        let second = response.moments[1]
        XCTAssertEqual(second.id, 2)
        XCTAssertFalse(second.isStarred)

        let third = response.moments[2]
        XCTAssertEqual(third.id, 0)
        XCTAssertFalse(third.isStarred)
    }

    func testMomentsResponseDefaultsWhenEmpty() throws {
        let response = try decode(MomentsResponse.self, "{}")
        XCTAssertEqual(response.moments, [])
        XCTAssertNil(response.count)
        XCTAssertNil(response.isRecording)
    }

    // MARK: - Record start/stop

    func testStartRecordingRequestEncodesNullTrackId() throws {
        let request = StartRecordingRequest(trackId: nil)
        let data = try JSONEncoder().encode(request)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertTrue(json["track_id"] is NSNull)
        XCTAssertEqual(json["note"] as? String, "")
        XCTAssertEqual(json["announce"] as? Bool, true)
    }

    func testStartRecordingRequestEncodesTrackId() throws {
        let request = StartRecordingRequest(trackId: 9, note: "背诗", announce: false)
        let data = try JSONEncoder().encode(request)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(json["track_id"] as? Int, 9)
        XCTAssertEqual(json["note"] as? String, "背诗")
        XCTAssertEqual(json["announce"] as? Bool, false)
    }

    func testStopRecordingResponseDecodesMomentAndNullMoment() throws {
        let withMoment = #"""
        {
          "stopped": true,
          "moment": {
            "id": 8,
            "track_id": 2,
            "moment_type": "manual_recording",
            "transcript": "",
            "audio_clip_path": "data/recordings/m8.wav",
            "duration_sec": 5.5,
            "note": "",
            "is_starred": 0,
            "recorded_at": "2027-01-02 11:00:00",
            "track_title": "咏鹅",
            "track_category": "poem"
          }
        }
        """#
        let response = try decode(StopRecordingResponse.self, withMoment)
        XCTAssertEqual(response.stopped, true)
        let moment = try XCTUnwrap(response.moment)
        XCTAssertEqual(moment.id, 8)
        XCTAssertEqual(moment.momentType, "manual_recording")
        XCTAssertEqual(moment.durationSec, 5.5, accuracy: 0.0001)
        XCTAssertEqual(moment.trackTitle, "咏鹅")

        let nullMoment = try decode(StopRecordingResponse.self, #"{"stopped": true, "moment": null}"#)
        XCTAssertEqual(nullMoment.stopped, true)
        XCTAssertNil(nullMoment.moment)
    }

    // MARK: - Update / delete

    func testUpdateMomentRequestEncodesStarred() throws {
        let data = try JSONEncoder().encode(UpdateMomentRequest(isStarred: true))
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(json["is_starred"] as? Bool, true)
        XCTAssertEqual(json.count, 1)
    }

    func testDeleteMomentResponseDecodes() throws {
        let response = try decode(DeleteMomentResponse.self, #"{"deleted": true, "id": 7}"#)
        XCTAssertEqual(response.deleted, true)
        XCTAssertEqual(response.id, 7)
    }

    // MARK: - Stats summary

    func testStatsSummaryDecodesRealBackendPayload() throws {
        let json = #"""
        {
          "window_days": 7,
          "recent_effective_plays": 12,
          "recent_listened_minutes": 34.5,
          "recent_unique_tracks": 3,
          "total_moments": 5,
          "recent_moments": 2,
          "top_tracks": [
            {
              "id": 1,
              "title": "咏鹅",
              "category": "poem",
              "play_count": 5,
              "utterance_count": 2,
              "last_played_at": "2027-01-02 09:00:00",
              "recent_plays": 4
            }
          ]
        }
        """#
        let stats = try decode(StatsSummaryDTO.self, json)
        XCTAssertEqual(stats.windowDays, 7)
        XCTAssertEqual(stats.recentEffectivePlays, 12)
        XCTAssertEqual(stats.recentListenedMinutes, 34.5, accuracy: 0.0001)
        XCTAssertEqual(stats.recentUniqueTracks, 3)
        XCTAssertEqual(stats.totalMoments, 5)
        XCTAssertEqual(stats.recentMoments, 2)
        XCTAssertEqual(stats.topTracks.count, 1)

        let top = stats.topTracks[0]
        XCTAssertEqual(top.id, 1)
        XCTAssertEqual(top.title, "咏鹅")
        XCTAssertEqual(top.category, "poem")
        XCTAssertEqual(top.playCount, 5)
        XCTAssertEqual(top.utteranceCount, 2)
        XCTAssertEqual(top.recentPlays, 4)
        XCTAssertEqual(top.lastPlayedAt, "2027-01-02 09:00:00")
    }

    func testStatsSummaryToleratesMissingFieldsAndNullTopTrackValues() throws {
        let stats = try decode(StatsSummaryDTO.self, #"{"top_tracks": [{"id": 2, "title": "小燕子", "category": null}]}"#)
        XCTAssertNil(stats.windowDays)
        XCTAssertEqual(stats.recentEffectivePlays, 0)
        XCTAssertEqual(stats.recentListenedMinutes, 0, accuracy: 0.0001)
        XCTAssertNil(stats.recentUniqueTracks)
        XCTAssertEqual(stats.totalMoments, 0)
        XCTAssertNil(stats.recentMoments)
        XCTAssertEqual(stats.topTracks.count, 1)
        XCTAssertNil(stats.topTracks[0].category)
        XCTAssertEqual(stats.topTracks[0].playCount, 0)
        XCTAssertEqual(stats.topTracks[0].utteranceCount, 0)
        XCTAssertNil(stats.topTracks[0].recentPlays)
        XCTAssertNil(stats.topTracks[0].lastPlayedAt)

        let empty = try decode(StatsSummaryDTO.self, "{}")
        XCTAssertEqual(empty.totalMoments, 0)
        XCTAssertEqual(empty.topTracks, [])
    }
}
