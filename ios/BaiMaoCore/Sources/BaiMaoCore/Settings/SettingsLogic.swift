import Foundation

/// 引擎状态圆点，对齐 `settings.js` 的 status-dot 样式（online 绿 / warn 橙 / offline 灰红）。
public enum StatusDot: String, Equatable, Sendable {
    case online
    case warn
    case offline
}

/// 下拉选项的通用值类型（value 同时作为 SwiftUI Identifiable 的 id）。
public struct SettingsOption<Value: Hashable & Sendable>: Equatable, Sendable, Identifiable {
    public var value: Value
    public var label: String

    public var id: Value { value }

    public init(value: Value, label: String) {
        self.value = value
        self.label = label
    }
}

/// 输出设备下拉选项（与 PWA `#set-output-device` option 对齐）。
public struct OutputDeviceOption: Equatable, Sendable, Identifiable {
    public var value: String
    public var label: String
    public var isSelected: Bool

    public var id: String { value }

    public init(value: String, label: String, isSelected: Bool) {
        self.value = value
        self.label = label
        self.isSelected = isSelected
    }
}

/// 设置页纯逻辑：引擎状态推导、设备筛选算法、选项列表、PATCH 构造、设置合并与全部文案常量。
/// 逐条对齐 `app/web/js/views/settings.js` 与 `app/api/routes_settings.py`。
public enum SettingsLogic {
    // MARK: - Copy constants

    public static let autoSavedToast = "已自动保存"
    public static let saveFailedFallback = "保存失败"
    public static let statusRefreshedToast = "状态已刷新"
    public static let refreshFailedFallback = "刷新状态失败"
    public static let testConnectionFailure = "连接失败"
    public static let auditionFailure = "试听失败"
    public static let serverUpdatedToast = "服务器地址已更新，正在重新连接..."
    public static let serverApplyFailedFallback = "服务器地址更新失败"
    public static let serverInvalidFallback = "服务器地址无效"
    public static let dockButtonTitle = "启动纯黑桌面收音底座模式"

    public static let serverCardTitle = "🔗 白猫服务连接"
    public static let serverAddressFieldTitle = "服务器地址"
    public static let serverAddressPlaceholder = "http://win-desk.local:8686"
    public static let serverDescription = "原生 App 通过家庭内网 HTTP 8686 直连白猫服务（默认 http://win-desk.local:8686），无需安装根证书"
    public static let serverApplyButtonTitle = "保存并重连"

    public static let statusCardTitle = "本地引擎状态"
    public static let refreshButtonTitle = "刷新"
    public static let editButtonTitle = "编辑"
    public static let llmRowTitle = "大模型"
    public static let wakeVadRowTitle = "唤醒与端点"
    public static let asrRowTitle = "语音识别"
    public static let ttsRowTitle = "语音合成"

    public static let continuousSectionTitle = "连续对话"
    public static let continuousEnabledTitle = "开启连续对话"
    public static let continuousEnabledDescription = "唤醒或点按说完后继续聆听；说“退下吧”会关闭本模式并回到待唤醒"
    public static let continuousTimeoutTitle = "静默等待"
    public static let continuousTimeoutDescription = "回答结束后等待多久退回待唤醒"

    public static let answerSectionTitle = "回答方式"
    public static let deepThinkingTitle = "深度思考"
    public static let deepThinkingDescription = "开启后模型先推理再回答，时间推算和复杂问题更准；思考内容不会念出来，关闭响应更快"
    public static let thinkingBudgetTitle = "思考长度上限"
    public static let thinkingBudgetDescription = "限制单次深度思考长度，超出后立即给出口语回答，避免久等无回应"

    public static let wakeSectionTitle = "唤醒与称呼"
    public static let roleNameTitle = "伴侣角色名"
    public static let wakeWordTitle = "语音唤醒词"
    public static let childNameTitle = "宝宝昵称"
    public static let childAgeTitle = "月龄"

