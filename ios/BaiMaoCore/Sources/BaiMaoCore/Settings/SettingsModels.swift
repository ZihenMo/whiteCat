import Foundation

// MARK: - Audio devices

/// 音频设备条目，字段对齐 `app/audio/player.py` 的 `list_audio_devices()`（sounddevice 枚举结果）。
public struct AudioDeviceDTO: Codable, Equatable, Sendable {
    public var index: Int?
    public var name: String
    public var hostapi: String?
    public var sampleRate: Double?
    public var isHfpWarning: Bool?
    public var channels: Int?
    public var isDefault: Bool?

    private enum CodingKeys: String, CodingKey {
        case index, name, hostapi, channels
        case sampleRate = "sample_rate"
        case isHfpWarning = "is_hfp_warning"
        case isDefault = "is_default"
    }

    public init(
        index: Int? = nil,
        name: String = "",
        hostapi: String? = nil,
        sampleRate: Double? = nil,
        isHfpWarning: Bool? = nil,
        channels: Int? = nil,
        isDefault: Bool? = nil
    ) {
        self.index = index
        self.name = name
        self.hostapi = hostapi
        self.sampleRate = sampleRate
        self.isHfpWarning = isHfpWarning
        self.channels = channels
        self.isDefault = isDefault
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        index = try container.decodeIfPresent(Int.self, forKey: .index)
        name = try container.decodeIfPresent(String.self, forKey: .name) ?? ""
        hostapi = try container.decodeIfPresent(String.self, forKey: .hostapi)
        sampleRate = try container.decodeIfPresent(Double.self, forKey: .sampleRate)
        isHfpWarning = try container.decodeIfPresent(Bool.self, forKey: .isHfpWarning)
        channels = try container.decodeIfPresent(Int.self, forKey: .channels)
        isDefault = try container.decodeIfPresent(Bool.self, forKey: .isDefault)
    }
}

/// `GET /api/audio/devices` 响应：当前输出/本地无线麦与可用输入输出设备列表。
public struct AudioDevicesResponse: Codable, Equatable, Sendable {
    public var currentOutput: String?
    public var currentLocalMic: String?
    public var outputs: [AudioDeviceDTO]
    public var inputs: [AudioDeviceDTO]

    private enum CodingKeys: String, CodingKey {
        case outputs, inputs
        case currentOutput = "current_output"
        case currentLocalMic = "current_local_mic"
    }

    public init(
        currentOutput: String? = nil,
        currentLocalMic: String? = nil,
        outputs: [AudioDeviceDTO] = [],
        inputs: [AudioDeviceDTO] = []
    ) {
        self.currentOutput = currentOutput
        self.currentLocalMic = currentLocalMic
        self.outputs = outputs
        self.inputs = inputs
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        currentOutput = try container.decodeIfPresent(String.self, forKey: .currentOutput)
        currentLocalMic = try container.decodeIfPresent(String.self, forKey: .currentLocalMic)
        outputs = try container.decodeIfPresent([AudioDeviceDTO].self, forKey: .outputs) ?? []
        inputs = try container.decodeIfPresent([AudioDeviceDTO].self, forKey: .inputs) ?? []
    }
}

// MARK: - Connection tests

/// `POST /api/settings/test-llm` 响应，字段对齐 `app/api/routes_settings.py::test_llm_connection`。
public struct TestLLMResponse: Codable, Equatable, Sendable {
    public var online: Bool
    public var models: [String]?
    public var resolvedModel: String?
    public var sampleReply: String?
    public var latencyMs: Int?
    public var error: String?

    private enum CodingKeys: String, CodingKey {
        case online, models, error
        case resolvedModel = "resolved_model"
        case sampleReply = "sample_reply"
        case latencyMs = "latency_ms"
    }

