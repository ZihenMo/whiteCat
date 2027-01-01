import Foundation

// MARK: - TrackDTO

/// 曲目 DTO，字段对齐 Repository.list_tracks 返回的 SQLite 行（snake_case）。
public struct TrackDTO: Codable, Equatable, Sendable {
    public var id: Int
    public var title: String
    public var category: String
    public var author: String
    public var lyricsText: String
    public var imageryNote: String
    public var audioPath: String?
    public var durationSec: Double
    public var sourceType: String
    public var sourceUrl: String
    public var isBlacklisted: Bool
    public var playCount: Int
    public var utteranceCount: Int
    public var lastPlayedAt: String?
    public var createdAt: String?
    public var inWeekly: Bool?
    public var position: Int?
    public var pinyin: String?

    private enum CodingKeys: String, CodingKey {
        case id, title, category, author, position, pinyin
        case lyricsText = "lyrics_text"
        case imageryNote = "imagery_note"
        case audioPath = "audio_path"
        case durationSec = "duration_sec"
        case sourceType = "source_type"
        case sourceUrl = "source_url"
        case isBlacklisted = "is_blacklisted"
        case playCount = "play_count"
        case utteranceCount = "utterance_count"
        case lastPlayedAt = "last_played_at"
        case createdAt = "created_at"
        case inWeekly = "in_weekly"
    }

    public init(
        id: Int = 0,
        title: String = "",
        category: String = "song",
        author: String = "",
        lyricsText: String = "",
        imageryNote: String = "",
        audioPath: String? = nil,
        durationSec: Double = 0,
        sourceType: String = "local",
        sourceUrl: String = "",
        isBlacklisted: Bool = false,
        playCount: Int = 0,
        utteranceCount: Int = 0,
        lastPlayedAt: String? = nil,
        createdAt: String? = nil,
        inWeekly: Bool? = nil,
        position: Int? = nil,
        pinyin: String? = nil
    ) {
        self.id = id
        self.title = title
        self.category = category
        self.author = author
        self.lyricsText = lyricsText
        self.imageryNote = imageryNote
        self.audioPath = audioPath
        self.durationSec = durationSec
        self.sourceType = sourceType
        self.sourceUrl = sourceUrl
        self.isBlacklisted = isBlacklisted
        self.playCount = playCount
        self.utteranceCount = utteranceCount
        self.lastPlayedAt = lastPlayedAt
        self.createdAt = createdAt
        self.inWeekly = inWeekly
        self.position = position
        self.pinyin = pinyin
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decodeIfPresent(Int.self, forKey: .id) ?? 0
        title = try container.decodeIfPresent(String.self, forKey: .title) ?? ""
        category = try container.decodeIfPresent(String.self, forKey: .category) ?? "song"
        author = try container.decodeIfPresent(String.self, forKey: .author) ?? ""
        lyricsText = try container.decodeIfPresent(String.self, forKey: .lyricsText) ?? ""
        imageryNote = try container.decodeIfPresent(String.self, forKey: .imageryNote) ?? ""
        audioPath = try container.decodeIfPresent(String.self, forKey: .audioPath)
        durationSec = try container.decodeIfPresent(Double.self, forKey: .durationSec) ?? 0
        sourceType = try container.decodeIfPresent(String.self, forKey: .sourceType) ?? "local"
        sourceUrl = try container.decodeIfPresent(String.self, forKey: .sourceUrl) ?? ""
        isBlacklisted = try container.decodeIfPresent(Bool.self, forKey: .isBlacklisted) ?? false
        playCount = try container.decodeIfPresent(Int.self, forKey: .playCount) ?? 0
        utteranceCount = try container.decodeIfPresent(Int.self, forKey: .utteranceCount) ?? 0
        lastPlayedAt = try container.decodeIfPresent(String.self, forKey: .lastPlayedAt)
        createdAt = try container.decodeIfPresent(String.self, forKey: .createdAt)
        inWeekly = try container.decodeIfPresent(Bool.self, forKey: .inWeekly)
        position = try container.decodeIfPresent(Int.self, forKey: .position)
        pinyin = try container.decodeIfPresent(String.self, forKey: .pinyin)
    }