    public static let soundSectionTitle = "声音与护耳"
    public static let outputDeviceTitle = "音频输出设备"
    public static let systemDefaultOutputLabel = "系统默认输出"
    public static let volumeCapTitle = "护耳硬音量上限"
    public static let volumeCapDescription = "任何播控都无法超过此安全阈值"
    public static let poemPaceTitle = "古诗朗诵语速"
    public static let poemPaceDescription = "仅对古诗正文生效，自然对话保持原声不减速"
    public static let localMicTitle = "PC 本地无线麦常驻监听"
    public static let localMicDescription = "启用本地独立 2.4G 无线麦"
    public static let localMicKeywordTitle = "本地无线麦关键词（未接留空）"
    public static let localMicKeywordPlaceholder = "例如：Wireless Mic / USB"

    public static let contentSectionTitle = "内容与记录"
    public static let autoSaveClipsTitle = "自动保存宝宝原声"
    public static let autoSaveClipsDescription = "宝宝开口匹配古诗时自动保存 WAV"
    public static let bilibiliTitle = "联网补齐曲库"
    public static let bilibiliDescription = "本地未命中时自动搜索并缓存 B 站儿童音频"

    public static let dockSectionTitle = "旧手机纯黑常驻底座"

    public static let advancedSheetTitle = "高级设置"
    public static let advancedCloseButtonTitle = "×"
    public static let doneButtonTitle = "完成"
    public static let llmBaseUrlTitle = "LM Studio API 地址"
    public static let llmBaseUrlPlaceholder = "http://127.0.0.1:1234/v1"
    public static let llmModelTitle = "LLM 模型名"
    public static let llmModelPlaceholder = "auto"
    public static let llmModelHint = "填 auto 可自动探测已加载模型"
    public static let ttsEngineTitle = "TTS 语音引擎"
    public static let qwen3ApiUrlTitle = "Qwen3-TTS API 地址"
    public static let qwen3ApiUrlPlaceholder = "http://127.0.0.1:50080"
    public static let qwen3ApiUrlHint = "在 GPU 机器运行 python -m app.ai.tts.server --host 0.0.0.0 --port 50080"
    public static let qwen3VoiceTitle = "Qwen3-TTS 音色"
    public static let auditionButtonTitle = "试听"
    public static let auditioningButtonTitle = "试听中..."
    public static let testConnectionButtonTitle = "测试连接"
    public static let testingButtonTitle = "测试中..."

    public static let defaultTTSEngine = "qwen3"
    public static let defaultQwen3Voice = "serena"
    public static let defaultThinkingBudgetTokens = 128
    public static let defaultPoemPace = 1.85
    public static let defaultChildAgeMonths = 24
    public static let childAgeRange = 6...96
    public static let defaultVolumeCapPercent = 70
    public static let volumeCapRange = 20...100

    // MARK: - Engine status

    /// 状态摘要中解析后的模型名：优先配置的非 auto 模型，否则首个可用模型或“自动探测”。
    public static func resolvedModel(settings: SettingsDTO, health: HealthResponse) -> String {
        let configured = settings.llmModel.trimmingCharacters(in: .whitespacesAndNewlines)
        if !configured.isEmpty && configured.lowercased() != "auto" {
            return configured
        }
        if let first = health.engines.llm.availableModels?.first {
            return first
        }
        return "自动探测"
    }

    public static func llmStatus(
        health: HealthResponse,
        settings: SettingsDTO
    ) -> (dot: StatusDot, value: String, detail: String?) {
        let llm = health.engines.llm
        let online = llm.online == true
        let reachable = llm.serverReachable == true
        let dot: StatusDot = online ? .online : (reachable ? .warn : .offline)
        let statusText = online ? "就绪" : (reachable ? "模型未加载" : "未连接")
        let model = resolvedModel(settings: settings, health: health)
        return (dot, "\(statusText) · \(model)", llm.detail)
    }