    public init(
        online: Bool = false,
        models: [String]? = nil,
        resolvedModel: String? = nil,
        sampleReply: String? = nil,
        latencyMs: Int? = nil,
        error: String? = nil
    ) {
        self.online = online
        self.models = models
        self.resolvedModel = resolvedModel
        self.sampleReply = sampleReply
        self.latencyMs = latencyMs
        self.error = error
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        online = try container.decodeIfPresent(Bool.self, forKey: .online) ?? false
        models = try container.decodeIfPresent([String].self, forKey: .models)
        resolvedModel = try container.decodeIfPresent(String.self, forKey: .resolvedModel)
        sampleReply = try container.decodeIfPresent(String.self, forKey: .sampleReply)
        latencyMs = try container.decodeIfPresent(Int.self, forKey: .latencyMs)
        error = try container.decodeIfPresent(String.self, forKey: .error)
    }
}

/// `POST /api/settings/test-tts` 响应，字段对齐 `app/api/routes_settings.py::test_tts_voice`。
public struct TestTTSResponse: Codable, Equatable, Sendable {
    public var ok: Bool?
    public var engine: String?
    public var detail: String?
    public var actualDetail: String?
    public var durationSec: Double?
    public var elapsedMs: Int?

    private enum CodingKeys: String, CodingKey {
        case ok, engine, detail
        case actualDetail = "actual_detail"
        case durationSec = "duration_sec"
        case elapsedMs = "elapsed_ms"
    }

    public init(
        ok: Bool? = nil,
        engine: String? = nil,
        detail: String? = nil,
        actualDetail: String? = nil,
        durationSec: Double? = nil,
        elapsedMs: Int? = nil
    ) {
        self.ok = ok
        self.engine = engine
        self.detail = detail
        self.actualDetail = actualDetail
        self.durationSec = durationSec
        self.elapsedMs = elapsedMs
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        ok = try container.decodeIfPresent(Bool.self, forKey: .ok)
        engine = try container.decodeIfPresent(String.self, forKey: .engine)
        detail = try container.decodeIfPresent(String.self, forKey: .detail)
        actualDetail = try container.decodeIfPresent(String.self, forKey: .actualDetail)
        durationSec = try container.decodeIfPresent(Double.self, forKey: .durationSec)
        elapsedMs = try container.decodeIfPresent(Int.self, forKey: .elapsedMs)
    }
}

// MARK: - SettingsPatch

/// PATCH `/api/settings` 请求体构造工具：把强类型字段编码为 `[String: JSONValue]`。
public struct SettingsPatch: Equatable, Sendable {
    public private(set) var values: [String: JSONValue]

    public init(_ values: [String: JSONValue] = [:]) {
        self.values = values
    }

    public static func bool(_ key: String, _ value: Bool) -> SettingsPatch {
        SettingsPatch([key: .bool(value)])
    }

    public static func int(_ key: String, _ value: Int) -> SettingsPatch {
        SettingsPatch([key: .number(Double(value))])
    }

    public static func double(_ key: String, _ value: Double) -> SettingsPatch {
        SettingsPatch([key: .number(value)])
    }

    public static func string(_ key: String, _ value: String) -> SettingsPatch {
        SettingsPatch([key: .string(value)])
    }

    public func setting(_ key: String, _ value: JSONValue) -> SettingsPatch {
        var merged = values
        merged[key] = value
        return SettingsPatch(merged)
    }

    public func merging(_ other: SettingsPatch) -> SettingsPatch {
        var merged = values
        for (key, value) in other.values {
            merged[key] = value
        }
        return SettingsPatch(merged)
    }

    public var jsonValue: JSONValue { .object(values) }
    public var dictionary: [String: JSONValue] { values }

    public subscript(key: String) -> JSONValue? { values[key] }
}

// MARK: - ServerConfig display helper

public extension ServerConfig {
    /// 设置页输入框展示的当前服务器地址（已归一化并持久化的值）。
    var currentDisplayString: String { baseURLString }
}