    /// 与 app/web/js/api.js 的 categoryLabel 一致：默认儿歌。
    public var categoryLabel: String {
        switch category {
        case "poem": return "诗词"
        case "story": return "故事"
        case "music": return "歌曲"
        default: return "儿歌"
        }
    }
}

// MARK: - PlaybackSnapshot

/// 播放快照，字段对齐 AudioPlayer 的 PlaybackSnapshot.to_dict()；默认值对齐 app.js store.playback。
public struct PlaybackSnapshot: Codable, Equatable, Sendable {
    public var status: String
    public var mode: String
    public var currentTrack: TrackDTO?
    public var queueLength: Int
    public var queueIndex: Int
    public var repeatMode: String
    public var positionSec: Double
    public var durationSec: Double
    public var volume: Double
    public var maxVolumeCap: Double
    public var outputDevice: String
    public var duck: Double?

    private enum CodingKeys: String, CodingKey {
        case status, mode, volume, duck
        case currentTrack = "current_track"
        case queueLength = "queue_length"
        case queueIndex = "queue_index"
        case repeatMode = "repeat_mode"
        case positionSec = "position_sec"
        case durationSec = "duration_sec"
        case maxVolumeCap = "max_volume_cap"
        case outputDevice = "output_device"
    }

    public init(
        status: String = "idle",
        mode: String = "audio",
        currentTrack: TrackDTO? = nil,
        queueLength: Int = 0,
        queueIndex: Int = -1,
        repeatMode: String = "off",
        positionSec: Double = 0,
        durationSec: Double = 0,
        volume: Double = 0.5,
        maxVolumeCap: Double = 0.7,
        outputDevice: String = "连接中...",
        duck: Double? = nil
    ) {
        self.status = status
        self.mode = mode
        self.currentTrack = currentTrack
        self.queueLength = queueLength
        self.queueIndex = queueIndex
        self.repeatMode = repeatMode
        self.positionSec = positionSec
        self.durationSec = durationSec
        self.volume = volume
        self.maxVolumeCap = maxVolumeCap
        self.outputDevice = outputDevice
        self.duck = duck
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        status = try container.decodeIfPresent(String.self, forKey: .status) ?? "idle"
        mode = try container.decodeIfPresent(String.self, forKey: .mode) ?? "audio"
        currentTrack = try container.decodeIfPresent(TrackDTO.self, forKey: .currentTrack)
        queueLength = try container.decodeIfPresent(Int.self, forKey: .queueLength) ?? 0
        queueIndex = try container.decodeIfPresent(Int.self, forKey: .queueIndex) ?? -1
        repeatMode = try container.decodeIfPresent(String.self, forKey: .repeatMode) ?? "off"
        positionSec = try container.decodeIfPresent(Double.self, forKey: .positionSec) ?? 0
        durationSec = try container.decodeIfPresent(Double.self, forKey: .durationSec) ?? 0
        volume = try container.decodeIfPresent(Double.self, forKey: .volume) ?? 0.5
        maxVolumeCap = try container.decodeIfPresent(Double.self, forKey: .maxVolumeCap) ?? 0.7
        outputDevice = try container.decodeIfPresent(String.self, forKey: .outputDevice) ?? "连接中..."
        duck = try container.decodeIfPresent(Double.self, forKey: .duck)
    }
}

// MARK: - SettingsDTO

/// 设置 DTO，覆盖 AppRuntime.get_settings_dict() 全部键，并保留 raw 兼容后续新增键。
public struct SettingsDTO: Codable, Equatable, Sendable {
    public var roleName: String
    public var wakeWord: String
    public var childName: String
    public var childAgeMonths: Int
    public var autoSaveUtteranceClips: Bool
    public var continuousConversationEnabled: Bool
    public var continuousConversationTimeoutSec: Int
    public var outputDeviceName: String
    public var resolvedOutputDevice: String
    public var inputDeviceName: String
    public var enableLocalMic: Bool
    public var localMicActive: Bool
    public var localMicName: String
    public var maxVolumeCap: Double
    public var llmBaseUrl: String
    public var llmModel: String
    public var llmDisableThinking: Bool
    public var llmThinkingBudgetTokens: Int
    public var llmTimeoutSec: Double
    public var ttsEngine: String
    public var qwen3TtsVoice: String
    public var qwen3TtsApiUrl: String
    public var poemTargetCharsPerSec: Double
    public var activeTtsEngine: String
    public var activeTtsDetail: String
    public var enableBilibiliSearch: Bool
    public var raw: JSONValue

