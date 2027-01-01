import Foundation
import Observation

/// 全局会话状态机：连接 WebSocket、采集推流、事件分发与 PTT/免提命令顺序。
@MainActor
@Observable
public final class SessionStore {
    public private(set) var state: SessionState

    @ObservationIgnored private let transport: SocketTransport
    @ObservationIgnored private let api: SessionAPI
    @ObservationIgnored private let audio: AudioCaptureControlling
    @ObservationIgnored private let baseURLProvider: () -> URL
    @ObservationIgnored private let toast: (String, TimeInterval) -> Void

    @ObservationIgnored private var eventTask: Task<Void, Never>?
    @ObservationIgnored private var eventHandlers: [UUID: @MainActor (WSMessage, SessionState) -> Void] = [:]
    @ObservationIgnored private var captureGeneration = 0
    @ObservationIgnored private var streamStartOwner: Int?
    @ObservationIgnored private var isInBackground = false
    @ObservationIgnored private var disconnectTask: Task<Void, Never>?
    @ObservationIgnored private var connectionEpoch = 0
    @ObservationIgnored private var streamStartCommandSequence = 0
    @ObservationIgnored private var handsFreeRetryPending = false

    public init(
        transport: SocketTransport,
        api: SessionAPI,
        audio: AudioCaptureControlling,
        baseURLProvider: @escaping () -> URL,
        toast: @escaping (String, TimeInterval) -> Void
    ) {
        self.transport = transport
        self.api = api
        self.audio = audio
        self.baseURLProvider = baseURLProvider
        self.toast = toast
        self.state = SessionState()
        configureAudioCallbacks()
    }

    // MARK: - Connection

    /// 首次连接：订阅 transport 事件与连接状态后发起连接。
    public func connect() {
        disconnectTask?.cancel()
        disconnectTask = nil
        installTransportCallbacksIfNeeded()
        startEventPumpIfNeeded()
        state.connectionState = .connecting
        transport.connect(baseURL: baseURLProvider())
        if transport.connectionState == .connected {
            applyConnectionState(online: true)
        }
    }

    /// 主动断开并停流；先停采集并发送停止命令，再断开传输，之后不再自动重连。
    public func disconnect() {
        state.conversationActive = false
        state.wsOnline = false
        state.connectionState = .disconnected
        handsFreeRetryPending = false
        disconnectTask?.cancel()
        let mode = audio.currentMode
        let wasStreamModeActive = state.streamModeActive
        let wasPttHolding = state.pttHolding
        state.streamModeActive = false
        state.pttHolding = false
        _ = bumpGeneration()
        let needsTeardown = audio.isActive || mode != nil || wasStreamModeActive
        let task = Task { @MainActor [weak self] in
            guard let self else { return }
            if needsTeardown {
                await self.tearDownCaptureForDisconnect(
                    fallbackMode: mode,
                    wasStreamModeActive: wasStreamModeActive,
                    wasPttHolding: wasPttHolding
                )
            }
            guard !Task.isCancelled else { return }
            self.transport.disconnect()
        }
        disconnectTask = task
    }

    /// 断开后用当前 baseURLProvider() 重新连接（服务器地址切换）。
    public func reconnect() {
        disconnectTask?.cancel()
        disconnectTask = nil
        state.conversationActive = false
        state.wsOnline = false
        transport.disconnect()
        installTransportCallbacksIfNeeded()
        startEventPumpIfNeeded()
        state.connectionState = .connecting
        transport.connect(baseURL: baseURLProvider())
        if transport.connectionState == .connected {
            applyConnectionState(online: true)
        }
    }

    private func tearDownCaptureForDisconnect(
        fallbackMode: CaptureMode?,
        wasStreamModeActive: Bool,
        wasPttHolding: Bool
    ) async {
        let stoppedMode = await stopCaptureIfNeeded() ?? fallbackMode
        if stoppedMode == .stream || wasStreamModeActive {
            sendStreamModeStop()
        } else if stoppedMode == .ptt {
            transport.sendJSON(.pttStop)
            if wasPttHolding {
                state.pttHolding = false
            }
        }
        state.streamModeActive = false
    }

