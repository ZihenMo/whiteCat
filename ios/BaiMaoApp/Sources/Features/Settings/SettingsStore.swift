import Foundation
import Observation
import BaiMaoCore

/// 设置页状态商店：服务器连接、健康/设置/设备加载、逐字段自动保存与失败回滚、高级设置测试与底座入口。
@MainActor
@Observable
final class SettingsStore {
    // MARK: - State

    private(set) var health: HealthResponse?
    private(set) var settings: SettingsDTO?
    private(set) var devices: AudioDevicesResponse?
    private(set) var isLoading = false
    private(set) var isSaving = false
    var serverAddressText = ""
    private(set) var isApplyingServer = false
    private(set) var isTestingLLM = false
    private(set) var isTestingTTS = false
    private(set) var isEnteringDock = false
    private(set) var pendingFields: Set<String> = []
    private(set) var editingFields: Set<String> = []

    @ObservationIgnored private weak var model: AppModel?
    @ObservationIgnored private var activeSaveCount = 0
    @ObservationIgnored private var refreshGeneration = 0

    // MARK: - Attach & editing state

    /// 绑定全局 AppModel；首次绑定时用会话层已有设置作为初始快照，避免刷新前界面为空。
    func attach(model: AppModel) {
        self.model = model
        if settings == nil {
            settings = model.session.state.settings
        }
    }

    func isPending(_ field: String) -> Bool {
        pendingFields.contains(field)
    }

    func beginEditing(_ key: String) {
        editingFields.insert(key)
    }

    func endEditing(_ key: String) {
        editingFields.remove(key)
    }

    func endAllEditing() {
        editingFields.removeAll()
    }

    // MARK: - Loading

    /// 并发拉取 health/settings/devices（forceDevices 或设备缓存为空时刷新设备），更新状态并 toast 失败原因。
    func refresh(forceDevices: Bool = false) async {
        guard let model else { return }
        refreshGeneration += 1
        let generation = refreshGeneration
        isLoading = true
        let shouldFetchDevices = forceDevices || devices == nil
        let api = model.api

        let healthTask = Task { try await api.fetchHealth() }
        let settingsTask = Task { try await api.fetchSettings() }
        let devicesTask: Task<AudioDevicesResponse, Error>? = shouldFetchDevices
            ? Task { try await api.fetchAudioDevices() }
            : nil

        var firstError: Error?
        var newHealth: HealthResponse?
        var newSettings: SettingsDTO?
        var newDevices: AudioDevicesResponse?

        do {
            newHealth = try await healthTask.value
        } catch {
            if !Self.isCancellation(error) { firstError = firstError ?? error }
        }
        do {
            newSettings = try await settingsTask.value
        } catch {
            if !Self.isCancellation(error) { firstError = firstError ?? error }
        }
        if let devicesTask {
            do {
                newDevices = try await devicesTask.value
            } catch {
                if !Self.isCancellation(error) { firstError = firstError ?? error }
            }
        }

        guard generation == refreshGeneration else { return }
        isLoading = false
        guard !Task.isCancelled else { return }

        if let newHealth { health = newHealth }
        if let newSettings { settings = newSettings }
        if let newDevices { devices = newDevices }
        if let firstError {
            model.toast.show(
                Self.errorMessage(firstError, fallback: SettingsLogic.refreshFailedFallback),
                duration: 3.0
            )
        }
    }

    /// 状态卡「刷新」：清设备缓存并强制重拉，结束后 toast 状态已刷新。
    func refreshStatus() async {
        devices = nil
        await refresh(forceDevices: true)
        guard !Task.isCancelled else { return }
        model?.toast.show(SettingsLogic.statusRefreshedToast)
    }

    // MARK: - PATCH core

    /// 提交设置 patch：成功用后端回写 settings 替换本地并 toast 已自动保存；失败 toast 中文错误并执行 rollback。
    @discardableResult
    func patch(
        _ patch: [String: JSONValue],
        rollback: @escaping () -> Void = {}
    ) async -> Bool {
        guard let model else {
            rollback()
            return false
        }
        activeSaveCount += 1
        isSaving = true
        defer {
            activeSaveCount -= 1
            if activeSaveCount <= 0 {
                activeSaveCount = 0
                isSaving = false
            }
        }
        do {
            let updated = try await model.api.patchSettings(patch)
            settings = updated
            model.toast.show(SettingsLogic.autoSavedToast, duration: 1.3)
            return true
        } catch {
            if Self.isCancellation(error) {
                rollback()
                return false
            }
            model.toast.show(
                Self.errorMessage(error, fallback: SettingsLogic.saveFailedFallback),
                duration: 3.6
            )
            rollback()
            return false
        }
    }

