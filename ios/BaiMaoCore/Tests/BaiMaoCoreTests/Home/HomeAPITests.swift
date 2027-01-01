import XCTest
@testable import BaiMaoCore

final class HomeAPITests: XCTestCase {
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

    func testSetPlaybackVolumePostsActionAndValue() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "ok": true,
              "interaction_state": "PLAYING_MEDIA",
              "playback": {"status": "playing", "volume": 0.35, "max_volume_cap": 0.7}
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().setPlaybackVolume(0.35)

        XCTAssertEqual(result.interactionState, "PLAYING_MEDIA")
        let playback = try XCTUnwrap(result.playback)
        XCTAssertEqual(playback.volume, 0.35, accuracy: 0.0001)

        let snapshot = MockURLProtocol.snapshot()
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(snapshot.requests.count, 1)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/playback/control")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try XCTUnwrap(snapshot.bodies.first)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["action"] as? String, "volume")
        XCTAssertEqual(try XCTUnwrap(json["value"] as? Double), 0.35, accuracy: 0.0001)
    }

    func testSetPlaybackVolumePropagatesAPIError() async {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail":"音量调节失败"}"#.utf8)
            return (self.response(500, url: request.url!), data)
        }

        do {
            _ = try await makeClient().setPlaybackVolume(0.4)
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 500)
            XCTAssertEqual(error.errorDescription, "音量调节失败")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }
}