    // MARK: - Stream / PTT actions

    /// 默认免提：连接就绪或回前台时自动开启 stream 监听。
    public func startDefaultHandsFree() async {
        guard state.handsFreeWake,
              !state.pttHolding,
              !state.streamStarting,
              !state.isDockActive,
              state.connectionState != .connecting
        else { return }
        if audio.isActive && audio.currentMode == .stream { return }
        let generation = bumpGeneration()
        _ = await startStreamFlow(
            generation: generation,
            fallbackMessage: "请按住首页按钮说话以授权麦克风，松开会自动进入免提模式",
            duration: 4.2,
            resetConversationOnFailure: false
        )
    }

    /// 连续对话续听：把 stream 拉回来。
    public func ensureFollowupStream() async {
        guard !state.streamStarting, !state.handsFreeWake, !state.pttHolding else { return }
        guard state.conversationActive else { return }
        if audio.isActive && audio.currentMode == .stream { return }
        let generation = bumpGeneration()
        _ = await startStreamFlow(
            generation: generation,
            fallbackMessage: "无法继续监听，请重新点按说话",
            duration: 3.8,
            resetConversationOnFailure: true
        )
    }

    /// 按下说话：先停旧 stream，再 ptt_start → audio.start(.ptt)。
    public func orbPressBegan() async {
        guard !state.pttHolding else { return }
        state.pttHolding = true
        state.conversationActive = false
        state.handsFreeWake = false
        handsFreeRetryPending = false
        let generation = bumpGeneration()

        let previousMode = audio.currentMode
        if audio.isActive || previousMode != nil {
            await audio.stop()
            state.audioLevel = 0
            if previousMode == .stream {
                sendStreamModeStop()
            }
            state.streamModeActive = false
        }

        guard state.pttHolding, generation == captureGeneration else { return }
        transport.sendJSON(.pttStart)
        do {
            try await audio.start(mode: .ptt)
        } catch {
            guard generation == captureGeneration else { return }
            if state.pttHolding {
                state.pttHolding = false
            }
            toast(message(for: error, fallback: "无法启动麦克风，请重试"), 4.0)
        }
    }

    /// 松开说话：audio.stop → ptt_stop → stream_mode_start → audio.start(.stream)。
    public func orbPressEnded() async {
        guard state.pttHolding else { return }
        state.pttHolding = false
        let generation = bumpGeneration()

        await audio.stop()
        state.audioLevel = 0
        transport.sendJSON(.pttStop)

        state.streamStarting = true
        streamStartOwner = generation
        let epochAtStart = connectionEpoch
        let sequenceAtStart = streamStartCommandSequence
        let sentAtStart = sendStreamModeStartIfConnected()
        do {
            try await audio.start(mode: .stream)
            guard generation == captureGeneration else {
                if streamStartOwner == generation {
                    state.streamStarting = false
                    streamStartOwner = nil
                }
                return
            }
            if (!sentAtStart || connectionEpoch != epochAtStart)
                && streamStartCommandSequence == sequenceAtStart {
                sendStreamModeStartIfConnected()
            }
            state.handsFreeWake = true
            handsFreeRetryPending = false
            state.streamModeActive = true
            if streamStartOwner == generation {
                state.streamStarting = false
                streamStartOwner = nil
            }
        } catch {
            if generation == captureGeneration {
                state.handsFreeWake = false
                handsFreeRetryPending = false
                toast(message(for: error, fallback: "无法继续免提监听，请重新点按说话"), 3.6)
            }
            if streamStartOwner == generation {
                state.streamStarting = false
                streamStartOwner = nil
            }
        }
    }

    /// 顶部状态胶囊停止。
    public func toggleInterrupt() async {
        do {
            let result = try await api.interruptPlayback()
            if let raw = result.interactionState, let parsed = InteractionState(rawValue: raw) {
                state.interactionState = parsed
            }
            if let playback = result.playback {
                state.playback = playback
            }
            toast("已停止", 1.6)
        } catch {
            toast(message(for: error, fallback: "停止失败"), 3.0)
        }
    }