    private enum CodingKeys: String, CodingKey {
        case roleName = "role_name"
        case wakeWord = "wake_word"
        case childName = "child_name"
        case childAgeMonths = "child_age_months"
        case autoSaveUtteranceClips = "auto_save_utterance_clips"
        case continuousConversationEnabled = "continuous_conversation_enabled"
        case continuousConversationTimeoutSec = "continuous_conversation_timeout_sec"
        case outputDeviceName = "output_device_name"
        case resolvedOutputDevice = "resolved_output_device"
        case inputDeviceName = "input_device_name"
        case enableLocalMic = "enable_local_mic"
        case localMicActive = "local_mic_active"
        case localMicName = "local_mic_name"
        case maxVolumeCap = "max_volume_cap"
        case llmBaseUrl = "llm_base_url"
        case llmModel = "llm_model"
        case llmDisableThinking = "llm_disable_thinking"
        case llmThinkingBudgetTokens = "llm_thinking_budget_tokens"
        case llmTimeoutSec = "llm_timeout_sec"
        case ttsEngine = "tts_engine"
        case qwen3TtsVoice = "qwen3_tts_voice"
        case qwen3TtsApiUrl = "qwen3_tts_api_url"
        case poemTargetCharsPerSec = "poem_target_chars_per_sec"
        case activeTtsEngine = "active_tts_engine"
        case activeTtsDetail = "active_tts_detail"
        case enableBilibiliSearch = "enable_bilibili_search"
    }

    public init(
        roleName: String = "白猫",
        wakeWord: String = "白猫白猫",
        childName: String = "宝宝",
        childAgeMonths: Int = 24,
        autoSaveUtteranceClips: Bool = true,
        continuousConversationEnabled: Bool = true,
        continuousConversationTimeoutSec: Int = 60,
        outputDeviceName: String = "JBL Pulse 3",
        resolvedOutputDevice: String = "System Default",
        inputDeviceName: String = "",
        enableLocalMic: Bool = false,
        localMicActive: Bool = false,
        localMicName: String = "",
        maxVolumeCap: Double = 0.7,
        llmBaseUrl: String = "http://127.0.0.1:47832/v1",
        llmModel: String = "auto",
        llmDisableThinking: Bool = true,
        llmThinkingBudgetTokens: Int = 128,
        llmTimeoutSec: Double = 28,
        ttsEngine: String = "qwen3",
        qwen3TtsVoice: String = "serena",
        qwen3TtsApiUrl: String = "http://127.0.0.1:50080",
        poemTargetCharsPerSec: Double = 1.85,
        activeTtsEngine: String = "qwen3",
        activeTtsDetail: String = "",
        enableBilibiliSearch: Bool = true,
        raw: JSONValue = .object([:])
    ) {
        self.roleName = roleName
        self.wakeWord = wakeWord
        self.childName = childName
        self.childAgeMonths = childAgeMonths
        self.autoSaveUtteranceClips = autoSaveUtteranceClips
        self.continuousConversationEnabled = continuousConversationEnabled
        self.continuousConversationTimeoutSec = continuousConversationTimeoutSec
        self.outputDeviceName = outputDeviceName
        self.resolvedOutputDevice = resolvedOutputDevice
        self.inputDeviceName = inputDeviceName
        self.enableLocalMic = enableLocalMic
        self.localMicActive = localMicActive
        self.localMicName = localMicName
        self.maxVolumeCap = maxVolumeCap
        self.llmBaseUrl = llmBaseUrl
        self.llmModel = llmModel
        self.llmDisableThinking = llmDisableThinking
        self.llmThinkingBudgetTokens = llmThinkingBudgetTokens
        self.llmTimeoutSec = llmTimeoutSec
        self.ttsEngine = ttsEngine
        self.qwen3TtsVoice = qwen3TtsVoice
        self.qwen3TtsApiUrl = qwen3TtsApiUrl
        self.poemTargetCharsPerSec = poemTargetCharsPerSec
        self.activeTtsEngine = activeTtsEngine
        self.activeTtsDetail = activeTtsDetail
        self.enableBilibiliSearch = enableBilibiliSearch
        self.raw = raw
    }