    /// 仅有 `HealthResponse` 时的便捷重载：用 `engines.llm.configured_model` 作为配置模型名。
    public static func llmStatus(
        health: HealthResponse
    ) -> (dot: StatusDot, value: String, detail: String?) {
        let configuredModel = health.engines.llm.configuredModel ?? ""
        return llmStatus(
            health: health,
            settings: SettingsDTO(llmModel: configuredModel)
        )
    }

    public static func wakeVadStatus(health: HealthResponse) -> (dot: StatusDot, value: String) {
        let kwsReady = health.engines.kws.ready == true
        let vadReady = health.engines.vad.ready == true
        let dot: StatusDot = kwsReady ? .online : .offline
        let value = "KWS \(kwsReady ? "就绪" : "待就绪") · VAD \(vadReady ? "就绪" : "待就绪")"
        return (dot, value)
    }

    public static func asrStatus(health: HealthResponse) -> (dot: StatusDot, value: String) {
        let ready = health.engines.asr.ready == true
        return (ready ? .online : .offline, "\(ready ? "就绪" : "待就绪") · SenseVoice")
    }

    public static func ttsStatus(
        health: HealthResponse,
        settings: SettingsDTO
    ) -> (dot: StatusDot, value: String) {
        let tts = health.engines.tts
        let ready = tts.ready == true
        let engineName = nonEmpty(tts.name) ?? nonEmpty(settings.ttsEngine) ?? "TTS"
        return (ready ? .online : .offline, "\(engineName) · \(ready ? "就绪" : "待就绪")")
    }

    // MARK: - Output devices

    /// hostapi 优先级：WASAPI=3，DIRECTSOUND=2，MME=1，其他=0（大小写不敏感）。
    static func hostRank(_ hostapi: String?) -> Int {
        let upper = (hostapi ?? "").uppercased()
        if upper.contains("WASAPI") { return 3 }
        if upper.contains("DIRECTSOUND") { return 2 }
        if upper.contains("MME") { return 1 }
        return 0
    }

    /// 输出设备筛选：过滤 HFP、优先 WASAPI、跳过映射器/主驱动、按 name 去重保留高 rank、
    /// 先精确后包含匹配当前设置，并生成带“系统默认输出”的选项列表。
    public static func outputOptions(
        devices: AudioDevicesResponse,
        settings: SettingsDTO
    ) -> (options: [OutputDeviceOption], matchedName: String?, showHostApiTag: Bool) {
        let nonHfp = devices.outputs.filter { $0.isHfpWarning != true }
        let wasapi = nonHfp.filter { ($0.hostapi ?? "").uppercased().contains("WASAPI") }
        let candidates = wasapi.isEmpty ? nonHfp : wasapi
        let showHostApiTag = wasapi.isEmpty

        var orderedKeys: [String] = []
        var chosen: [String: AudioDeviceDTO] = [:]
        for device in candidates {
            let key = device.name.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !key.isEmpty else { continue }
            if key.contains("声音映射器") || key == "主声音驱动程序" { continue }
            if let previous = chosen[key] {
                if hostRank(device.hostapi) > hostRank(previous.hostapi) {
                    chosen[key] = device
                }
            } else {
                orderedKeys.append(key)
                chosen[key] = device
            }
        }
        let deduped = orderedKeys.compactMap { chosen[$0] }

        let targetRaw = settings.resolvedOutputDevice.isEmpty
            ? settings.outputDeviceName
            : settings.resolvedOutputDevice
        let target = targetRaw.lowercased()
        var matchedName: String?
        if !target.isEmpty {
            let exact = deduped.first { $0.name.lowercased() == target }
            let partial = deduped.first { $0.name.lowercased().contains(target) }
            matchedName = (exact ?? partial)?.name
        }

        var options: [OutputDeviceOption] = [
            OutputDeviceOption(value: "", label: systemDefaultOutputLabel, isSelected: matchedName == nil)
        ]
        for device in deduped {
            let hostapi = device.hostapi ?? ""
            let label = (showHostApiTag && !hostapi.isEmpty)
                ? "\(device.name) [\(hostapi)]"
                : device.name
            options.append(
                OutputDeviceOption(
                    value: device.name,
                    label: label,
                    isSelected: matchedName == device.name
                )
            )
        }
        return (options, matchedName, showHostApiTag)
    }

