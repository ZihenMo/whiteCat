import XCTest
@testable import BaiMaoCore

final class APIClientSessionTests: XCTestCase {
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

    func testInterruptPlaybackPostsActionAndDecodesResult() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "ok": true,
              "interaction_state": "IDLE",
              "playback": {"status": "idle", "volume": 0.3, "output_device": "Speaker", "current_track": null}
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().interruptPlayback()

        XCTAssertEqual(result.interactionState, "IDLE")
        let playback = try XCTUnwrap(result.playback)
        XCTAssertEqual(playback.status, "idle")
        XCTAssertEqual(playback.volume, 0.3, accuracy: 0.0001)
        XCTAssertEqual(playback.outputDevice, "Speaker")
        XCTAssertNil(playback.currentTrack)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/playback/control")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try XCTUnwrap(snapshot.bodies.first)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: String])
        XCTAssertEqual(json, ["action": "interrupt"])
    }

    func testInterruptPlaybackPropagatesAPIError() async {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail":"播放控制失败"}"#.utf8)
            return (self.response(500, url: request.url!), data)
        }

        do {
            _ = try await makeClient().interruptPlayback()
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 500)
            XCTAssertEqual(error.errorDescription, "播放控制失败")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    func testFetchSettingsSnapshotGetsSettingsAndDecodesFields() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "settings": {
                "role_name": "小白",
                "wake_word": "小白小白",
                "continuous_conversation_enabled": false,
                "max_volume_cap": 0.9,
                "wake_extra": "keep"
              }
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let settings = try await makeClient().fetchSettingsSnapshot()

        XCTAssertEqual(settings.roleName, "小白")
        XCTAssertEqual(settings.wakeWord, "小白小白")
        XCTAssertFalse(settings.continuousConversationEnabled)
        XCTAssertEqual(settings.maxVolumeCap, 0.9, accuracy: 0.0001)
        XCTAssertEqual(settings.raw["wake_extra"]?.stringValue, "keep")

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/settings")
        XCTAssertNil(request.value(forHTTPHeaderField: "Content-Type"))
    }

    func testFetchSettingsSnapshotPropagatesServerAndDecodingErrors() async {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail":"设置读取失败"}"#.utf8)
            return (self.response(503, url: request.url!), data)
        }
        do {
            _ = try await makeClient().fetchSettingsSnapshot()
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 503)
            XCTAssertEqual(error.errorDescription, "设置读取失败")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }

        MockURLProtocol.reset()
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"unexpected": true}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }
        do {
            _ = try await makeClient().fetchSettingsSnapshot()
            XCTFail("应当抛出解码错误")
        } catch let error as APIError {
            if case .decoding = error {
                // expected
            } else {
                XCTFail("应抛出 decoding 错误：\(error)")
            }
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }
}
