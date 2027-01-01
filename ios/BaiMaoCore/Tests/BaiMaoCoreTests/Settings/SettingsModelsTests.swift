import XCTest
@testable import BaiMaoCore

final class SettingsModelsTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try JSONDecoder().decode(T.self, from: Data(json.utf8))
    }

    // MARK: - Audio devices

    func testAudioDevicesResponseDecodesFullAndMinimalDeviceFields() throws {
        let json = #"""
        {
          "current_output": "JBL Pulse 3",
          "current_local_mic": "Wireless Mic",
          "outputs": [
            {"index": 3, "name": "Speakers (Realtek)", "hostapi": "Windows WASAPI", "sample_rate": 48000, "is_hfp_warning": false, "channels": 2, "is_default": true},
            {"name": "Minimal Output"}
          ],
          "inputs": [
            {"index": 1, "name": "Microphone", "hostapi": "MME", "sample_rate": 44100, "is_hfp_warning": true, "channels": 1, "is_default": false}
          ]
        }
        """#
        let response = try decode(AudioDevicesResponse.self, json)
        XCTAssertEqual(response.currentOutput, "JBL Pulse 3")
        XCTAssertEqual(response.currentLocalMic, "Wireless Mic")
        XCTAssertEqual(response.outputs.count, 2)
        XCTAssertEqual(response.outputs[0].index, 3)
        XCTAssertEqual(response.outputs[0].name, "Speakers (Realtek)")
        XCTAssertEqual(response.outputs[0].hostapi, "Windows WASAPI")
        XCTAssertEqual(try XCTUnwrap(response.outputs[0].sampleRate), 48000, accuracy: 0.0001)
        XCTAssertEqual(response.outputs[0].isHfpWarning, false)
        XCTAssertEqual(response.outputs[0].channels, 2)
        XCTAssertEqual(response.outputs[0].isDefault, true)
        XCTAssertEqual(response.outputs[1].name, "Minimal Output")
        XCTAssertNil(response.outputs[1].hostapi)
        XCTAssertNil(response.outputs[1].isHfpWarning)
        XCTAssertEqual(response.inputs.count, 1)
        XCTAssertEqual(response.inputs[0].isHfpWarning, true)
    }

    func testAudioDevicesResponseDefaultsMissingListsAndCurrentNames() throws {
        let response = try decode(AudioDevicesResponse.self, "{}")
        XCTAssertNil(response.currentOutput)
        XCTAssertNil(response.currentLocalMic)
        XCTAssertTrue(response.outputs.isEmpty)
        XCTAssertTrue(response.inputs.isEmpty)
    }

    // MARK: - TestLLMResponse

    func testTestLLMResponseDecodesSuccess() throws {
        let json = #"""
        {
          "online": true,
          "models": ["qwen3-8b", "qwen2.5"],
          "resolved_model": "qwen3-8b",
          "sample_reply": "你好呀，我在。",
          "latency_ms": 412,
          "error": null
        }
        """#
        let response = try decode(TestLLMResponse.self, json)
        XCTAssertTrue(response.online)
        XCTAssertEqual(response.models, ["qwen3-8b", "qwen2.5"])
        XCTAssertEqual(response.resolvedModel, "qwen3-8b")
        XCTAssertEqual(response.sampleReply, "你好呀，我在。")
        XCTAssertEqual(response.latencyMs, 412)
        XCTAssertNil(response.error)
    }

    func testTestLLMResponseDecodesFailureAndDefaultsOnlineFalse() throws {
        let json = #"""
        {"online": false, "models": [], "latency_ms": 15, "error": "无法连接 http://127.0.0.1:1234/v1"}
        """#
        let response = try decode(TestLLMResponse.self, json)
        XCTAssertFalse(response.online)
        XCTAssertEqual(response.models, [])
        XCTAssertEqual(response.latencyMs, 15)
        XCTAssertEqual(response.error, "无法连接 http://127.0.0.1:1234/v1")

        let empty = try decode(TestLLMResponse.self, "{}")
        XCTAssertFalse(empty.online)
        XCTAssertNil(empty.sampleReply)
        XCTAssertNil(empty.error)
    }

    // MARK: - TestTTSResponse

    func testTestTTSResponseDecodesSuccessAndFailure() throws {
        let success = try decode(TestTTSResponse.self, #"""
        {
          "ok": true,
          "engine": "qwen3_api",
          "detail": "Qwen3-TTS API (RTX 4080 Super)",
          "actual_detail": "Qwen3-TTS API (RTX 4080 Super)",
          "duration_sec": 1.82,
          "elapsed_ms": 910
        }
        """#)
        XCTAssertEqual(success.ok, true)
        XCTAssertEqual(success.engine, "qwen3_api")
        XCTAssertEqual(success.detail, "Qwen3-TTS API (RTX 4080 Super)")
        XCTAssertEqual(success.actualDetail, "Qwen3-TTS API (RTX 4080 Super)")
        XCTAssertEqual(try XCTUnwrap(success.durationSec), 1.82, accuracy: 0.0001)
        XCTAssertEqual(success.elapsedMs, 910)

        let failure = try decode(TestTTSResponse.self, #"{"ok": false, "engine": "system", "elapsed_ms": 0}"#)
        XCTAssertEqual(failure.ok, false)
        XCTAssertEqual(failure.engine, "system")
        XCTAssertNil(failure.actualDetail)
        XCTAssertEqual(failure.elapsedMs, 0)
    }

    // MARK: - SettingsPatch

    func testSettingsPatchBuildsTypedDictionaryAndMerges() throws {
        let patch = SettingsPatch.bool("continuous_conversation_enabled", false)
            .setting("role_name", .string("小白"))
            .merging(
                SettingsPatch.int("child_age_months", 36)
                    .setting("max_volume_cap", .number(0.8))
            )
        XCTAssertEqual(patch["continuous_conversation_enabled"], .bool(false))
        XCTAssertEqual(patch["role_name"], .string("小白"))
        XCTAssertEqual(patch["child_age_months"], .number(36))
        XCTAssertEqual(patch.values["max_volume_cap"], .number(0.8))
        XCTAssertEqual(patch.dictionary.keys.sorted(), [
            "child_age_months", "continuous_conversation_enabled", "max_volume_cap", "role_name"
        ])

        let encoded = try JSONEncoder().encode(patch.jsonValue)
        let parsed = try XCTUnwrap(JSONValue.parse(encoded))
        XCTAssertEqual(parsed["child_age_months"]?.intValue, 36)
        XCTAssertEqual(parsed["max_volume_cap"]?.doubleValue, 0.8)
        XCTAssertEqual(parsed["continuous_conversation_enabled"]?.boolValue, false)

        XCTAssertEqual(SettingsPatch.string("wake_word", "小白小白")["wake_word"], .string("小白小白"))
        XCTAssertEqual(SettingsPatch.double("poem_target_chars_per_sec", 1.9)["poem_target_chars_per_sec"], .number(1.9))
        XCTAssertNil(SettingsPatch()["missing"])
    }

    func testServerConfigCurrentDisplayStringMatchesStoredValue() {
        let config = ServerConfig(baseURLString: "http://win-desk.local:8686")
        XCTAssertEqual(config.currentDisplayString, "http://win-desk.local:8686")
        XCTAssertEqual(config.currentDisplayString, config.baseURLString)
    }
}