    /// 包住业务页 REST 请求，让界面在请求期间显示 THINKING。
    public func withListeningPending<T>(_ op: () async throws -> T) async throws -> T {
        state.pendingListening += 1
        defer {
            state.pendingListening = max(0, state.pendingListening - 1)
        }
        return try await op()
    }

    /// 纯黑底座模式：确保常驻免提流已启动并标记底座激活。
    public func enterDockMode() async {
        if audio.isActive && audio.currentMode == .stream {
            state.handsFreeWake = true
            handsFreeRetryPending = false
        } else {
            let generation = bumpGeneration()
            let started = await startStreamFlow(
                generation: generation,
                fallbackMessage: "无法启动常驻收音",
                duration: 4.0,
                resetConversationOnFailure: false
            )
            if !started { return }
        }
        state.isDockActive = true
    }

    /// 退出纯黑底座模式：若未在采集且仍处于免提态，恢复 stream。
    public func exitDockMode() async {
        state.isDockActive = false
        toast("已退出纯黑底座收音模式", 2.6)
        if !audio.isActive && state.handsFreeWake {
            await startDefaultHandsFree()
        }
    }

    /// 对齐 visibilitychange：切后台停 stream、关闭前台连续对话。
    public func appDidEnterBackground() async {
        isInBackground = true
        state.audioLevel = 0
        state.conversationActive = false
        if audio.currentMode == .stream {
            _ = bumpGeneration()
            await stopStream()
        }
    }

    /// 回到前台：仅在已连接且仍处于免提态时恢复 stream；未连接时交由连接上线分支启动。
    public func appDidBecomeActive() async {
        isInBackground = false
        guard state.wsOnline else { return }
        guard state.handsFreeWake,
              !state.pttHolding,
              !state.streamStarting
        else { return }
        if audio.isActive && audio.currentMode == .stream { return }
        let generation = bumpGeneration()
        _ = await startStreamFlow(
            generation: generation,
            fallbackMessage: "无法恢复免提监听",
            duration: 3.6,
            resetConversationOnFailure: false
        )
    }

    // MARK: - Event handler subscription

    public func addEventHandler(
        _ handler: @escaping @MainActor (WSMessage, SessionState) -> Void
    ) -> UUID {
        let id = UUID()
        eventHandlers[id] = handler
        return id
    }

    public func removeEventHandler(_ id: UUID) {
        eventHandlers.removeValue(forKey: id)
    }

    // MARK: - Event handling

    /// 处理一条原始 WS 事件：先更新全局状态，再转发给业务页订阅者。
    func handle(_ message: WSMessage) async {
        switch message.event {
        case WSEvent.initEvent.rawValue:
            await handleInit(message.data)
        case WSEvent.stateChanged.rawValue:
            handleStateChanged(message.data)
        case WSEvent.playbackState.rawValue:
            state.playback = mergePlayback(message.data, base: state.playback)
        case WSEvent.workingMemory.rawValue:
            handleWorkingMemory(message.data)
        case WSEvent.taskQueued.rawValue:
            let pending = message.data["pending"]?.intValue ?? 1
            toast("听到了，前面说完再回答你（排队 \(pending)）", 2.2)
        case WSEvent.mediaSuspended.rawValue:
            handleMediaSuspended(message.data)
        case WSEvent.taskNotification.rawValue:
            let text = nonEmptyString(message.data["text"]) ?? "后台任务完成"
            toast(text, 4.2)
        case WSEvent.backgroundTask.rawValue:
            handleBackgroundTask(message.data)
        case WSEvent.settingsUpdated.rawValue:
            if let settingsPayload = message.data["settings"], settingsPayload.objectValue != nil {
                applySettingsUpdate(settingsPayload)
            }
        case WSEvent.conversationState.rawValue:
            await handleConversationState(message.data)
        case WSEvent.wakeDetected.rawValue:
            handleWakeDetected(message.data)
        case WSEvent.asrTranscript.rawValue:
            if let text = message.data["text"]?.stringValue {
                state.lastTranscript = text
            }
        case WSEvent.baimaoReply.rawValue:
            if let text = message.data["text"]?.stringValue {
                state.lastReply = text
                state.lastError = nil
            }
        case WSEvent.systemError.rawValue:
            let text = nonEmptyString(message.data["message"]) ?? "系统处理遇到异常，请检查服务状态"
            state.lastError = text
            toast(text, 6.0)
        case WSEvent.momentCaptured.rawValue:
            let named = nonEmptyString(message.data["track_title"]) ?? nonEmptyString(message.data["transcript"]) ?? "成长片段"
            toast("已留存宝宝原声：\(named)", 2.6)
        case WSEvent.listenRecorded.rawValue:
            let title = message.data["title"]?.stringValue ?? ""
            toast("磨耳朵 +1：《\(title)》", 2.6)
        case WSEvent.streamMode.rawValue:
            if let active = message.data["active"]?.boolValue {
                state.streamModeActive = active
            }
        case WSEvent.animalGameState.rawValue:
            if let object = message.data.objectValue, !object.isEmpty,
               let game = message.data.decode(AnimalGameState.self) {
                state.animalGame = game
            }
        case WSEvent.mediaDucked.rawValue:
            if let duck = message.data["duck"]?.doubleValue {
                state.playback.duck = duck
            }
        case WSEvent.commandResult.rawValue,
             WSEvent.pong.rawValue,
             WSEvent.queueCleared.rawValue,
             WSEvent.echoFiltered.rawValue,
             WSEvent.streamStopped.rawValue,
             WSEvent.remindersDelivered.rawValue:
            break
        default:
            break
        }

        notifyEventHandlers(message)
    }

