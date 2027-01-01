import XCTest
@testable import BaiMaoCore

final class SettingsAPITests: XCTestCase {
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

    // MARK: - fetchHealth

    func testFetchHealthGetsHealthAndDecodesEngines() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "status": "ok",
              "version": "1.2.3",
              "lan_ip": "192.168.1.20",
              "interaction_state": "IDLE",
              "engines": {
                "kws": {"ready": true, "detail": "ok"},
                "vad": {"ready": true},
                "asr": {"ready": true},
                "tts": {"name": "qwen3_api", "ready": true, "detail": "RTX"},
                "llm": {"online": true, "server_reachable": true, "detail": "已加载 1 个模型", "available_models": ["qwen3-8b"]}
              }
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let health = try await makeClient().fetchHealth()

        XCTAssertEqual(health.status, "ok")
        XCTAssertEqual(health.version, "1.2.3")
        XCTAssertEqual(health.lanIp, "192.168.1.20")
        XCTAssertEqual(health.engines.llm.online, true)
        XCTAssertEqual(health.engines.llm.availableModels, ["qwen3-8b"])
        XCTAssertEqual(health.engines.tts.name, "qwen3_api")

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/health")
        XCTAssertTrue(snapshot.bodies.isEmpty)
    }

    // MARK: - fetchSettings

    func testFetchSettingsGetsEnvelopeAndDecodesSettings() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "settings": {
                "role_name": "小白",
                "wake_word": "小白小白",
                "child_name": "豆豆",
                "child_age_months": 30,
                "continuous_conversation_enabled": false,
                "continuous_conversation_timeout_sec": 90,
                "output_device_name": "JBL",
                "resolved_output_device": "JBL Pulse 3",
                "max_volume_cap": 0.65,
                "llm_base_url": "http://127.0.0.1:1234/v1",
                "llm_model": "qwen3-8b",
                "llm_disable_thinking": false,
                "llm_thinking_budget_tokens": 192,
                "tts_engine": "qwen3_api",
                "qwen3_tts_voice": "vivian",
                "qwen3_tts_api_url": "http://192.168.1.10:50080",
                "poem_target_chars_per_sec": 1.7,
                "enable_bilibili_search": false
              }
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let settings = try await makeClient().fetchSettings()

        XCTAssertEqual(settings.roleName, "小白")
        XCTAssertEqual(settings.wakeWord, "小白小白")
        XCTAssertEqual(settings.childName, "豆豆")
        XCTAssertEqual(settings.childAgeMonths, 30)
        XCTAssertFalse(settings.continuousConversationEnabled)
        XCTAssertEqual(settings.continuousConversationTimeoutSec, 90)
        XCTAssertEqual(settings.outputDeviceName, "JBL")
        XCTAssertEqual(settings.resolvedOutputDevice, "JBL Pulse 3")
        XCTAssertEqual(settings.maxVolumeCap, 0.65, accuracy: 0.0001)
        XCTAssertEqual(settings.llmBaseUrl, "http://127.0.0.1:1234/v1")
        XCTAssertEqual(settings.llmModel, "qwen3-8b")
        XCTAssertFalse(settings.llmDisableThinking)
        XCTAssertEqual(settings.llmThinkingBudgetTokens, 192)
        XCTAssertEqual(settings.ttsEngine, "qwen3_api")
        XCTAssertEqual(settings.qwen3TtsVoice, "vivian")
        XCTAssertEqual(settings.qwen3TtsApiUrl, "http://192.168.1.10:50080")
        XCTAssertEqual(settings.poemTargetCharsPerSec, 1.7, accuracy: 0.0001)
        XCTAssertFalse(settings.enableBilibiliSearch)

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/settings")
    }

    // MARK: - patchSettings

    func testPatchSettingsPatchesJSONBodyAndReturnsUpdatedSettings() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "settings": {
                "role_name": "小白",
                "llm_disable_thinking": false,
                "max_volume_cap": 0.8
              }
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let updated = try await makeClient().patchSettings([
            "role_name": .string("小白"),
            "llm_disable_thinking": .bool(false),
            "max_volume_cap": .number(0.8),
        ])

        XCTAssertEqual(updated.roleName, "小白")
        XCTAssertFalse(updated.llmDisableThinking)
        XCTAssertEqual(updated.maxVolumeCap, 0.8, accuracy: 0.0001)

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "PATCH")
        XCTAssertEqual(request.url?.path, "/api/settings")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try XCTUnwrap(snapshot.bodies.first)
        let json = try XCTUnwrap(JSONValue.parse(body))
        XCTAssertEqual(json["role_name"]?.stringValue, "小白")
        XCTAssertEqual(json["llm_disable_thinking"]?.boolValue, false)
        XCTAssertEqual(json["max_volume_cap"]?.doubleValue ?? 0, 0.8, accuracy: 0.0001)
        XCTAssertEqual(json.objectValue?.keys.sorted(), ["llm_disable_thinking", "max_volume_cap", "role_name"])
    }

    func testPatchSettingsParsesServerDetailError() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "max_volume_cap 超出范围"}"#.utf8)
            return (self.response(422, url: request.url!), data)
        }

        do {
            _ = try await makeClient().patchSettings(["max_volume_cap": .number(5)])
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 422)
            XCTAssertEqual(error.errorDescription, "max_volume_cap 超出范围")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    func testFetchSettingsMissingEnvelopeThrowsDecodingError() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data("{}".utf8)
            return (self.response(200, url: request.url!), data)
        }

        do {
            _ = try await makeClient().fetchSettings()
            XCTFail("应当抛出解码错误")
        } catch let error as APIError {
            guard case .decoding = error else {
                return XCTFail("期望 .decoding，实际 \(error)")
            }
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    // MARK: - testLLMConnection

    func testTestLLMConnectionPostsWithoutBodyAndDecodesResponse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "online": false,
              "models": [],
              "latency_ms": 18,
              "error": "无法连接 http://127.0.0.1:1234/v1，请确认 LM Studio 本地服务已开启"
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().testLLMConnection()

        XCTAssertFalse(result.online)
        XCTAssertEqual(result.models, [])
        XCTAssertEqual(result.latencyMs, 18)
        XCTAssertEqual(result.error, "无法连接 http://127.0.0.1:1234/v1，请确认 LM Studio 本地服务已开启")

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/settings/test-llm")
        XCTAssertNil(request.value(forHTTPHeaderField: "Content-Type"))
        XCTAssertTrue(snapshot.bodies.isEmpty)
    }

    // MARK: - testTTSVoice

    func testTestTTSVoicePostsAndDecodesResponse() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "ok": true,
              "engine": "qwen3_api",
              "detail": "Qwen3-TTS API",
              "actual_detail": "Qwen3-TTS API (CUDA)",
              "duration_sec": 1.5,
              "elapsed_ms": 777
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let result = try await makeClient().testTTSVoice()

        XCTAssertEqual(result.ok, true)
        XCTAssertEqual(result.engine, "qwen3_api")
        XCTAssertEqual(result.actualDetail, "Qwen3-TTS API (CUDA)")
        XCTAssertEqual(result.elapsedMs, 777)
        XCTAssertEqual(result.durationSec ?? 0, 1.5, accuracy: 0.0001)

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/settings/test-tts")
        XCTAssertNil(request.value(forHTTPHeaderField: "Content-Type"))
        XCTAssertTrue(snapshot.bodies.isEmpty)
    }

    func testTestTTSVoicePropagatesServerError() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"{"detail": "TTS 服务不可达"}"#.utf8)
            return (self.response(503, url: request.url!), data)
        }

        do {
            _ = try await makeClient().testTTSVoice()
            XCTFail("应当抛出错误")
        } catch let error as APIError {
            XCTAssertEqual(error.serverStatus, 503)
            XCTAssertEqual(error.errorDescription, "TTS 服务不可达")
        } catch {
            XCTFail("错误类型不符：\(error)")
        }
    }

    // MARK: - fetchAudioDevices

    func testFetchAudioDevicesGetsDevicesAndDecodesLists() async throws {
        MockURLProtocol.setHandler { request in
            let data = Data(#"""
            {
              "current_output": "Speakers",
              "current_local_mic": "Wireless Mic",
              "outputs": [
                {"index": 0, "name": "Speakers", "hostapi": "Windows WASAPI", "sample_rate": 48000, "is_hfp_warning": false, "channels": 2, "is_default": true},
                {"index": 1, "name": "Headset", "hostapi": "MME", "sample_rate": 44100, "is_hfp_warning": true, "channels": 1, "is_default": false}
              ],
              "inputs": [
                {"index": 2, "name": "Wireless Mic", "hostapi": "Windows WASAPI", "sample_rate": 16000, "is_hfp_warning": false, "channels": 1, "is_default": false}
              ]
            }
            """#.utf8)
            return (self.response(200, url: request.url!), data)
        }

        let devices = try await makeClient().fetchAudioDevices()

        XCTAssertEqual(devices.currentOutput, "Speakers")
        XCTAssertEqual(devices.currentLocalMic, "Wireless Mic")
        XCTAssertEqual(devices.outputs.map(\.name), ["Speakers", "Headset"])
        XCTAssertEqual(devices.outputs[1].isHfpWarning, true)
        XCTAssertEqual(devices.inputs.map(\.name), ["Wireless Mic"])

        let snapshot = MockURLProtocol.snapshot()
        XCTAssertEqual(snapshot.requests.count, 1)
        let request = try XCTUnwrap(snapshot.requests.first)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.url?.path, "/api/audio/devices")
    }
}