    public init(from decoder: Decoder) throws {
        let rawValue = (try? JSONValue(from: decoder)) ?? .object([:])
        let container = try decoder.container(keyedBy: CodingKeys.self)
        roleName = try container.decodeIfPresent(String.self, forKey: .roleName) ?? "白猫"
        wakeWord = try container.decodeIfPresent(String.self, forKey: .wakeWord) ?? "白猫白猫"
        childName = try container.decodeIfPresent(String.self, forKey: .childName) ?? "宝宝"
        childAgeMonths = try container.decodeIfPresent(Int.self, forKey: .childAgeMonths) ?? 24
        autoSaveUtteranceClips = try container.decodeIfPresent(Bool.self, forKey: .autoSaveUtteranceClips) ?? true
        continuousConversationEnabled = try container.decodeIfPresent(Bool.self, forKey: .continuousConversationEnabled) ?? true
        continuousConversationTimeoutSec = try container.decodeIfPresent(Int.self, forKey: .continuousConversationTimeoutSec) ?? 60
        outputDeviceName = try container.decodeIfPresent(String.self, forKey: .outputDeviceName) ?? "JBL Pulse 3"
        resolvedOutputDevice = try container.decodeIfPresent(String.self, forKey: .resolvedOutputDevice) ?? "System Default"
        inputDeviceName = try container.decodeIfPresent(String.self, forKey: .inputDeviceName) ?? ""
        enableLocalMic = try container.decodeIfPresent(Bool.self, forKey: .enableLocalMic) ?? false
        localMicActive = try container.decodeIfPresent(Bool.self, forKey: .localMicActive) ?? false
        localMicName = try container.decodeIfPresent(String.self, forKey: .localMicName) ?? ""
        maxVolumeCap = try container.decodeIfPresent(Double.self, forKey: .maxVolumeCap) ?? 0.7
        llmBaseUrl = try container.decodeIfPresent(String.self, forKey: .llmBaseUrl) ?? "http://127.0.0.1:47832/v1"
        llmModel = try container.decodeIfPresent(String.self, forKey: .llmModel) ?? "auto"
        llmDisableThinking = try container.decodeIfPresent(Bool.self, forKey: .llmDisableThinking) ?? true
        llmThinkingBudgetTokens = try container.decodeIfPresent(Int.self, forKey: .llmThinkingBudgetTokens) ?? 128
        llmTimeoutSec = try container.decodeIfPresent(Double.self, forKey: .llmTimeoutSec) ?? 28
        ttsEngine = try container.decodeIfPresent(String.self, forKey: .ttsEngine) ?? "qwen3"
        qwen3TtsVoice = try container.decodeIfPresent(String.self, forKey: .qwen3TtsVoice) ?? "serena"
        qwen3TtsApiUrl = try container.decodeIfPresent(String.self, forKey: .qwen3TtsApiUrl) ?? "http://127.0.0.1:50080"
        poemTargetCharsPerSec = try container.decodeIfPresent(Double.self, forKey: .poemTargetCharsPerSec) ?? 1.85
        activeTtsEngine = try container.decodeIfPresent(String.self, forKey: .activeTtsEngine) ?? "qwen3"
        activeTtsDetail = try container.decodeIfPresent(String.self, forKey: .activeTtsDetail) ?? ""
        enableBilibiliSearch = try container.decodeIfPresent(Bool.self, forKey: .enableBilibiliSearch) ?? true
        raw = rawValue
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(roleName, forKey: .roleName)
        try container.encode(wakeWord, forKey: .wakeWord)
        try container.encode(childName, forKey: .childName)
        try container.encode(childAgeMonths, forKey: .childAgeMonths)
        try container.encode(autoSaveUtteranceClips, forKey: .autoSaveUtteranceClips)
        try container.encode(continuousConversationEnabled, forKey: .continuousConversationEnabled)
        try container.encode(continuousConversationTimeoutSec, forKey: .continuousConversationTimeoutSec)
        try container.encode(outputDeviceName, forKey: .outputDeviceName)
        try container.encode(resolvedOutputDevice, forKey: .resolvedOutputDevice)
        try container.encode(inputDeviceName, forKey: .inputDeviceName)
        try container.encode(enableLocalMic, forKey: .enableLocalMic)
        try container.encode(localMicActive, forKey: .localMicActive)
        try container.encode(localMicName, forKey: .localMicName)
        try container.encode(maxVolumeCap, forKey: .maxVolumeCap)
        try container.encode(llmBaseUrl, forKey: .llmBaseUrl)
        try container.encode(llmModel, forKey: .llmModel)
        try container.encode(llmDisableThinking, forKey: .llmDisableThinking)
        try container.encode(llmThinkingBudgetTokens, forKey: .llmThinkingBudgetTokens)
        try container.encode(llmTimeoutSec, forKey: .llmTimeoutSec)
        try container.encode(ttsEngine, forKey: .ttsEngine)
        try container.encode(qwen3TtsVoice, forKey: .qwen3TtsVoice)
        try container.encode(qwen3TtsApiUrl, forKey: .qwen3TtsApiUrl)
        try container.encode(poemTargetCharsPerSec, forKey: .poemTargetCharsPerSec)
        try container.encode(activeTtsEngine, forKey: .activeTtsEngine)
        try container.encode(activeTtsDetail, forKey: .activeTtsDetail)
        try container.encode(enableBilibiliSearch, forKey: .enableBilibiliSearch)
    }
}