    private func handleInit(_ data: JSONValue) async {
        guard data.objectValue != nil, let payload = data.decode(InitPayload.self) else { return }
        if let rawState = data["interaction_state"]?.stringValue {
            state.interactionState = InteractionState(rawValue: rawState) ?? .idle
        }
        if let playbackValue = data["playback"], playbackValue.objectValue != nil {
            state.playback = mergePlayback(playbackValue, base: state.playback)
        }
        if data["settings"]?.objectValue != nil {
            state.settings = payload.settings
        }
        if data["animal_game"]?.objectValue != nil {
            state.animalGame = payload.animalGame
        }
        if data["working_memory"]?.objectValue != nil {
            state.workingMemory = payload.workingMemory
        }
        if let active = data["conversation_active"]?.boolValue {
            state.conversationActive = active
        }
        if state.conversationActive && !state.handsFreeWake && !state.pttHolding {
            await ensureFollowupStream()
        }
    }

    private func handleStateChanged(_ data: JSONValue) {
        guard let raw = data["state"]?.stringValue,
              let parsed = InteractionState(rawValue: raw)
        else { return }
        state.interactionState = parsed
    }

    private func handleWorkingMemory(_ data: JSONValue) {
        guard let object = data.objectValue, !object.isEmpty,
              let memory = data.decode(WorkingMemoryDTO.self)
        else { return }
        state.workingMemory = memory
    }

    private func handleMediaSuspended(_ data: JSONValue) {
        guard data.objectValue != nil else { return }
        let trackTitle = nonEmptyString(data["current_track"]?["title"])
        let title = trackTitle.map { "《\($0)》" } ?? "音乐"
        var memory = state.workingMemory
        memory.suspendedMedia = data
        state.workingMemory = memory
        toast("\(title)已暂停，可说“继续播放刚才的音乐”", 3.2)
    }

    private func handleBackgroundTask(_ data: JSONValue) {
        let rawID = data["id"]
        guard let id = rawID?.stringValue ?? rawID?.intValue.map({ String($0) }), !id.isEmpty else { return }
        var memory = state.workingMemory
        memory.backgroundTasks[id] = data
        state.workingMemory = memory
    }