    /// 乐观更新字段后提交；请求期间 field 记入 pendingFields 供控件禁用，失败恢复上一次成功快照。
    @discardableResult
    private func mutate(
        field: String,
        patch patchDict: [String: JSONValue],
        optimistic: (inout SettingsDTO) -> Void
    ) async -> Bool {
        guard !pendingFields.contains(field) else { return false }
        let previous = settings
        if var copy = settings {
            optimistic(&copy)
            settings = copy
        }
        pendingFields.insert(field)
        let ok = await patch(patchDict) { [weak self] in
            guard let self else { return }
            if let previous {
                self.settings = previous
            }
        }
        pendingFields.remove(field)
        return ok
    }

    // MARK: - Switch actions

    @discardableResult
    func setContinuousConversationEnabled(_ enabled: Bool) async -> Bool {
        await mutate(
            field: "continuous_conversation_enabled",
            patch: ["continuous_conversation_enabled": .bool(enabled)],
            optimistic: { $0.continuousConversationEnabled = enabled }
        )
    }

    @discardableResult
    func setDeepThinkingEnabled(_ enabled: Bool) async -> Bool {
        await mutate(
            field: "llm_disable_thinking",
            patch: SettingsLogic.deepThinkingPatch(enabled: enabled),
            optimistic: { $0.llmDisableThinking = !enabled }
        )
    }

    @discardableResult
    func setEnableLocalMic(_ enabled: Bool) async -> Bool {
        await mutate(
            field: "enable_local_mic",
            patch: ["enable_local_mic": .bool(enabled)],
            optimistic: { $0.enableLocalMic = enabled }
        )
    }

    @discardableResult
    func setAutoSaveUtteranceClips(_ enabled: Bool) async -> Bool {
        await mutate(
            field: "auto_save_utterance_clips",
            patch: ["auto_save_utterance_clips": .bool(enabled)],
            optimistic: { $0.autoSaveUtteranceClips = enabled }
        )
    }

    @discardableResult
    func setEnableBilibiliSearch(_ enabled: Bool) async -> Bool {
        await mutate(
            field: "enable_bilibili_search",
            patch: ["enable_bilibili_search": .bool(enabled)],
            optimistic: { $0.enableBilibiliSearch = enabled }
        )
    }

    // MARK: - Select actions

    @discardableResult
    func setContinuousTimeout(_ seconds: Int) async -> Bool {
        await mutate(
            field: "continuous_conversation_timeout_sec",
            patch: ["continuous_conversation_timeout_sec": .number(Double(seconds))],
            optimistic: { $0.continuousConversationTimeoutSec = seconds }
        )
    }

    @discardableResult
    func setThinkingBudget(_ tokens: Int) async -> Bool {
        await mutate(
            field: "llm_thinking_budget_tokens",
            patch: ["llm_thinking_budget_tokens": .number(Double(tokens))],
            optimistic: { $0.llmThinkingBudgetTokens = tokens }
        )
    }

    @discardableResult
    func setPoemPace(_ value: Double) async -> Bool {
        await mutate(
            field: "poem_target_chars_per_sec",
            patch: ["poem_target_chars_per_sec": .number(value)],
            optimistic: { $0.poemTargetCharsPerSec = value }
        )
    }

    @discardableResult
    func setOutputDevice(_ name: String) async -> Bool {
        await mutate(
            field: "output_device_name",
            patch: ["output_device_name": .string(name)],
            optimistic: {
                $0.outputDeviceName = name
                $0.resolvedOutputDevice = name
            }
        )
    }

    @discardableResult
    func setTTSEngine(_ engine: String) async -> Bool {
        await mutate(
            field: "tts_engine",
            patch: ["tts_engine": .string(engine)],
            optimistic: { $0.ttsEngine = engine }
        )
    }

    @discardableResult
    func setQwen3Voice(_ voice: String) async -> Bool {
        await mutate(
            field: "qwen3_tts_voice",
            patch: ["qwen3_tts_voice": .string(voice)],
            optimistic: { $0.qwen3TtsVoice = voice }
        )
    }

    // MARK: - Volume cap

    @discardableResult
    func setVolumeCapPercent(_ percent: Int) async -> Bool {
        let value = SettingsLogic.volumeCapValue(percent: percent)
        return await mutate(
            field: "max_volume_cap",
            patch: ["max_volume_cap": .number(value)],
            optimistic: { $0.maxVolumeCap = value }
        )
    }

    // MARK: - Text commit actions

    @discardableResult
    func commitRoleName(_ value: String) async -> Bool {
        await patch(["role_name": .string(value)])
    }

    @discardableResult
    func commitWakeWord(_ value: String) async -> Bool {
        await patch(["wake_word": .string(value)])
    }

    @discardableResult
    func commitChildName(_ value: String) async -> Bool {
        await patch(["child_name": .string(value)])
    }