// MARK: - WorkingMemoryDTO

public struct WorkingMemoryDTO: Codable, Equatable, Sendable {
    public var suspendedMedia: JSONValue?
    public var pendingAction: JSONValue?
    public var recentTurns: [JSONValue]
    public var queuedTurns: [JSONValue]
    public var backgroundTasks: [String: JSONValue]
    public var notifications: [JSONValue]

    private enum CodingKeys: String, CodingKey {
        case suspendedMedia = "suspended_media"
        case pendingAction = "pending_action"
        case recentTurns = "recent_turns"
        case queuedTurns = "queued_turns"
        case backgroundTasks = "background_tasks"
        case notifications
    }

    public init(
        suspendedMedia: JSONValue? = nil,
        pendingAction: JSONValue? = nil,
        recentTurns: [JSONValue] = [],
        queuedTurns: [JSONValue] = [],
        backgroundTasks: [String: JSONValue] = [:],
        notifications: [JSONValue] = []
    ) {
        self.suspendedMedia = suspendedMedia
        self.pendingAction = pendingAction
        self.recentTurns = recentTurns
        self.queuedTurns = queuedTurns
        self.backgroundTasks = backgroundTasks
        self.notifications = notifications
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        suspendedMedia = try container.decodeIfPresent(JSONValue.self, forKey: .suspendedMedia)
        pendingAction = try container.decodeIfPresent(JSONValue.self, forKey: .pendingAction)
        recentTurns = try container.decodeIfPresent([JSONValue].self, forKey: .recentTurns) ?? []
        queuedTurns = try container.decodeIfPresent([JSONValue].self, forKey: .queuedTurns) ?? []
        backgroundTasks = try container.decodeIfPresent([String: JSONValue].self, forKey: .backgroundTasks) ?? [:]
        notifications = try container.decodeIfPresent([JSONValue].self, forKey: .notifications) ?? []
    }
}

// MARK: - Animals

public struct AnimalDTO: Codable, Equatable, Sendable {
    public var id: String
    public var name: String
    public var emoji: String
    public var soundWord: String
    public var aliases: [String]
    public var filename: String
    public var audioPath: String?
    public var available: Bool
    public var durationSec: Double

    private enum CodingKeys: String, CodingKey {
        case id, name, emoji, aliases, filename, available
        case soundWord = "sound_word"
        case audioPath = "audio_path"
        case durationSec = "duration_sec"
    }

