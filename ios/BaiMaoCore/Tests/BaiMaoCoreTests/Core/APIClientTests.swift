import XCTest
@testable import BaiMaoCore

final class MockURLProtocol: URLProtocol {
    static let lock = NSLock()
    static var requestHandler: ((URLRequest) throws -> (HTTPURLResponse, Data))?
    static var capturedRequests: [URLRequest] = []
    static var capturedBodies: [Data] = []

    static func reset() {
        lock.lock()
        requestHandler = nil
        capturedRequests = []
        capturedBodies = []
        lock.unlock()
    }

    static func setHandler(_ handler: @escaping (URLRequest) throws -> (HTTPURLResponse, Data)) {
        lock.lock()
        requestHandler = handler
        lock.unlock()
    }

    static func snapshot() -> (requests: [URLRequest], bodies: [Data]) {
        lock.lock()
        defer { lock.unlock() }
        return (capturedRequests, capturedBodies)
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let body = MockURLProtocol.readBody(request)
        MockURLProtocol.lock.lock()
        MockURLProtocol.capturedRequests.append(request)
        if let body {
            MockURLProtocol.capturedBodies.append(body)
        }
        let handler = MockURLProtocol.requestHandler
        MockURLProtocol.lock.unlock()

        guard let handler else {
            client?.urlProtocol(self, didFailWithError: URLError(.unknown))
            return
        }
        do {
            let (response, data) = try handler(request)
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}

    private static func readBody(_ request: URLRequest) -> Data? {
        if let data = request.httpBody {
            return data
        }
        guard let stream = request.httpBodyStream else {
            return nil
        }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while true {
            let count = stream.read(&buffer, maxLength: buffer.count)
            if count <= 0 { break }
            data.append(buffer, count: count)
        }
        return data
    }
}

final class APIClientTests: XCTestCase {
    private struct HealthStub: Decodable, Equatable {
        let status: String
        let version: String
    }

    private struct BodyStub: Encodable {
        let title: String
        let category: String
    }

    private struct CreatedStub: Decodable, Equatable {
        let created: [String]
        let errors: [String]
    }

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

    private func response(_ status: Int, url: URL, body: Data = Data()) -> HTTPURLResponse {
        HTTPURLResponse(
            url: url,
            statusCode: status,
            httpVersion: "HTTP/1.1",
            headerFields: ["Content-Type": "application/json"]
        )!
    }