    private func handleConversationState(_ data: JSONValue) async {
        guard let active = data["active"]?.boolValue else { return }
        state.conversationActive = active
        if active {
            if !state.handsFreeWake && !state.pttHolding {
                await ensureFollowupStream()
            }
            return
        }

        let reason = data["reason"]?.stringValue ?? ""
        let wakeWord = state.settings.wakeWord.isEmpty ? "白猫白猫" : state.settings.wakeWord
        if reason == "timeout" {
            toast("对话已休眠，可再次唤醒", 2.6)
        } else if reason == "dismissed" {
            state.settings.continuousConversationEnabled = false
            toast("已关闭连续对话，等待唤醒“\(wakeWord)”", 3.0)
            Task { @MainActor [weak self] in
                guard let self else { return }
                do {
                    var refreshed = try await self.api.fetchSettingsSnapshot()
                    refreshed.continuousConversationEnabled = false
                    self.state.settings = refreshed
                } catch {
                    // 保留本地已更新的设置，REST 同步失败不打断会话。
                }
            }
        }
        if !state.handsFreeWake && audio.currentMode == .stream && !state.pttHolding {
            await stopStream()
        }
    }

    private func handleWakeDetected(_ data: JSONValue) {
        let keyword: String
        if let raw = nonEmptyString(data["keyword"]) {
            keyword = raw
        } else if !state.settings.wakeWord.isEmpty {
            keyword = state.settings.wakeWord
        } else {
            keyword = "白猫白猫"
        }
        toast("✨ 已唤醒「\(keyword)」，请说话...", 2.4)
        state.wakeAnimationToken += 1
    }

    private func applySettingsUpdate(_ payload: JSONValue) {
        var settings = state.settings
        if let v = payload["role_name"]?.stringValue { settings.roleName = v }
        if let v = payload["wake_word"]?.stringValue { settings.wakeWord = v }
        if let v = payload["child_name"]?.stringValue { settings.childName = v }
        if let v = payload["child_age_months"]?.intValue { settings.childAgeMonths = v }
        if let v = payload["auto_save_utterance_clips"]?.boolValue { settings.autoSaveUtteranceClips = v }
        if let v = payload["continuous_conversation_enabled"]?.boolValue { settings.continuousConversationEnabled = v }
        if let v = payload["continuous_conversation_timeout_sec"]?.intValue { settings.continuousConversationTimeoutSec = v }
        if let v = payload["output_device_name"]?.stringValue { settings.outputDeviceName = v }
        if let v = payload["resolved_output_device"]?.stringValue { settings.resolvedOutputDevice = v }
        if let v = payload["input_device_name"]?.stringValue { settings.inputDeviceName = v }
        if let v = payload["enable_local_mic"]?.boolValue { settings.enableLocalMic = v }
        if let v = payload["local_mic_active"]?.boolValue { settings.localMicActive = v }
        if let v = payload["local_mic_name"]?.stringValue { settings.localMicName = v }
        if let v = payload["max_volume_cap"]?.doubleValue { settings.maxVolumeCap = v }
        if let v = payload["llm_base_url"]?.stringValue { settings.llmBaseUrl = v }
        if let v = payload["llm_model"]?.stringValue { settings.llmModel = v }
        if let v = payload["llm_disable_thinking"]?.boolValue { settings.llmDisableThinking = v }
        if let v = payload["llm_thinking_budget_tokens"]?.intValue { settings.llmThinkingBudgetTokens = v }
        if let v = payload["llm_timeout_sec"]?.doubleValue { settings.llmTimeoutSec = v }
        if let v = payload["tts_engine"]?.stringValue { settings.ttsEngine = v }
        if let v = payload["qwen3_tts_voice"]?.stringValue { settings.qwen3TtsVoice = v }
        if let v = payload["qwen3_tts_api_url"]?.stringValue { settings.qwen3TtsApiUrl = v }
        if let v = payload["poem_target_chars_per_sec"]?.doubleValue { settings.poemTargetCharsPerSec = v }
        if let v = payload["active_tts_engine"]?.stringValue { settings.activeTtsEngine = v }
        if let v = payload["active_tts_detail"]?.stringValue { settings.activeTtsDetail = v }
        if let v = payload["enable_bilibili_search"]?.boolValue { settings.enableBilibiliSearch = v }
        if let object = payload.objectValue {
            var rawObject = settings.raw.objectValue ?? [:]
            for (key, value) in object {
                rawObject[key] = value
            }
            settings.raw = .object(rawObject)
        }
        state.settings = settings
    }