    // MARK: - Option lists

    public static func timeoutOptions(current: Int) -> [SettingsOption<Int>] {
        var options: [SettingsOption<Int>] = [
            SettingsOption(value: 30, label: "30 秒"),
            SettingsOption(value: 60, label: "60 秒"),
            SettingsOption(value: 90, label: "90 秒"),
            SettingsOption(value: 120, label: "120 秒"),
            SettingsOption(value: 0, label: "持续（仅前台）"),
        ]
        if !options.contains(where: { $0.value == current }) {
            options.append(SettingsOption(value: current, label: "\(current) 秒"))
        }
        return options.sorted { $0.value < $1.value }
    }

    public static func thinkingBudgetOptions(current: Int) -> [SettingsOption<Int>] {
        var options: [SettingsOption<Int>] = [
            SettingsOption(value: 64, label: "简短（约 64 token）"),
            SettingsOption(value: 128, label: "适中（约 128 token）"),
            SettingsOption(value: 192, label: "较深入（约 192 token）"),
            SettingsOption(value: 256, label: "充分（约 256 token）"),
        ]
        if !options.contains(where: { $0.value == current }) {
            options.append(SettingsOption(value: current, label: "约 \(current) token"))
        }
        return options.sorted { $0.value < $1.value }
    }

    public static func poemPaceOptions(current: Double) -> [SettingsOption<Double>] {
        let value = current.isFinite ? current : defaultPoemPace
        var options: [SettingsOption<Double>] = [
            SettingsOption(value: 1.7, label: "慢读启蒙（1.7 字/秒）"),
            SettingsOption(value: 1.85, label: "舒缓适中（1.85 字/秒）"),
            SettingsOption(value: 2.0, label: "偏快自然（2.0 字/秒）"),
        ]
        if !options.contains(where: { abs($0.value - value) < 0.005 }) {
            options.append(SettingsOption(value: value, label: "\(numberText(value)) 字/秒"))
        }
        return options.sorted { $0.value < $1.value }
    }

    public static let ttsEngineOptions: [SettingsOption<String>] = [
        SettingsOption(value: "qwen3", label: "Qwen3-TTS-0.6B 本机进程内（Windows GPU）"),
        SettingsOption(value: "qwen3_api", label: "Qwen3-TTS 局域网/本地 API（Mac 推荐）"),
        SettingsOption(value: "cosyvoice", label: "CosyVoice2 本地服务（克隆家长声线）"),
        SettingsOption(value: "system", label: "系统自带语音（兜底）"),
    ]

    public static let qwen3VoiceOptions: [SettingsOption<String>] = [
        SettingsOption(value: "serena", label: "Serena（温柔舒缓女声）"),
        SettingsOption(value: "vivian", label: "Vivian（清亮灵动女声）"),
        SettingsOption(value: "sohee", label: "Sohee（柔和温婉女声）"),
        SettingsOption(value: "uncle_fu", label: "Uncle Fu（醇厚沉稳男声）"),
        SettingsOption(value: "dylan", label: "Dylan（自然阳光男声）"),
        SettingsOption(value: "eric", label: "Eric（亲切活泼男声）"),
    ]

    /// 归一下拉显示值：未知/空引擎回落到 qwen3（与 PWA 下拉首项一致）。
    public static func resolvedTTSEngine(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if ttsEngineOptions.contains(where: { $0.value == trimmed }) {
            return trimmed
        }
        return defaultTTSEngine
    }