    public init(
        id: String = "",
        name: String = "",
        emoji: String = "",
        soundWord: String = "",
        aliases: [String] = [],
        filename: String = "",
        audioPath: String? = nil,
        available: Bool = false,
        durationSec: Double = 0
    ) {
        self.id = id
        self.name = name
        self.emoji = emoji
        self.soundWord = soundWord
        self.aliases = aliases
        self.filename = filename
        self.audioPath = audioPath
        self.available = available
        self.durationSec = durationSec
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decodeIfPresent(String.self, forKey: .id) ?? ""
        name = try container.decodeIfPresent(String.self, forKey: .name) ?? ""
        emoji = try container.decodeIfPresent(String.self, forKey: .emoji) ?? ""
        soundWord = try container.decodeIfPresent(String.self, forKey: .soundWord) ?? ""
        aliases = try container.decodeIfPresent([String].self, forKey: .aliases) ?? []
        filename = try container.decodeIfPresent(String.self, forKey: .filename) ?? ""
        audioPath = try container.decodeIfPresent(String.self, forKey: .audioPath)
        available = try container.decodeIfPresent(Bool.self, forKey: .available) ?? false
        durationSec = try container.decodeIfPresent(Double.self, forKey: .durationSec) ?? 0
    }
}

public struct AnimalGameAnimal: Codable, Equatable, Sendable {
    public var id: String
    public var name: String
    public var emoji: String
    public var soundWord: String

    private enum CodingKeys: String, CodingKey {
        case id, name, emoji
        case soundWord = "sound_word"
    }

    public init(id: String = "", name: String = "", emoji: String = "", soundWord: String = "") {
        self.id = id
        self.name = name
        self.emoji = emoji
        self.soundWord = soundWord
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decodeIfPresent(String.self, forKey: .id) ?? ""
        name = try container.decodeIfPresent(String.self, forKey: .name) ?? ""
        emoji = try container.decodeIfPresent(String.self, forKey: .emoji) ?? ""
        soundWord = try container.decodeIfPresent(String.self, forKey: .soundWord) ?? ""
    }
}

public struct AnimalGameState: Codable, Equatable, Sendable {
    public var active: Bool
    public var phase: String
    public var total: Int
    public var currentIndex: Int
    public var statusText: String
    public var animals: [AnimalGameAnimal]

    private enum CodingKeys: String, CodingKey {
        case active, phase, total, animals
        case currentIndex = "current_index"
        case statusText = "status_text"
    }

    public init(
        active: Bool = false,
        phase: String = "idle",
        total: Int = 0,
        currentIndex: Int = -1,
        statusText: String = "",
        animals: [AnimalGameAnimal] = []
    ) {
        self.active = active
        self.phase = phase
        self.total = total
        self.currentIndex = currentIndex
        self.statusText = statusText
        self.animals = animals
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        active = try container.decodeIfPresent(Bool.self, forKey: .active) ?? false
        phase = try container.decodeIfPresent(String.self, forKey: .phase) ?? "idle"
        total = try container.decodeIfPresent(Int.self, forKey: .total) ?? 0
        currentIndex = try container.decodeIfPresent(Int.self, forKey: .currentIndex) ?? -1
        statusText = try container.decodeIfPresent(String.self, forKey: .statusText) ?? ""
        animals = try container.decodeIfPresent([AnimalGameAnimal].self, forKey: .animals) ?? []
    }
}

// MARK: - HealthResponse

public struct EngineInfo: Codable, Equatable, Sendable {
    public var ready: Bool?
    public var detail: String?
    public var name: String?
    public var online: Bool?
    public var serverReachable: Bool?
    public var availableModels: [String]?
    public var configuredModel: String?
    public var baseUrl: String?
    public var disableThinking: Bool?
    public var thinkingBudgetTokens: Int?

    private enum CodingKeys: String, CodingKey {
        case ready, detail, name, online
        case serverReachable = "server_reachable"
        case availableModels = "available_models"
        case configuredModel = "configured_model"
        case baseUrl = "base_url"
        case disableThinking = "disable_thinking"
        case thinkingBudgetTokens = "thinking_budget_tokens"
    }

