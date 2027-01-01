import XCTest
@testable import BaiMaoCore

final class AnimalsAPITests: XCTestCase {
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

    private func queryItems(_ request: URLRequest) -> [URLQueryItem] {
        guard let url = request.url else { return [] }
        return URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
    }

    // MARK: - fetchAnimals

    func testFetchAnimalsGetsSfxListAndDecodesResponse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "animals": [
                {"id":"dog","name":"小狗","emoji":"🐶","filename":"dog.mp3","sound_word":"汪汪叫","aliases":["小狗","汪汪"],"audio_path":"/tmp/dog.mp3","available":true,"duration_sec":6.2},
                {"id":"cat","name":"小猫","emoji":"🐱","filename":"cat.mp3","sound_word":"喵喵叫","aliases":[],"audio_path":null,"available":false,"duration_sec":0.0}
              ],
              "available_count": 1,
              "game": {"active": false, "phase": "idle", "total": 0, "current_index": -1, "status_text": "", "animals": []}
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let responseData = try await makeClient().fetchAnimals()

        XCTAssertEqual(responseData.animals.count, 2)
        XCTAssertEqual(responseData.availableCount, 1)
        XCTAssertEqual(responseData.animals[0].id, "dog")
        XCTAssertEqual(responseData.animals[1].available, false)
        XCTAssertEqual(responseData.game?.phase, "idle")

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/sfx/animals")
        XCTAssertTrue(queryItems(request).isEmpty)
    }

    // MARK: - playAnimal

    func testPlayAnimalPostsPathWithAnnounceFalseQuery() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": true, "animal": "dog", "name": "小狗", "played_sec": 7.2}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        try await makeClient().playAnimal(id: "dog")

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/sfx/animals/dog/play")
        let items = queryItems(request)
        XCTAssertEqual(items.count, 1)
        XCTAssertEqual(items.first?.name, "announce")
        XCTAssertEqual(items.first?.value, "false")
        XCTAssertEqual(request.url?.query, "announce=false")
    }

    func testPlayAnimalPropagatesAnnounceTrue() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": true, "animal": "duck"}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        try await makeClient().playAnimal(id: "duck", announce: true)

        let request = try XCTUnwrap(MockURLProtocol.snapshot().requests.first)
        XCTAssertEqual(queryItems(request).first?.value, "true")
    }

    func testPlayAnimalThrowsOnOkFalseResponse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": false, "animal": "cat", "reason": "file_missing"}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        do {
            try await makeClient().playAnimal(id: "cat")
            XCTFail("应当抛出错误")
        } catch let error as AnimalsAPIError {
            XCTAssertEqual(error.errorDescription, "本地尚未下载该动物原声文件")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    func testPlayAnimalParses404Detail() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail":"本地尚未下载小猫原声文件"}"#.utf8)
            return (self.response(404, url: request.url!), data)
        }

        do {
            try await makeClient().playAnimal(id: "cat")
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 404)
            XCTAssertEqual(error.errorDescription, "本地尚未下载小猫原声文件")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    func testPlayAnimalMalformedResponseThrowsDecodingError() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data("not-json".utf8)
            return (self.response(200, url: request.url!), data)
        }

        do {
            try await makeClient().playAnimal(id: "dog")
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            if case .decoding = error {
                // 预期：响应解码失败。
            } else {
                XCTFail("期望 decoding 错误，实际：\(error)")
            }
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    // MARK: - startAnimalGame

    func testStartAnimalGamePostsGapSecBodyAndParsesGame() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "ok": true,
              "game": {
                "active": true,
                "phase": "intro",
                "total": 2,
                "current_index": 0,
                "status_text": "准备播放 2 种动物声音，中间间隔 5 秒...",
                "animals": [
                  {"id":"dog","name":"小狗","emoji":"🐶","sound_word":"汪汪叫"},
                  {"id":"cat","name":"小猫","emoji":"🐱","sound_word":"喵喵叫"}
                ]
              }
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let game = try await makeClient().startAnimalGame()

        XCTAssertTrue(game.active)
        XCTAssertEqual(game.phase, "intro")
        XCTAssertEqual(game.total, 2)
        XCTAssertEqual(game.animals.map(\.name), ["小狗", "小猫"])

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/game/animals/start")
        XCTAssertTrue(queryItems(request).isEmpty)
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try XCTUnwrap(snapshot.bodies.first)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json.keys.sorted(), ["gap_sec"])
        XCTAssertEqual(try XCTUnwrap(json["gap_sec"] as? Double), 5.0, accuracy: 0.0001)
        XCTAssertNil(json["count"])
    }

    func testStartAnimalGameSendsCustomGapSec() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": true, "game": {"active": true, "phase": "intro", "total": 2, "current_index": 0, "status_text": "", "animals": []}}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        _ = try await makeClient().startAnimalGame(gapSec: 2.5)

        let body = try XCTUnwrap(MockURLProtocol.snapshot().bodies.first)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(try XCTUnwrap(json["gap_sec"] as? Double), 2.5, accuracy: 0.0001)
    }

    func testStartAnimalGameThrowsNoAnimalSFXMessage() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": false, "reason": "no_animal_sfx"}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        do {
            _ = try await makeClient().startAnimalGame()
            XCTFail("应当抛出错误")
        } catch let error as AnimalsAPIError {
            XCTAssertEqual(error.errorDescription, "本地还没有准备好动物原声文件，请先下载动物音效包哦")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    func testStartAnimalGameThrowsWhenGameMissingOrServerRejects() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": false}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }
        do {
            _ = try await makeClient().startAnimalGame()
            XCTFail("应当抛出错误")
        } catch let error as AnimalsAPIError {
            XCTAssertEqual(error.errorDescription, "启动动物游戏失败")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }

        MockURLProtocol.reset()
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "本地还没有准备好动物原声文件"}"#.utf8)
            return (self.response(400, url: request.url!), data)
        }
        do {
            _ = try await makeClient().startAnimalGame()
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 400)
            XCTAssertEqual(error.errorDescription, "本地还没有准备好动物原声文件")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    // MARK: - stopAnimalGame

    func testStopAnimalGamePostsAndParsesGame() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": true, "game": {"active": false, "phase": "idle", "total": 0, "current_index": -1, "status_text": "", "animals": []}}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let game = try await makeClient().stopAnimalGame()

        XCTAssertFalse(game.active)
        XCTAssertEqual(game.phase, "idle")
        XCTAssertEqual(game.currentIndex, -1)

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/game/animals/stop")
        XCTAssertTrue(queryItems(request).isEmpty)
    }

    func testStopAnimalGameThrowsWhenGameMissing() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"ok": true}"#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        do {
            _ = try await makeClient().stopAnimalGame()
            XCTFail("应当抛出错误")
        } catch let error as AnimalsAPIError {
            XCTAssertEqual(error.errorDescription, "停止动物声音播放失败")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }
}
