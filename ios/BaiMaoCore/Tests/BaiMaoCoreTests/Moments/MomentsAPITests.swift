import XCTest
@testable import BaiMaoCore

final class MomentsAPITests: XCTestCase {
    override func setUp() {
        super.setUp()
        MockURLProtocol.reset()
    }

    override func tearDown() {
        MockURLProtocol.reset()
        super.tearDown()
    }

    private func makeClient(base: String = "http://test.local:8686") -> APIClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [MockURLProtocol.self]
        let session = URLSession(configuration: configuration)
        let baseURL = URL(string: base)!
        return APIClient(baseURLProvider: { baseURL }, session: session)
    }

    private func response(_ status: Int, url: URL) -> HTTPURLResponse {
        HTTPURLResponse(
            url: url,
            statusCode: status,
            httpVersion: "HTTP/1.1",
            headerFields: ["Content-Type": "application/json"]
        )!
    }

    private func queryItems(_ request: URLRequest) -> [String: String] {
        let components = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)
        var result: [String: String] = [:]
        for item in components?.queryItems ?? [] {
            result[item.name] = item.value
        }
        return result
    }

    private func momentJSON(id: Int = 7) -> String {
        """
        {
          "id": \(id),
          "track_id": 2,
          "moment_type": "auto_utterance",
          "transcript": "鹅鹅鹅",
          "audio_clip_path": "data/recordings/m\(id).wav",
          "duration_sec": 4.2,
          "note": "",
          "is_starred": 0,
          "recorded_at": "2027-01-02 10:00:00",
          "track_title": "咏鹅",
          "track_category": "poem"
        }
        """
    }

    // MARK: - fetchMoments

    func testFetchMomentsSendsGetPathQueryAndDecodes() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "moments": [\#(self.momentJSON(id: 3))],
              "count": 1,
              "is_recording": false
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().fetchMoments(starredOnly: true, limit: 50)

        XCTAssertEqual(result.moments.count, 1)
        XCTAssertEqual(result.moments[0].id, 3)
        XCTAssertEqual(result.moments[0].trackTitle, "咏鹅")
        XCTAssertEqual(result.count, 1)
        XCTAssertEqual(result.isRecording, false)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/moments")
        let query = queryItems(request)
        XCTAssertEqual(query["starred_only"], "true")
        XCTAssertEqual(query["limit"], "50")
    }

    func testFetchMomentsDefaultsStarredFalseAndCustomLimit() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"moments": [], "count": 0, "is_recording": true}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().fetchMoments(limit: 10)

        XCTAssertEqual(result.moments, [])
        XCTAssertEqual(result.isRecording, true)
        let request = try XCTUnwrap(MockURLProtocol.snapshot().requests.first)
        let query = queryItems(request)
        XCTAssertEqual(query["starred_only"], "false")
        XCTAssertEqual(query["limit"], "10")
    }

    // MARK: - startRecording

    func testStartRecordingEncodesNullTrackId() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"state": "RECORDING_CLIP"}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        try await makeClient().startRecording(trackId: nil)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/moments/record/start")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try XCTUnwrap(snapshot.bodies.first)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertTrue(json["track_id"] is NSNull)
        XCTAssertEqual(json["note"] as? String, "")
        XCTAssertEqual(json["announce"] as? Bool, true)
    }

    func testStartRecordingEncodesTrackId() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"state": "RECORDING_CLIP"}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        try await makeClient().startRecording(trackId: 9, note: "背诗", announce: true)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/moments/record/start")
        let body = try XCTUnwrap(snapshot.bodies.first)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["track_id"] as? Int, 9)
        XCTAssertEqual(json["note"] as? String, "背诗")
        XCTAssertEqual(json["announce"] as? Bool, true)
    }

    // MARK: - stopRecording

    func testStopRecordingPostsAndDecodesMoment() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"stopped": true, "moment": \#(self.momentJSON(id: 8))}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let moment = try await makeClient().stopRecording()

        let unwrapped = try XCTUnwrap(moment)
        XCTAssertEqual(unwrapped.id, 8)
        XCTAssertEqual(unwrapped.durationSec, 4.2, accuracy: 0.0001)
        XCTAssertEqual(unwrapped.trackTitle, "咏鹅")

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/moments/record/stop")
    }

    func testStopRecordingReturnsNilWhenMomentNull() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"stopped": true, "moment": null}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let moment = try await makeClient().stopRecording()
        XCTAssertNil(moment)
    }

    // MARK: - updateMoment

    func testUpdateMomentPatchesIsStarred() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"moment": \#(self.momentJSON(id: 5))}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        try await makeClient().updateMoment(id: 5, isStarred: true)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "PATCH")
        XCTAssertEqual(request.url?.path, "/api/moments/5")
        let body = try XCTUnwrap(snapshot.bodies.first)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["is_starred"] as? Bool, true)
        XCTAssertEqual(json.count, 1)
    }

    // MARK: - deleteMoment

    func testDeleteMomentDeletesAndDecodesResponse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"deleted": true, "id": 6}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        try await makeClient().deleteMoment(id: 6)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "DELETE")
        XCTAssertEqual(request.url?.path, "/api/moments/6")
    }

    // MARK: - fetchStatsSummary

    func testFetchStatsSummarySendsDaysAndDecodes() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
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
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let stats = try await makeClient().fetchStatsSummary()

        XCTAssertEqual(stats.recentEffectivePlays, 12)
        XCTAssertEqual(stats.recentListenedMinutes, 34.5, accuracy: 0.0001)
        XCTAssertEqual(stats.totalMoments, 5)
        XCTAssertEqual(stats.topTracks.count, 1)
        XCTAssertEqual(stats.topTracks[0].title, "咏鹅")

        let request = try XCTUnwrap(MockURLProtocol.snapshot().requests.first)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/stats/summary")
        XCTAssertEqual(queryItems(request)["days"], "7")
    }

    func testFetchStatsSummaryCustomDays() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"window_days": 30, "recent_effective_plays": 1}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        _ = try await makeClient().fetchStatsSummary(days: 30)

        let request = try XCTUnwrap(MockURLProtocol.snapshot().requests.first)
        XCTAssertEqual(queryItems(request)["days"], "30")
    }

    // MARK: - fetchTracks

    func testFetchTracksGetsTrackList() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {"tracks": [{"id": 1, "title": "咏鹅", "category": "poem"}, {"id": 2, "title": "小燕子"}], "count": 2}
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let tracks = try await makeClient().fetchTracks()

        XCTAssertEqual(tracks.count, 2)
        XCTAssertEqual(tracks[0].id, 1)
        XCTAssertEqual(tracks[0].title, "咏鹅")
        XCTAssertEqual(tracks[1].title, "小燕子")
        let request = try XCTUnwrap(MockURLProtocol.snapshot().requests.first)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/tracks")
    }

    // MARK: - momentAudioURL

    func testMomentAudioURLBuildsAbsoluteURL() {
        let client = makeClient()
        let url = client.momentAudioURL(id: 7, baseURL: URL(string: "http://192.168.1.10:8686")!)
        XCTAssertEqual(url.absoluteString, "http://192.168.1.10:8686/api/moments/7/audio")
    }

    func testMomentAudioURLPreservesBasePathPrefix() {
        let client = makeClient()
        let url = client.momentAudioURL(id: 12, baseURL: URL(string: "http://example.local:8686/baimao/")!)
        XCTAssertEqual(url.absoluteString, "http://example.local:8686/baimao/api/moments/12/audio")
    }

    // MARK: - 4xx detail

    func testServerErrorPropagatesDetail() async {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "记录不存在"}"#.utf8)
            return (self.response(404, url: request.url!), data)
        }

        do {
            try await makeClient().deleteMoment(id: 99)
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 404)
            XCTAssertEqual(error.errorDescription, "记录不存在")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    func testServerErrorPropagatesDetailOnFetchMoments() async {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "服务暂时不可用"}"#.utf8)
            return (self.response(503, url: request.url!), data)
        }

        do {
            _ = try await makeClient().fetchMoments()
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 503)
            XCTAssertEqual(error.errorDescription, "服务暂时不可用")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }
}