    func testGetBuildsURLQueryHeadersAndDecodesResponse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"status": "ok", "version": "1.0.0"}"#.utf8)
            return (self.response(200, url: request.url!, body: data), data)
        }

        let client = makeClient()
        let result: HealthStub = try await client.get(
            "/api/health",
            query: ["q": "小星星 白猫", "limit": "10"]
        )
        XCTAssertEqual(result, HealthStub(status: "ok", version: "1.0.0"))

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/health")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Accept"), "application/json")
        XCTAssertNil(request.value(forHTTPHeaderField: "Content-Type"))
        XCTAssertEqual(request.timeoutInterval, APIClient.defaultTimeout, accuracy: 0.01)

        let components = try XCTUnwrap(URLComponents(url: request.url!, resolvingAgainstBaseURL: false))
        let items = Dictionary(uniqueKeysWithValues: (components.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        XCTAssertEqual(items["q"], "小星星 白猫")
        XCTAssertEqual(items["limit"], "10")
        // 中文与空格必须 percent-encoding，空格编码为 %20。
        let absolute = request.url!.absoluteString
        XCTAssertTrue(absolute.contains("%E5%B0%8F%E6%98%9F%E6%98%9F"))
        XCTAssertTrue(absolute.contains("%20"))
    }

    func testPostJSONBodyAndContentType() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": true}"#.utf8)
            return (self.response(200, url: request.url!, body: data), data)
        }

        let client = makeClient()
        let result: JSONValue = try await client.post(
            "/api/tracks",
            body: BodyStub(title: "小星星", category: "song")
        )
        XCTAssertEqual(result["ok"]?.boolValue, true)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try XCTUnwrap(snapshot.bodies.first)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: String])
        XCTAssertEqual(json, ["title": "小星星", "category": "song"])
    }

    func testPatchAndPutUseJSONValueBody() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"settings": {}}"#.utf8)
            return (self.response(200, url: request.url!, body: data), data)
        }

        let client = makeClient()
        let _: JSONValue = try await client.patch(
            "/api/settings",
            json: .object(["role_name": .string("小白")])
        )
        let _: JSONValue = try await client.put(
            "/api/playlists/weekly",
            json: .object(["track_ids": .array([.number(1), .number(2)])])
        )

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.map { $0.httpMethod }, ["PATCH", "PUT"])
        XCTAssertEqual(snapshot.requests[0].url?.path, "/api/settings")
        XCTAssertEqual(snapshot.requests[1].url?.path, "/api/playlists/weekly")
        let patchBody = try XCTUnwrap(JSONValue.parse(snapshot.bodies[0]))
        XCTAssertEqual(patchBody["role_name"]?.stringValue, "小白")
        let putBody = try XCTUnwrap(JSONValue.parse(snapshot.bodies[1]))
        XCTAssertEqual(putBody["track_ids"]?[1]?.intValue, 2)
    }

    func testDeleteSupportsEmptyResponseAndJSONValue() async throws {
        MockURLProtocol.setHandler { request in
            if request.url?.path == "/api/tracks/9" {
                let data = Data(#"{"deleted": true, "id": 9}"#.utf8)
                return (self.response(200, url: request.url!, body: data), data)
            }
            return (self.response(204, url: request.url!), Data())
        }

        let client = makeClient()
        let deleted: JSONValue = try await client.delete("/api/tracks/9")
        XCTAssertEqual(deleted["deleted"]?.boolValue, true)
        XCTAssertEqual(deleted["id"]?.intValue, 9)

        let empty: EmptyResponse = try await client.delete("/api/tracks/10")
        XCTAssertEqual(empty, EmptyResponse())

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.map { $0.httpMethod }, ["DELETE", "DELETE"])
        XCTAssertNoThrow(try client.makeURL(path: "/api/tracks", query: ["q": "白猫"]))
    }

    func testServerErrorParsesStringDetail() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "参考音频文件过小"}"#.utf8)
            return (self.response(400, url: request.url!, body: data), data)
        }

        let client = makeClient()
        do {
            let _: JSONValue = try await client.post(
                "/api/settings/voice-ref",
                body: BodyStub(title: "x", category: "song")
            )
            XCTFail("应抛出 server 错误")
        } catch let error as APIError {
            guard case .server(let status, let detail) = error else {
                return XCTFail("期望 .server，实际 \(error)")
            }
            XCTAssertEqual(status, 400)
            XCTAssertEqual(detail, "参考音频文件过小")
            XCTAssertEqual(error.errorDescription, "参考音频文件过小")
            XCTAssertEqual(error.serverStatus, 400)
        }
    }

    func testServerErrorParsesArrayDetail() async throws {
        let payload = """
        {"detail": [{"loc": ["body", "file"], "msg": "Field required", "type": "missing"}, {"msg": "第二个错误"}]}
        """
        MockURLProtocol.setHandler { request in
            let data = Data(payload.utf8)
            return (self.response(422, url: request.url!, body: data), data)
        }

        let client = makeClient()
        do {
            let _: JSONValue = try await client.get("/api/tracks")
            XCTFail("应抛出 server 错误")
        } catch let error as APIError {
            guard case .server(let status, let detail) = error else {
                return XCTFail("期望 .server，实际 \(error)")
            }
            XCTAssertEqual(status, 422)
            XCTAssertEqual(detail, "Field required；第二个错误")
            XCTAssertEqual(error.errorDescription, "Field required；第二个错误")
        }
    }

    func testNonJSONErrorFallsBackToTextOrStatus() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data("upstream timeout".utf8)
            return (self.response(502, url: request.url!, body: data), data)
        }

        let client = makeClient()
        do {
            let _: JSONValue = try await client.get("/api/health")
            XCTFail("应抛出 server 错误")
        } catch let error as APIError {
            guard case .server(let status, let detail) = error else {
                return XCTFail("期望 .server，实际 \(error)")
            }
            XCTAssertEqual(status, 502)
            XCTAssertEqual(detail, "upstream timeout")
        }

        XCTAssertEqual(APIClient.extractDetail(from: Data(), status: 503), "HTTP 503")
    }

    func testDecodingFailureThrowsDecodingError() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data("not json".utf8)
            return (self.response(200, url: request.url!, body: data), data)
        }

        let client = makeClient()
        do {
            let _: HealthStub = try await client.get("/api/health")
            XCTFail("应抛出 decoding 错误")
        } catch let error as APIError {
            guard case .decoding = error else {
                return XCTFail("期望 .decoding，实际 \(error)")
            }
            XCTAssertNotNil(error.errorDescription)
        }
    }

    func testTransportFailureThrowsTransportError() async throws {
        MockURLProtocol.setHandler { _ in
            throw URLError(.notConnectedToInternet)
        }

        let client = makeClient()
        do {
            let _: HealthStub = try await client.get("/api/health")
            XCTFail("应抛出 transport 错误")
        } catch let error as APIError {
            guard case .transport = error else {
                return XCTFail("期望 .transport，实际 \(error)")
            }
            XCTAssertNotNil(error.errorDescription)
        }
    }

    func testMultipartUploadBuildsBoundaryFieldsAndFiles() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"created": ["a.mp3"], "errors": []}"#.utf8)
            return (self.response(200, url: request.url!, body: data), data)
        }

        let client = makeClient()
        let files = [
            UploadFile(filename: "a.mp3", data: Data([0x49, 0x44, 0x33, 0x01]), mimeType: "audio/mpeg"),
            UploadFile(filename: "b.wav", data: Data("RIFF-bytes".utf8), mimeType: "audio/wav"),
        ]
        let result: CreatedStub = try await client.upload(
            "/api/tracks/upload",
            fields: ["category": "song", "add_to_weekly": "true"],
            files: files
        )
        XCTAssertEqual(result, CreatedStub(created: ["a.mp3"], errors: []))

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/tracks/upload")
        let contentType = try XCTUnwrap(request.value(forHTTPHeaderField: "Content-Type"))
        XCTAssertTrue(contentType.hasPrefix("multipart/form-data; boundary="))
        let boundary = String(contentType.dropFirst("multipart/form-data; boundary=".count))
        XCTAssertTrue(boundary.hasPrefix("BaiMaoBoundary-"))

        let bodyData = try XCTUnwrap(snapshot.bodies.first)
        let bodyText = String(decoding: bodyData, as: UTF8.self)
        XCTAssertTrue(bodyText.contains("--\(boundary)\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Disposition: form-data; name=\"category\"\r\n\r\nsong\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Disposition: form-data; name=\"add_to_weekly\"\r\n\r\ntrue\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Disposition: form-data; name=\"files\"; filename=\"a.mp3\"\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Type: audio/mpeg\r\n\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Disposition: form-data; name=\"files\"; filename=\"b.wav\"\r\n"))
        XCTAssertTrue(bodyText.contains("Content-Type: audio/wav\r\n\r\n"))
        XCTAssertTrue(bodyText.hasSuffix("--\(boundary)--\r\n"))
        XCTAssertEqual(bodyText.components(separatedBy: "name=\"files\"").count - 1, 2)
        // 二进制原样写入。
        XCTAssertNotNil(bodyData.range(of: Data([0x49, 0x44, 0x33, 0x01])))
    }

    func testMultipartBodyBuilderIsDeterministicInFieldOrder() {
        let client = makeClient()
        let result = client.buildMultipartBody(
            fields: ["b": "2", "a": "1"],
            files: [UploadFile(filename: "x.bin", data: Data([0x00, 0xFF]))]
        )
        let text = String(decoding: result.body, as: UTF8.self)
        let aRange = text.range(of: "name=\"a\"")!
        let bRange = text.range(of: "name=\"b\"")!
        XCTAssertTrue(aRange.lowerBound < bRange.lowerBound)
        XCTAssertTrue(text.contains("name=\"files\"; filename=\"x.bin\""))
        XCTAssertTrue(text.hasSuffix("--\(result.boundary)--\r\n"))
    }

    func testTransferUsesLongerTimeout() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"created": [], "errors": []}"#.utf8)
            return (self.response(200, url: request.url!, body: data), data)
        }
        let client = makeClient()
        let result: CreatedStub = try await client.transfer(
            "/api/tracks/import-url",
            body: BodyStub(title: "x", category: "song")
        )
        XCTAssertEqual(result, CreatedStub(created: [], errors: []))

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.timeoutInterval, APIClient.transferTimeout, accuracy: 0.01)
    }
}