    public init(
        ready: Bool? = nil,
        detail: String? = nil,
        name: String? = nil,
        online: Bool? = nil,
        serverReachable: Bool? = nil,
        availableModels: [String]? = nil,
        configuredModel: String? = nil,
        baseUrl: String? = nil,
        disableThinking: Bool? = nil,
        thinkingBudgetTokens: Int? = nil
    ) {
        self.ready = ready
        self.detail = detail
        self.name = name
        self.online = online
        self.serverReachable = serverReachable
        self.availableModels = availableModels
        self.configuredModel = configuredModel
        self.baseUrl = baseUrl
        self.disableThinking = disableThinking
        self.thinkingBudgetTokens = thinkingBudgetTokens
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        ready = try container.decodeIfPresent(Bool.self, forKey: .ready)
        detail = try container.decodeIfPresent(String.self, forKey: .detail)
        name = try container.decodeIfPresent(String.self, forKey: .name)
        online = try container.decodeIfPresent(Bool.self, forKey: .online)
        serverReachable = try container.decodeIfPresent(Bool.self, forKey: .serverReachable)
        availableModels = try container.decodeIfPresent([String].self, forKey: .availableModels)
        configuredModel = try container.decodeIfPresent(String.self, forKey: .configuredModel)
        baseUrl = try container.decodeIfPresent(String.self, forKey: .baseUrl)
        disableThinking = try container.decodeIfPresent(Bool.self, forKey: .disableThinking)
        thinkingBudgetTokens = try container.decodeIfPresent(Int.self, forKey: .thinkingBudgetTokens)
    }
}

public struct HealthEngines: Codable, Equatable, Sendable {
    public var kws: EngineInfo
    public var vad: EngineInfo
    public var turn: EngineInfo
    public var asr: EngineInfo
    public var tts: EngineInfo
    public var llm: EngineInfo

    private enum CodingKeys: String, CodingKey {
        case kws, vad, turn, asr, tts, llm
    }

    public init(
        kws: EngineInfo = EngineInfo(),
        vad: EngineInfo = EngineInfo(),
        turn: EngineInfo = EngineInfo(),
        asr: EngineInfo = EngineInfo(),
        tts: EngineInfo = EngineInfo(),
        llm: EngineInfo = EngineInfo()
    ) {
        self.kws = kws
        self.vad = vad
        self.turn = turn
        self.asr = asr
        self.tts = tts
        self.llm = llm
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        kws = try container.decodeIfPresent(EngineInfo.self, forKey: .kws) ?? EngineInfo()
        vad = try container.decodeIfPresent(EngineInfo.self, forKey: .vad) ?? EngineInfo()
        turn = try container.decodeIfPresent(EngineInfo.self, forKey: .turn) ?? EngineInfo()
        asr = try container.decodeIfPresent(EngineInfo.self, forKey: .asr) ?? EngineInfo()
        tts = try container.decodeIfPresent(EngineInfo.self, forKey: .tts) ?? EngineInfo()
        llm = try container.decodeIfPresent(EngineInfo.self, forKey: .llm) ?? EngineInfo()
    }
}

public struct LocalMicInfo: Codable, Equatable, Sendable {
    public var enabled: Bool
    public var active: Bool
    public var name: String

    private enum CodingKeys: String, CodingKey {
        case enabled, active, name
    }

    public init(enabled: Bool = false, active: Bool = false, name: String = "") {
        self.enabled = enabled
        self.active = active
        self.name = name
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        enabled = try container.decodeIfPresent(Bool.self, forKey: .enabled) ?? false
        active = try container.decodeIfPresent(Bool.self, forKey: .active) ?? false
        name = try container.decodeIfPresent(String.self, forKey: .name) ?? ""
    }
}

public struct HealthResponse: Codable, Equatable, Sendable {
    public var status: String
    public var version: String
    public var lanIp: String
    public var interactionState: String
    public var outputDevice: String
    public var volume: Double
    public var maxVolumeCap: Double
    public var engines: HealthEngines
    public var localMic: LocalMicInfo
    public var workingMemory: WorkingMemoryDTO