    // MARK: - Transport / audio callbacks

    private func configureAudioCallbacks() {
        let transportRef = transport
        audio.onPCM = { data in
            transportRef.sendBinary(data)
        }
        audio.onLevel = { [weak self] level in
            Self.runOnMain {
                self?.state.audioLevel = level
            }
        }
        audio.onInterruptionBegan = { [weak self] in
            Task { @MainActor [weak self] in
                await self?.handleInterruptionBegan()
            }
        }
        audio.onInterruptionEnded = { [weak self] in
            Task { @MainActor [weak self] in
                await self?.handleInterruptionEnded()
            }
        }
    }

    private func installTransportCallbacksIfNeeded() {
        transport.onConnectionChange = { [weak self] online in
            guard let self else { return }
            Self.runOnMain {
                self.applyConnectionState(online: online)
                Task { @MainActor in
                    await self.processConnectionChange(online: online)
                }
            }
        }
    }

    private func startEventPumpIfNeeded() {
        guard eventTask == nil else { return }
        let transportRef = transport
        eventTask = Task { @MainActor [weak self] in
            for await message in transportRef.events {
                guard let self else { break }
                await self.handle(message)
            }
        }
    }

    private func applyConnectionState(online: Bool) {
        if online {
            connectionEpoch += 1
        }
        state.wsOnline = online
        state.connectionState = online ? .connected : .disconnected
    }

    /// 处理连接态变化（真实回调与测试均走此处）。
    func handleConnectionChange(_ online: Bool) async {
        applyConnectionState(online: online)
        await processConnectionChange(online: online)
    }

    private func processConnectionChange(online: Bool) async {
        if !online {
            state.conversationActive = false
            if !state.handsFreeWake && audio.currentMode == .stream && !state.pttHolding {
                await stopStream()
            }
            return
        }
        if !state.handsFreeWake {
            guard handsFreeRetryPending, !state.pttHolding, !state.isDockActive else { return }
            state.handsFreeWake = true
        }
        if audio.isActive && audio.currentMode == .stream {
            sendStreamModeStartIfConnected()
            state.streamModeActive = true
            if streamStartOwner != nil {
                state.streamStarting = false
                streamStartOwner = nil
            }
            return
        }
        if !state.pttHolding && !state.isDockActive {
            await startDefaultHandsFree()
        }
    }

    private func handleInterruptionBegan() async {
        _ = bumpGeneration()
        let wasStream = state.streamModeActive || audio.currentMode == .stream
        state.conversationActive = false
        if audio.isActive || audio.currentMode != nil {
            await stopCaptureIfNeeded()
        }
        if wasStream {
            sendStreamModeStop()
        }
    }

    private func handleInterruptionEnded() async {
        guard state.handsFreeWake, !isInBackground else { return }
        guard !state.pttHolding, !state.streamStarting else { return }
        if audio.isActive && audio.currentMode == .stream { return }
        let generation = bumpGeneration()
        _ = await startStreamFlow(
            generation: generation,
            fallbackMessage: "无法恢复免提监听",
            duration: 3.6,
            resetConversationOnFailure: false
        )
    }

    // MARK: - Helpers

    private func bumpGeneration() -> Int {
        captureGeneration += 1
        return captureGeneration
    }

    @discardableResult
    private func startStreamFlow(
        generation: Int,
        fallbackMessage: String,
        duration: TimeInterval,
        resetConversationOnFailure: Bool
    ) async -> Bool {
        state.streamStarting = true
        streamStartOwner = generation
        let epochAtStart = connectionEpoch
        let sequenceAtStart = streamStartCommandSequence
        let sentAtStart = sendStreamModeStartIfConnected()
        do {
            try await audio.start(mode: .stream)
            guard generation == captureGeneration else {
                if streamStartOwner == generation {
                    state.streamStarting = false
                    streamStartOwner = nil
                }
                return false
            }
            if (!sentAtStart || connectionEpoch != epochAtStart)
                && streamStartCommandSequence == sequenceAtStart {
                sendStreamModeStartIfConnected()
            }
            state.handsFreeWake = true
            handsFreeRetryPending = false
            state.streamModeActive = true
            if streamStartOwner == generation {
                state.streamStarting = false
                streamStartOwner = nil
            }
            return true
        } catch {
            if generation == captureGeneration {
                if resetConversationOnFailure {
                    state.conversationActive = false
                }
                state.handsFreeWake = false
                handsFreeRetryPending = !resetConversationOnFailure
                toast(message(for: error, fallback: fallbackMessage), duration)
            }
            if streamStartOwner == generation {
                state.streamStarting = false
                streamStartOwner = nil
            }
            return false
        }
    }