    @discardableResult
    func commitChildAge(_ raw: String) async -> Bool {
        let months = SettingsLogic.childAgeValue(raw)
        return await patch(["child_age_months": .number(Double(months))])
    }

    @discardableResult
    func commitInputDeviceName(_ value: String) async -> Bool {
        await patch(["input_device_name": .string(value)])
    }

    @discardableResult
    func commitLLMBaseUrl(_ value: String) async -> Bool {
        await patch(["llm_base_url": .string(value)])
    }

    @discardableResult
    func commitLLMModel(_ value: String) async -> Bool {
        await patch(["llm_model": .string(value)])
    }

    @discardableResult
    func commitQwen3APIUrl(_ value: String) async -> Bool {
        await patch(["qwen3_tts_api_url": .string(value)])
    }

    // MARK: - Server connection

    /// 保存并重连：`model.updateServerBaseURL` 完成校验、持久化、更新 APIClient 基址并触发 `session.reconnect()`，
    /// 成功后用新地址强制刷新 health/settings/devices。
    func applyServerAddress(model: AppModel) async {
        guard !isApplyingServer else { return }
        isApplyingServer = true
        defer { isApplyingServer = false }
        let result = model.updateServerBaseURL(serverAddressText)
        switch result {
        case .success:
            serverAddressText = model.serverConfig.currentDisplayString
            model.toast.show(SettingsLogic.serverUpdatedToast, duration: 2.6)
            await refresh(forceDevices: true)
        case .failure(let error):
            model.toast.show(
                Self.errorMessage(error, fallback: SettingsLogic.serverApplyFailedFallback),
                duration: 4.0
            )
        }
    }

    // MARK: - Advanced actions

    /// 测试 LLM 连接：POST `/api/settings/test-llm` 并按 online/error toast 结果。
    func runTestLLM() async {
        guard let model, !isTestingLLM else { return }
        isTestingLLM = true
        defer { isTestingLLM = false }
        do {
            let response = try await model.api.testLLMConnection()
            model.toast.show(SettingsLogic.testLLMToast(response), duration: 4.0)
        } catch {
            guard !Self.isCancellation(error) else { return }
            model.toast.show(
                Self.errorMessage(error, fallback: SettingsLogic.testConnectionFailure),
                duration: 4.0
            )
        }
    }

    /// 试听：先 PATCH 当前 TTS 引擎与音色，再 POST `/api/settings/test-tts` 并 toast 结果。
    func runTestTTS() async {
        guard let model, !isTestingTTS else { return }
        isTestingTTS = true
        defer { isTestingTTS = false }
        let current = settings ?? model.session.state.settings
        let engine = SettingsLogic.resolvedTTSEngine(current.ttsEngine)
        let voice = SettingsLogic.resolvedQwen3Voice(current.qwen3TtsVoice)
        _ = await patch([
            "tts_engine": .string(engine),
            "qwen3_tts_voice": .string(voice),
        ])
        do {
            let response = try await model.api.testTTSVoice()
            model.toast.show(SettingsLogic.testTTSToast(response), duration: 3.0)
        } catch {
            guard !Self.isCancellation(error) else { return }
            model.toast.show(
                Self.errorMessage(error, fallback: SettingsLogic.auditionFailure),
                duration: 3.5
            )
        }
    }

    // MARK: - Dock entry

    /// 进入纯黑底座模式；启动失败的 toast 由 `SessionStore.enterDockMode()` 统一给出。
    func enterDock(model: AppModel) async {
        guard !isEnteringDock else { return }
        isEnteringDock = true
        defer { isEnteringDock = false }
        await model.session.enterDockMode()
    }

    // MARK: - WS events

    /// 合并 WS `settings_updated` 的部分字段；本地编辑期间以 store 状态为准，跳过外部合并。
    func handleEvent(_ message: WSMessage) {
        guard message.event == WSEvent.settingsUpdated.rawValue else { return }
        guard let payload = message.data["settings"], payload.objectValue != nil else { return }
        guard editingFields.isEmpty else { return }
        let base = settings ?? model?.session.state.settings ?? SettingsDTO()
        settings = SettingsLogic.mergeSettings(current: base, updated: payload)
    }

    // MARK: - Helpers

    private static func errorMessage(_ error: Error, fallback: String) -> String {
        if let localized = error as? LocalizedError,
           let description = localized.errorDescription,
           !description.isEmpty {
            return description
        }
        if type(of: error) == NSError.self {
            let description = (error as NSError).localizedDescription
            if !description.isEmpty { return description }
        }
        return fallback
    }

    private static func isCancellation(_ error: Error) -> Bool {
        if error is CancellationError { return true }
        if let apiError = error as? APIError, case .transport(let underlying) = apiError {
            if underlying is CancellationError { return true }
            if let urlError = underlying as? URLError, urlError.code == .cancelled { return true }
        }
        return false
    }
}