    private enum CodingKeys: String, CodingKey {
        case status, version, volume, engines
        case lanIp = "lan_ip"
        case interactionState = "interaction_state"
        case outputDevice = "output_device"
        case maxVolumeCap = "max_volume_cap"
        case localMic = "local_mic"
        case workingMemory = "working_memory"
    }

    public init(
        status: String = "ok",
        version: String = "",
        lanIp: String = "",
        interactionState: String = "IDLE",
        outputDevice: String = "",
        volume: Double = 0.5,
        maxVolumeCap: Double = 0.7,
        engines: HealthEngines = HealthEngines(),
        localMic: LocalMicInfo = LocalMicInfo(),
        workingMemory: WorkingMemoryDTO = WorkingMemoryDTO()
    ) {
        self.status = status
        self.version = version
        self.lanIp = lanIp
        self.interactionState = interactionState
        self.outputDevice = outputDevice
        self.volume = volume
        self.maxVolumeCap = maxVolumeCap
        self.engines = engines
        self.localMic = localMic
        self.workingMemory = workingMemory
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        status = try container.decodeIfPresent(String.self, forKey: .status) ?? "ok"
        version = try container.decodeIfPresent(String.self, forKey: .version) ?? ""
        lanIp = try container.decodeIfPresent(String.self, forKey: .lanIp) ?? ""
        interactionState = try container.decodeIfPresent(String.self, forKey: .interactionState) ?? "IDLE"
        outputDevice = try container.decodeIfPresent(String.self, forKey: .outputDevice) ?? ""
        volume = try container.decodeIfPresent(Double.self, forKey: .volume) ?? 0.5
        maxVolumeCap = try container.decodeIfPresent(Double.self, forKey: .maxVolumeCap) ?? 0.7
        engines = try container.decodeIfPresent(HealthEngines.self, forKey: .engines) ?? HealthEngines()
        localMic = try container.decodeIfPresent(LocalMicInfo.self, forKey: .localMic) ?? LocalMicInfo()
        workingMemory = try container.decodeIfPresent(WorkingMemoryDTO.self, forKey: .workingMemory) ?? WorkingMemoryDTO()
    }
}

// MARK: - InitPayload

/// WebSocket init 事件的 data 载荷，对应 app/api/ws_audio.py 的 init 事件。
public struct InitPayload: Codable, Equatable, Sendable {
    public var clientId: String
    public var interactionState: String
    public var playback: PlaybackSnapshot
    public var settings: SettingsDTO
    public var animalGame: AnimalGameState
    public var conversationActive: Bool
    public var workingMemory: WorkingMemoryDTO

    private enum CodingKeys: String, CodingKey {
        case playback, settings
        case clientId = "client_id"
        case interactionState = "interaction_state"
        case animalGame = "animal_game"
        case conversationActive = "conversation_active"
        case workingMemory = "working_memory"
    }

    public init(
        clientId: String = "",
        interactionState: String = "IDLE",
        playback: PlaybackSnapshot = PlaybackSnapshot(),
        settings: SettingsDTO = SettingsDTO(),
        animalGame: AnimalGameState = AnimalGameState(),
        conversationActive: Bool = false,
        workingMemory: WorkingMemoryDTO = WorkingMemoryDTO()
    ) {
        self.clientId = clientId
        self.interactionState = interactionState
        self.playback = playback
        self.settings = settings
        self.animalGame = animalGame
        self.conversationActive = conversationActive
        self.workingMemory = workingMemory
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        clientId = try container.decodeIfPresent(String.self, forKey: .clientId) ?? ""
        interactionState = try container.decodeIfPresent(String.self, forKey: .interactionState) ?? "IDLE"
        playback = try container.decodeIfPresent(PlaybackSnapshot.self, forKey: .playback) ?? PlaybackSnapshot()
        settings = try container.decodeIfPresent(SettingsDTO.self, forKey: .settings) ?? SettingsDTO()
        animalGame = try container.decodeIfPresent(AnimalGameState.self, forKey: .animalGame) ?? AnimalGameState()
        conversationActive = try container.decodeIfPresent(Bool.self, forKey: .conversationActive) ?? false
        workingMemory = try container.decodeIfPresent(WorkingMemoryDTO.self, forKey: .workingMemory) ?? WorkingMemoryDTO()
    }
}