    /// 归一下拉显示值：大小写不敏感匹配，未知/空音色回落到 serena。
    public static func resolvedQwen3Voice(_ raw: String) -> String {
        let normalized = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if qwen3VoiceOptions.contains(where: { $0.value == normalized }) {
            return normalized
        }
        return defaultQwen3Voice
    }

    public static func showQwen3APIURL(ttsEngine: String) -> Bool {
        ttsEngine == "qwen3_api"
    }

    public static func showQwen3Voice(ttsEngine: String) -> Bool {
        ttsEngine == "qwen3" || ttsEngine == "qwen3_api"
    }

    // MARK: - Patch construction & value conversion

    /// 深度思考开关写入后端取反字段 `llm_disable_thinking`。
    public static func deepThinkingPatch(enabled: Bool) -> [String: JSONValue] {
        ["llm_disable_thinking": .bool(!enabled)]
    }

    /// `max_volume_cap`（0…1）换算为滑杆百分比（20…100），默认 0.70。
    public static func volumeCapPercent(fromSettings settings: SettingsDTO) -> Int {
        let cap = settings.maxVolumeCap
        let base: Double
        if cap.isFinite && cap != 0 {
            base = cap
        } else {
            base = 0.7
        }
        let raw = Int((base * 100).rounded())
        return min(max(raw, volumeCapRange.lowerBound), volumeCapRange.upperBound)
    }

    /// 滑杆百分比（20…100）换算为提交给后端的 0…1 音量上限。
    public static func volumeCapValue(percent: Int) -> Double {
        let clamped = min(max(percent, volumeCapRange.lowerBound), volumeCapRange.upperBound)
        return Double(clamped) / 100.0
    }

    public static func thinkingBudgetValue(_ raw: String) -> Int {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return Int(trimmed) ?? defaultThinkingBudgetTokens
    }

    public static func thinkingBudgetValue(_ tokens: Int) -> Int {
        tokens
    }

    public static func poemPaceValue(_ raw: String) -> Double {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let value = Double(trimmed), value.isFinite, value > 0 else {
            return defaultPoemPace
        }
        return value
    }

    public static func poemPaceValue(_ value: Double) -> Double {
        guard value.isFinite, value > 0 else { return defaultPoemPace }
        return value
    }

    public static func childAgeValue(_ raw: String) -> Int {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let months = Int(trimmed) ?? defaultChildAgeMonths
        return clampedChildAge(months)
    }

    public static func childAgeValue(_ months: Int) -> Int {
        clampedChildAge(months)
    }

    public static func clampedChildAge(_ months: Int) -> Int {
        min(max(months, childAgeRange.lowerBound), childAgeRange.upperBound)
    }