    /// 仅在传输已连接时发送 stream_mode_start；未连接时由连接上线后补发。
    @discardableResult
    private func sendStreamModeStartIfConnected() -> Bool {
        guard transport.connectionState == .connected else { return false }
        transport.sendJSON(.streamModeStart)
        streamStartCommandSequence += 1
        return true
    }

    private func sendStreamModeStop() {
        transport.sendJSON(.streamModeStop)
        state.streamModeActive = false
    }

    @discardableResult
    private func stopCaptureIfNeeded() async -> CaptureMode? {
        let mode = audio.currentMode
        guard audio.isActive || mode != nil else {
            state.audioLevel = 0
            return nil
        }
        await audio.stop()
        state.audioLevel = 0
        return mode
    }

    private func stopStream() async {
        let mode = await stopCaptureIfNeeded()
        if mode == .stream || state.streamModeActive {
            sendStreamModeStop()
        }
        state.streamModeActive = false
    }

    private func mergePlayback(_ payload: JSONValue, base: PlaybackSnapshot) -> PlaybackSnapshot {
        guard payload.objectValue != nil else { return base }
        var snapshot = base
        if let v = payload["status"]?.stringValue { snapshot.status = v }
        if let v = payload["mode"]?.stringValue { snapshot.mode = v }
        if let trackValue = payload["current_track"] {
            if trackValue.isNull {
                snapshot.currentTrack = nil
            } else if let track = trackValue.decode(TrackDTO.self) {
                snapshot.currentTrack = track
            }
        }
        if let v = payload["queue_length"]?.intValue { snapshot.queueLength = v }
        if let v = payload["queue_index"]?.intValue { snapshot.queueIndex = v }
        if let v = payload["repeat_mode"]?.stringValue { snapshot.repeatMode = v }
        if let v = payload["position_sec"]?.doubleValue { snapshot.positionSec = v }
        if let v = payload["duration_sec"]?.doubleValue { snapshot.durationSec = v }
        if let v = payload["volume"]?.doubleValue { snapshot.volume = v }
        if let v = payload["max_volume_cap"]?.doubleValue { snapshot.maxVolumeCap = v }
        if let v = payload["output_device"]?.stringValue { snapshot.outputDevice = v }
        if let duckValue = payload["duck"] {
            if duckValue.isNull {
                snapshot.duck = nil
            } else if let v = duckValue.doubleValue {
                snapshot.duck = v
            }
        }
        return snapshot
    }

    private func notifyEventHandlers(_ message: WSMessage) {
        let handlers = Array(eventHandlers.values)
        for handler in handlers {
            handler(message, state)
        }
    }

    private func nonEmptyString(_ value: JSONValue?) -> String? {
        guard let text = value?.stringValue, !text.isEmpty else { return nil }
        return text
    }

    private func message(for error: Error, fallback: String) -> String {
        if let localized = error as? LocalizedError,
           let description = localized.errorDescription,
           !description.isEmpty {
            return description
        }
        if type(of: error) == NSError.self {
            let description = (error as NSError).localizedDescription
            if !description.isEmpty {
                return description
            }
        }
        return fallback
    }

    private nonisolated static func runOnMain(_ work: @escaping @MainActor () -> Void) {
        if Thread.isMainThread {
            MainActor.assumeIsolated {
                work()
            }
        } else {
            Task { @MainActor in
                work()
            }
        }
    }
}
