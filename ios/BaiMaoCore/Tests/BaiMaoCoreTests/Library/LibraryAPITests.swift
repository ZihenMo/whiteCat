import XCTest
@testable import BaiMaoCore

final class LibraryAPITests: XCTestCase {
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

    private func bodyObject(at index: Int = 0) throws -> JSONValue {
        let snapshot = MockURLProtocol.snapshot()
        let data = try XCTUnwrap(snapshot.bodies.indices.contains(index) ? snapshot.bodies[index] : nil)
        return try XCTUnwrap(JSONValue.parse(data))
    }

    private func queryItems(of request: URLRequest) -> [String: String] {
        guard let url = request.url,
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return [:] }
        var result: [String: String] = [:]
        for item in components.queryItems ?? [] {
            result[item.name] = item.value ?? ""
        }
        return result
    }

    // MARK: - fetchTracks

    func testFetchTracksDefaultIsBareGetAndReturnsTracks() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {"tracks": [
              {"id": 1, "title": "小星星", "category": "song", "play_count": 2, "in_weekly": true},
              {"id": 2, "title": "咏鹅", "category": "poem", "source_type": "tts_only"}
            ], "count": 2}
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let tracks = try await makeClient().fetchTracks()

        XCTAssertEqual(tracks.map(\.id), [1, 2])
        XCTAssertEqual(tracks[0].title, "小星星")
        XCTAssertEqual(tracks[0].inWeekly, true)
        XCTAssertEqual(tracks[1].sourceType, "tts_only")

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/tracks")
        XCTAssertNil(request.value(forHTTPHeaderField: "Content-Type"))
        XCTAssertTrue(queryItems(of: request).isEmpty)
        XCTAssertNil(snapshot.bodies.first)
    }

    func testFetchTracksAppendsOptionalQueryParameters() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"tracks": [], "count": 0}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let client = makeClient()
        _ = try await client.fetchTracks(includeBlacklisted: true, category: "poem", search: "静夜 思")

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/tracks")
        let items = queryItems(of: request)
        XCTAssertEqual(items["include_blacklisted"], "true")
        XCTAssertEqual(items["category"], "poem")
        XCTAssertEqual(items["search"], "静夜 思")
    }

    // MARK: - weekly playlist

    func testFetchWeeklyPlaylistGetsPlaylistAndReturnsTracks() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {"tracks": [
              {"id": 3, "title": "静夜思", "category": "poem", "in_weekly": true, "position": 0},
              {"id": 1, "title": "小星星", "category": "song", "in_weekly": true, "position": 1}
            ], "count": 2}
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let tracks = try await makeClient().fetchWeeklyPlaylist()

        XCTAssertEqual(tracks.map(\.id), [3, 1])
        XCTAssertEqual(tracks.map(\.position), [0, 1])

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/playlists/weekly")
        XCTAssertNil(request.value(forHTTPHeaderField: "Content-Type"))
    }

    func testPlayWeeklyPostsActionAndDecodesPlaybackControlResponse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {"ok": true, "interaction_state": "PLAYING_MEDIA", "playback": {"status": "playing", "queue_length": 2}}
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().playWeekly()

        XCTAssertEqual(result.ok, true)
        XCTAssertEqual(result.interactionState, "PLAYING_MEDIA")
        XCTAssertEqual(result.playback?.status, "playing")
        XCTAssertEqual(result.playback?.queueLength, 2)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/playback/control")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["action"])
        XCTAssertEqual(body["action"]?.stringValue, "play_weekly")
    }

    func testSetTrackWeeklyPostsInWeeklyFlagAndReturnsTracks() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"tracks": [{"id": 1, "title": "小星星", "category": "song", "in_weekly": true}], "count": 1}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let tracks = try await makeClient().setTrackWeekly(id: 5, inWeekly: true)

        XCTAssertEqual(tracks.map(\.id), [1])
        XCTAssertEqual(tracks.first?.inWeekly, true)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/playlists/weekly/5")
        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["in_weekly"])
        XCTAssertEqual(body["in_weekly"]?.boolValue, true)
    }

    func testSetTrackWeeklySendsFalseAndHandlesEmptyPlaylist() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"tracks": [], "count": 0}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let tracks = try await makeClient().setTrackWeekly(id: 9, inWeekly: false)

        XCTAssertEqual(tracks, [])
        let body = try bodyObject()
        XCTAssertEqual(body["in_weekly"]?.boolValue, false)
        let request = try XCTUnwrap(MockURLProtocol.snapshot().requests.first)
        XCTAssertEqual(request.url?.path, "/api/playlists/weekly/9")
    }

    func testReplaceWeeklyPutsTrackIdsInOrder() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {"tracks": [
              {"id": 2, "title": "咏鹅", "category": "poem"},
              {"id": 1, "title": "小星星", "category": "song"}
            ], "count": 2}
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let tracks = try await makeClient().replaceWeekly(trackIds: [2, 1])

        XCTAssertEqual(tracks.map(\.id), [2, 1])

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "PUT")
        XCTAssertEqual(request.url?.path, "/api/playlists/weekly")
        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["track_ids"])
        let ids = body["track_ids"]?.arrayValue?.compactMap(\.intValue)
        XCTAssertEqual(ids, [2, 1])
    }

    // MARK: - playTrack

    func testPlayTrackPostsPreferModeAndDecodesTrackAndPlayback() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "ok": true,
              "track": {"id": 9, "title": "咏鹅", "category": "poem", "source_type": "tts_only"},
              "playback": {"status": "playing", "mode": "tts", "current_track": {"id": 9, "title": "咏鹅"}}
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().playTrack(id: 9, preferMode: "tts")

        XCTAssertEqual(result.ok, true)
        XCTAssertEqual(result.track?.id, 9)
        XCTAssertEqual(result.playback?.mode, "tts")
        XCTAssertEqual(result.playback?.currentTrack?.id, 9)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/tracks/9/play")
        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["prefer_mode"])
        XCTAssertEqual(body["prefer_mode"]?.stringValue, "tts")
    }

    func testPlayTrackDefaultsToAutoPreferMode() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": true, "track": {"id": 1, "title": "小星星"}}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        _ = try await makeClient().playTrack(id: 1)

        let body = try bodyObject()
        XCTAssertEqual(body["prefer_mode"]?.stringValue, "auto")
    }

    // MARK: - updateTrack

    func testUpdateTrackPatchesNonNilFieldsAndUnwrapsTrackEnvelope() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {"track": {"id": 12, "title": "闪烁的小星星", "author": "佚名", "category": "song", "lyrics_text": "一闪一闪"}}
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let track = try await makeClient().updateTrack(
            id: 12,
            title: "闪烁的小星星",
            author: "佚名",
            category: "song"
        )

        XCTAssertEqual(track.id, 12)
        XCTAssertEqual(track.title, "闪烁的小星星")
        XCTAssertEqual(track.author, "佚名")
        XCTAssertEqual(track.category, "song")
        XCTAssertEqual(track.lyricsText, "一闪一闪")

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "PATCH")
        XCTAssertEqual(request.url?.path, "/api/tracks/12")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["author", "category", "title"])
        XCTAssertEqual(body["title"]?.stringValue, "闪烁的小星星")
        XCTAssertEqual(body["author"]?.stringValue, "佚名")
        XCTAssertEqual(body["category"]?.stringValue, "song")
    }

    func testUpdateTrackOmitsNilFields() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"track": {"id": 12, "title": "只改标题"}}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        _ = try await makeClient().updateTrack(id: 12, title: "只改标题")

        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["title"])
        XCTAssertEqual(body["title"]?.stringValue, "只改标题")

        let lyricsData = Data(#"{"track": {"id": 12, "title": "t"}}"#.utf8)
        MockURLProtocol.reset()
        MockURLProtocol.setHandler { request in
            (self.response(200, url: request.url!), lyricsData)
        }
        _ = try await makeClient().updateTrack(id: 12, lyricsText: "床前明月光")
        let lyricsBody = try bodyObject()
        XCTAssertEqual(lyricsBody.objectValue?.keys.sorted(), ["lyrics_text"])
        XCTAssertEqual(lyricsBody["lyrics_text"]?.stringValue, "床前明月光")
    }

    // MARK: - deleteTrack

    func testDeleteTrackDeletesAndDecodesResponse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"deleted": true, "id": 9}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().deleteTrack(id: 9)

        XCTAssertEqual(result.deleted, true)
        XCTAssertEqual(result.id, 9)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "DELETE")
        XCTAssertEqual(request.url?.path, "/api/tracks/9")
        XCTAssertNil(request.value(forHTTPHeaderField: "Content-Type"))
    }

    // MARK: - fetchLyrics

    func testFetchLyricsPostsTitleAuthorForceAndDecodesSuccess() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "ok": true,
              "cached": false,
              "source": "netease",
              "matched_title": "小星星",
              "matched_artist": "儿歌多多",
              "duration_diff_sec": 0.5,
              "track": {"id": 12, "title": "小星星", "author": "儿歌多多", "lyrics_text": "[00:00]一闪一闪"}
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().fetchLyrics(trackId: 12, title: "小星星", author: "佚名", force: true)

        XCTAssertEqual(result.ok, true)
        XCTAssertEqual(result.matchedTitle, "小星星")
        XCTAssertEqual(result.matchedArtist, "儿歌多多")
        XCTAssertEqual(result.durationDiffSec, 0.5)
        XCTAssertEqual(result.track?.lyricsText, "[00:00]一闪一闪")

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/tracks/12/lyrics/fetch")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["author", "force", "title"])
        XCTAssertEqual(body["title"]?.stringValue, "小星星")
        XCTAssertEqual(body["author"]?.stringValue, "佚名")
        XCTAssertEqual(body["force"]?.boolValue, true)
    }

    func testFetchLyricsForceFalseAndNotFoundResponse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": false, "detail": "未找到匹配的歌词（纯音乐或冷门版本可能无歌词）"}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().fetchLyrics(trackId: 13, title: "纯音乐", author: "", force: false)

        XCTAssertEqual(result.ok, false)
        XCTAssertEqual(result.detail, "未找到匹配的歌词（纯音乐或冷门版本可能无歌词）")

        let body = try bodyObject()
        XCTAssertEqual(body["force"]?.boolValue, false)
        XCTAssertEqual(body["author"]?.stringValue, "")
    }

    // MARK: - Error detail

    func testLibrary4xxErrorsSurfaceChineseDetail() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "本周主听清单为空，请先添加曲目"}"#.utf8)
            return (self.response(400, url: request.url!), data)
        }

        do {
            _ = try await makeClient().playWeekly()
            XCTFail("应抛出 server 错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 400)
            XCTAssertEqual(error.errorDescription, "本周主听清单为空，请先添加曲目")
        }

        MockURLProtocol.reset()
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "曲目不存在"}"#.utf8)
            return (self.response(404, url: request.url!), data)
        }
        do {
            _ = try await makeClient().deleteTrack(id: 999)
            XCTFail("应抛出 server 错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 404)
            XCTAssertEqual(error.errorDescription, "曲目不存在")
        }
    }
}