    /// 合并 WS `settings_updated` 的部分字段（与 `SessionStore.applySettingsUpdate` 字段集一致）。
    public static func mergeSettings(current: SettingsDTO, updated: JSONValue) -> SettingsDTO {
        guard updated.objectValue != nil else { return current }
        var settings = current
        if let v = updated["role_name"]?.stringValue { settings.roleName = v }
        if let v = updated["wake_word"]?.stringValue { settings.wakeWord = v }
        if let v = updated["child_name"]?.stringValue { settings.childName = v }
        if let v = updated["child_age_months"]?.intValue { settings.childAgeMonths = v }
        if let v = updated["auto_save_utterance_clips"]?.boolValue { settings.autoSaveUtteranceClips = v }
        if let v = updated["continuous_conversation_enabled"]?.boolValue { settings.continuousConversationEnabled = v }
        if let v = updated["continuous_conversation_timeout_sec"]?.intValue { settings.continuousConversationTimeoutSec = v }
        if let v = updated["output_device_name"]?.stringValue { settings.outputDeviceName = v }
        if let v = updated["resolved_output_device"]?.stringValue { settings.resolvedOutputDevice = v }
        if let v = updated["input_device_name"]?.stringValue { settings.inputDeviceName = v }
        if let v = updated["enable_local_mic"]?.boolValue { settings.enableLocalMic = v }
        if let v = updated["local_mic_active"]?.boolValue { settings.localMicActive = v }
        if let v = updated["local_mic_name"]?.stringValue { settings.localMicName = v }
        if let v = updated["max_volume_cap"]?.doubleValue { settings.maxVolumeCap = v }
        if let v = updated["llm_base_url"]?.stringValue { settings.llmBaseUrl = v }
        if let v = updated["llm_model"]?.stringValue { settings.llmModel = v }
        if let v = updated["llm_disable_thinking"]?.boolValue { settings.llmDisableThinking = v }
        if let v = updated["llm_thinking_budget_tokens"]?.intValue { settings.llmThinkingBudgetTokens = v }
        if let v = updated["llm_timeout_sec"]?.doubleValue { settings.llmTimeoutSec = v }
        if let v = updated["tts_engine"]?.stringValue { settings.ttsEngine = v }
        if let v = updated["qwen3_tts_voice"]?.stringValue { settings.qwen3TtsVoice = v }
        if let v = updated["qwen3_tts_api_url"]?.stringValue { settings.qwen3TtsApiUrl = v }
        if let v = updated["poem_target_chars_per_sec"]?.doubleValue { settings.poemTargetCharsPerSec = v }
        if let v = updated["active_tts_engine"]?.stringValue { settings.activeTtsEngine = v }
        if let v = updated["active_tts_detail"]?.stringValue { settings.activeTtsDetail = v }
        if let v = updated["enable_bilibili_search"]?.boolValue { settings.enableBilibiliSearch = v }
        if let object = updated.objectValue {
            var rawObject = settings.raw.objectValue ?? [:]
            for (key, value) in object {
                rawObject[key] = value
            }
            settings.raw = .object(rawObject)
        }
        return settings
    }

    // MARK: - Toast & display copy

    public static func testLLMToast(_ response: TestLLMResponse) -> String {
        if response.online {
            let latency = response.latencyMs ?? 0
            let reply = response.sampleReply ?? ""
            return "连通成功（\(latency)ms）：\(reply)"
        }
        if let error = nonEmpty(response.error) {
            return error
        }
        return "连接失败"
    }

    public static func testTTSToast(_ response: TestTTSResponse) -> String {
        let detail = response.actualDetail ?? response.engine ?? ""
        let elapsed = response.elapsedMs ?? 0
        return "试听成功：\(detail) (\(elapsed)ms)"
    }

    public static func testTSToast(_ response: TestTTSResponse) -> String {
        testTTSToast(response)
    }

    public static func dockDescription(wakeWord: String) -> String {
        let word = wakeWord.isEmpty ? "白猫白猫" : wakeWord
        return "将闲置手机插电放在桌面，开启后屏幕保持常亮并实时把 16kHz 音频推给 PC 跑“\(word)”全天候唤醒。"
    }

    public static func serverInfoText(version: String?, lanIp: String?) -> String? {
        var parts: [String] = []
        if let version = nonEmpty(version) {
            parts.append("版本 \(version)")
        }
        if let lanIp = nonEmpty(lanIp) {
            parts.append("局域网 IP \(lanIp)")
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    public static func wsStatusText(online: Bool) -> String {
        online ? "WebSocket 已连接" : "WebSocket 未连接"
    }

    // MARK: - Helpers

    private static func nonEmpty(_ value: String?) -> String? {
        guard let value else { return nil }
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    private static func numberText(_ value: Double) -> String {
        if value == value.rounded() && abs(value) < 1e15 {
            return String(Int(value))
        }
        return String(format: "%.10g", locale: Locale(identifier: "en_US_POSIX"), value)
    }
}
