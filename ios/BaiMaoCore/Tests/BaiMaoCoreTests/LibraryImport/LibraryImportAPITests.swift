import XCTest
@testable import BaiMaoCore

final class LibraryImportAPITests: XCTestCase {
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

    // MARK: - searchBilibiliCandidates

    func testSearchBilibiliCandidatesPostsQueryCategoryAndAutoCacheFirstFalse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {"candidates": [
              {"title": "小燕子", "url": "https://b23.tv/a", "duration_sec": 125.5, "uploader": "儿歌多多", "score": 0.92},
              {"title": "卡农", "url": "https://b23.tv/b", "duration_sec": 0}
            ]}
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let candidates = try await makeClient().searchBilibiliCandidates(query: "小燕子", category: "poem")

        XCTAssertEqual(candidates.count, 2)
        XCTAssertEqual(candidates[0].title, "小燕子")
        XCTAssertEqual(candidates[0].url, "https://b23.tv/a")
        XCTAssertEqual(candidates[0].durationSec, 125.5)
        XCTAssertEqual(candidates[0].uploader, "儿歌多多")
        XCTAssertEqual(candidates[1].title, "卡农")

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/tracks/search-bilibili")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["auto_cache_first", "category", "query"])
        XCTAssertEqual(body["query"]?.stringValue, "小燕子")
        XCTAssertEqual(body["category"]?.stringValue, "poem")
        XCTAssertEqual(body["auto_cache_first"]?.boolValue, false)
    }

    // MARK: - importTrackURL

    func testImportTrackURLPostsBodyWithTitleAndDecodesTrack() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {"track": {"id": 18, "title": "小燕子", "category": "song", "source_type": "bilibili_cache", "in_weekly": true}}
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let track = try await makeClient().importTrackURL(
            url: "https://www.bilibili.com/video/BV1xx411c7mD",
            title: "小燕子",
            category: "song",
            addToWeekly: true
        )

        XCTAssertEqual(track.id, 18)
        XCTAssertEqual(track.title, "小燕子")
        XCTAssertEqual(track.sourceType, "bilibili_cache")
        XCTAssertEqual(track.inWeekly, true)

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/tracks/import-url")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["add_to_weekly", "category", "title", "url"])
        XCTAssertEqual(body["url"]?.stringValue, "https://www.bilibili.com/video/BV1xx411c7mD")
        XCTAssertEqual(body["title"]?.stringValue, "小燕子")
        XCTAssertEqual(body["category"]?.stringValue, "song")
        XCTAssertEqual(body["add_to_weekly"]?.boolValue, true)
    }

    func testImportTrackURLOmitsNilTitleAndUsesLongTimeout() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"track": {"id": 19, "title": "直接导入", "category": "poem"}}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let track = try await makeClient().importTrackURL(
            url: "https://www.youtube.com/watch?v=abc",
            category: "poem",
            addToWeekly: false
        )

        XCTAssertEqual(track.id, 19)
        XCTAssertEqual(track.title, "直接导入")

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/tracks/import-url")
        XCTAssertGreaterThanOrEqual(request.timeoutInterval, 120)
        XCTAssertEqual(request.timeoutInterval, APIClient.libraryImportTimeout, accuracy: 0.01)
        let body = try bodyObject()
        XCTAssertEqual(body.objectValue?.keys.sorted(), ["add_to_weekly", "category", "url"])
        XCTAssertNil(body["title"])
        XCTAssertEqual(body["category"]?.stringValue, "poem")
        XCTAssertEqual(body["add_to_weekly"]?.boolValue, false)
    }

    // MARK: - uploadTracks

    func testUploadTracksBuildsMultipartWithRepeatedFilesPartsAndTextFieldValues() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "created": [{"id": 21, "title": "咏鹅", "category": "poem", "source_type": "local"}],
              "errors": [{"filename": "bad.ogg", "error": "转码失败"}]
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let mp3Bytes = Data([0x49, 0x44, 0x33, 0x01, 0x02])
        let wavBytes = Data("RIFF-wav-payload".utf8)
        let parts = [
            UploadedFilePart(filename: "咏鹅.mp3", data: mp3Bytes, contentType: "audio/mpeg"),
            UploadedFilePart(filename: "小星星.wav", data: wavBytes),
        ]

        let result = try await makeClient().uploadTracks(files: parts, category: "poem", addToWeekly: false)

        XCTAssertEqual(result.created.map(\.id), [21])
        XCTAssertEqual(result.created.first?.title, "咏鹅")
        XCTAssertEqual(result.errors, [UploadErrorItem(filename: "bad.ogg", error: "转码失败")])

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/tracks/upload")
        XCTAssertGreaterThanOrEqual(request.timeoutInterval, 120)
        XCTAssertEqual(request.timeoutInterval, APIClient.libraryImportTimeout, accuracy: 0.01)

        let contentType = try XCTUnwrap(request.value(forHTTPHeaderField: "Content-Type"))
        XCTAssertTrue(contentType.hasPrefix("multipart/form-data; boundary="))
        let boundary = String(contentType.dropFirst("multipart/form-data; boundary=".count))
        XCTAssertFalse(boundary.isEmpty)

        let bodyData = try XCTUnwrap(snapshot.bodies.first)
        let bodyText = String(decoding: bodyData, as: UTF8.self)
        XCTAssertTrue(bodyText.hasPrefix("--\(boundary)\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Disposition: form-data; name=\"category\"\r\n\r\npoem\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Disposition: form-data; name=\"add_to_weekly\"\r\n\r\nfalse\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Disposition: form-data; name=\"files\"; filename=\"咏鹅.mp3\"\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Type: audio/mpeg\r\n\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Disposition: form-data; name=\"files\"; filename=\"小星星.wav\"\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Type: application/octet-stream\r\n\r\n"))
        XCTAssertTrue(bodyText.hasSuffix("--\(boundary)--\r\n"))
        XCTAssertEqual(bodyText.components(separatedBy: "name=\"files\"").count - 1, 2)
        XCTAssertNotNil(bodyData.range(of: mp3Bytes))
        XCTAssertNotNil(bodyData.range(of: wavBytes))
    }

    func testUploadTracksSendsAddToWeeklyTrueWhenEnabled() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"created": [], "errors": []}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().uploadTracks(
            files: [UploadedFilePart(filename: "a.m4a", data: Data([0x00]))],
            category: "song",
            addToWeekly: true
        )
        XCTAssertEqual(result.created, [])
        XCTAssertEqual(result.errors, [])

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.url?.path, "/api/tracks/upload")
        let bodyData = try XCTUnwrap(snapshot.bodies.first)
        let bodyText = String(decoding: bodyData, as: UTF8.self)
        XCTAssertTrue(bodyText.contains("name=\"add_to_weekly\"\r\n\r\ntrue\r\n"))
        XCTAssertTrue(bodyText.contains("name=\"category\"\r\n\r\nsong\r\n"))
        XCTAssertTrue(bodyText.contains("name=\"files\"; filename=\"a.m4a\""))
    }

    // MARK: - scanLocalTracks

    func testScanLocalTracksPostsWithoutBodyAndReturnsAdded() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"added": 4}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let added = try await makeClient().scanLocalTracks()

        XCTAssertEqual(added, 4)

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/tracks/scan")
        XCTAssertNil(request.value(forHTTPHeaderField: "Content-Type"))
        XCTAssertNil(snapshot.bodies.first)
    }

    // MARK: - Error detail

    func testImportEndpointsSurfaceChineseServerDetail() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "请输入搜索关键词"}"#.utf8)
            return (self.response(400, url: request.url!), data)
        }
        do {
            _ = try await makeClient().searchBilibiliCandidates(query: " ", category: "song")
            XCTFail("应抛出 server 错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 400)
            XCTAssertEqual(error.errorDescription, "请输入搜索关键词")
        }

        MockURLProtocol.reset()
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "导入失败：不支持的链接"}"#.utf8)
            return (self.response(400, url: request.url!), data)
        }
        do {
            _ = try await makeClient().importTrackURL(url: "bad", category: "song")
            XCTFail("应抛出 server 错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 400)
            XCTAssertEqual(error.errorDescription, "导入失败：不支持的链接")
        }

        MockURLProtocol.reset()
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "上传文件不是有效音频"}"#.utf8)
            return (self.response(400, url: request.url!), data)
        }
        do {
            _ = try await makeClient().uploadTracks(
                files: [UploadedFilePart(filename: "x.mp3", data: Data([0x00]))],
                category: "song",
                addToWeekly: true
            )
            XCTFail("应抛出 server 错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 400)
            XCTAssertEqual(error.errorDescription, "上传文件不是有效音频")
        }
    }
}
