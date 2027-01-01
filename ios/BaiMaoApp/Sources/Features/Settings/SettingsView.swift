import SwiftUI
import BaiMaoCore

/// 设置页：服务器连接、本地引擎状态、分组自动保存设置、高级设置 Sheet 与纯黑底座入口。
struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @State private var store = SettingsStore()
    @State private var showingAdvanced = false
    @State private var drafts = SettingsDrafts()
    @FocusState private var focusedField: SettingsTextField?
    @State private var debounceTasks: [SettingsTextField: Task<Void, Never>] = [:]
    @State private var lastSubmitted: [SettingsTextField: String] = [:]
    @State private var volumeCapPercent: Double = Double(SettingsLogic.defaultVolumeCapPercent)
    @State private var isDraggingVolumeCap = false
    @State private var handlerID: UUID?

    var body: some View {
        let settings = store.settings ?? SettingsDTO()
        let health = store.health ?? HealthResponse()
        ScrollView {
            VStack(spacing: 12) {
                serverCard
                statusCard(health: health, settings: settings)
                continuousCard(settings: settings)
                answerCard(settings: settings)
                wakeCard
                soundCard(settings: settings)
                contentCard(settings: settings)
                dockCard(settings: settings)
            }
            .padding(.horizontal, 14)
            .padding(.top, 12)
            .padding(.bottom, 24)
        }
        .background(Theme.background.ignoresSafeArea())
        .sheet(isPresented: $showingAdvanced) {
            SettingsAdvancedSheet(store: store)
        }
        .task {
            store.attach(model: model)
            store.serverAddressText = model.serverConfig.currentDisplayString
            drafts.sync(from: store.settings, focused: nil)
            resetTextBaselines()
            volumeCapPercent = Double(SettingsLogic.volumeCapPercent(fromSettings: store.settings ?? SettingsDTO()))
            await store.refresh()
            guard !Task.isCancelled else { return }
            drafts.sync(from: store.settings, focused: focusedField)
            updateTextBaselinesFromStore()
            if !isDraggingVolumeCap {
                volumeCapPercent = Double(SettingsLogic.volumeCapPercent(fromSettings: store.settings ?? SettingsDTO()))
            }
        }
        .onAppear {
            registerHandler()
        }
        .onDisappear {
            unregisterHandler()
            flushPendingEdits()
        }
        .onChange(of: store.settings) { _, newValue in
            drafts.sync(from: newValue, focused: focusedField)
            updateTextBaselinesFromStore()
            if !isDraggingVolumeCap {
                volumeCapPercent = Double(SettingsLogic.volumeCapPercent(fromSettings: newValue ?? SettingsDTO()))
            }
        }
        .onChange(of: drafts) { oldValue, newValue in
            handleDraftsChange(from: oldValue, to: newValue)
        }
        .onChange(of: focusedField) { oldValue, newValue in
            handleFocusChange(from: oldValue, to: newValue)
        }
    }

    // MARK: - Server connection card

    private var serverCard: some View {
        SettingsCard {
            SettingsCardTitle(title: SettingsLogic.serverCardTitle)
            SettingsFieldContainer(title: SettingsLogic.serverAddressFieldTitle) {
                TextField(
                    SettingsLogic.serverAddressPlaceholder,
                    text: Binding(
                        get: { store.serverAddressText },
                        set: { store.serverAddressText = $0 }
                    )
                )
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .settingsInputStyle()
            }
            SettingsPrimaryButton(
                title: SettingsLogic.serverApplyButtonTitle,
                isDisabled: store.isApplyingServer
            ) {
                Task { await store.applyServerAddress(model: model) }
            }
            if let info = SettingsLogic.serverInfoText(
                version: store.health?.version,
                lanIp: store.health?.lanIp
            ) {
                Text(info)
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.inkMuted)
            }
            HStack(spacing: 6) {
                Circle()
                    .fill(model.session.state.wsOnline ? Theme.sage : Theme.inkMuted.opacity(0.45))
                    .frame(width: 8, height: 8)
                Text(SettingsLogic.wsStatusText(online: model.session.state.wsOnline))
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.inkMuted)
            }
            Text(SettingsLogic.serverDescription)
                .font(.system(size: 12))
                .foregroundStyle(Theme.inkMuted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: - Engine status card

    private func statusCard(health: HealthResponse, settings: SettingsDTO) -> some View {
        let llm = SettingsLogic.llmStatus(health: health, settings: settings)
        let wake = SettingsLogic.wakeVadStatus(health: health)
        let asr = SettingsLogic.asrStatus(health: health)
        let tts = SettingsLogic.ttsStatus(health: health, settings: settings)
        return SettingsCard {
            HStack(alignment: .center, spacing: 8) {
                SettingsCardTitle(title: SettingsLogic.statusCardTitle)
                Spacer(minLength: 4)
                SettingsSmallButton(
                    title: SettingsLogic.refreshButtonTitle,
                    isDisabled: store.isLoading
                ) {
                    Task { await store.refreshStatus() }
                }
                SettingsSmallButton(title: SettingsLogic.editButtonTitle, isPrimary: true) {
                    showingAdvanced = true
                }
            }
            SettingsStatusRow(dot: llm.dot, label: SettingsLogic.llmRowTitle, value: llm.value, detail: llm.detail)
            SettingsStatusRow(dot: wake.dot, label: SettingsLogic.wakeVadRowTitle, value: wake.value)
            SettingsStatusRow(dot: asr.dot, label: SettingsLogic.asrRowTitle, value: asr.value)
            SettingsStatusRow(dot: tts.dot, label: SettingsLogic.ttsRowTitle, value: tts.value)
        }
    }

    // MARK: - Continuous conversation card

    private func continuousCard(settings: SettingsDTO) -> some View {
        let current = store.settings ?? settings
        let timeoutOptions = SettingsLogic.timeoutOptions(current: current.continuousConversationTimeoutSec)
        return SettingsCard {
            SettingsCardTitle(title: SettingsLogic.continuousSectionTitle)
            SettingsToggleRow(
                title: SettingsLogic.continuousEnabledTitle,
                description: SettingsLogic.continuousEnabledDescription,
                isOn: Binding(
                    get: { (store.settings ?? current).continuousConversationEnabled },
                    set: { newValue in
                        Task { await store.setContinuousConversationEnabled(newValue) }
                    }
                ),
                isDisabled: store.isPending("continuous_conversation_enabled")
            )
            SettingsSelectRow(
                title: SettingsLogic.continuousTimeoutTitle,
                description: SettingsLogic.continuousTimeoutDescription,
                options: timeoutOptions,
                selection: Binding(
                    get: { (store.settings ?? current).continuousConversationTimeoutSec },
                    set: { newValue in
                        Task { await store.setContinuousTimeout(newValue) }
                    }
                ),
                isDisabled: !current.continuousConversationEnabled
                    || store.isPending("continuous_conversation_timeout_sec")
            )
        }
    }

    // MARK: - Answer style card

    private func answerCard(settings: SettingsDTO) -> some View {
        let current = store.settings ?? settings
        let deepThinkingEnabled = !current.llmDisableThinking
        let budgetOptions = SettingsLogic.thinkingBudgetOptions(current: current.llmThinkingBudgetTokens)
        return SettingsCard {
            SettingsCardTitle(title: SettingsLogic.answerSectionTitle)
            SettingsToggleRow(
                title: SettingsLogic.deepThinkingTitle,
                description: SettingsLogic.deepThinkingDescription,
                isOn: Binding(
                    get: { !(store.settings ?? current).llmDisableThinking },
                    set: { newValue in
                        Task { await store.setDeepThinkingEnabled(newValue) }
                    }
                ),
                isDisabled: store.isPending("llm_disable_thinking")
            )
            SettingsSelectRow(
                title: SettingsLogic.thinkingBudgetTitle,
                description: SettingsLogic.thinkingBudgetDescription,
                options: budgetOptions,
                selection: Binding(
                    get: { (store.settings ?? current).llmThinkingBudgetTokens },
                    set: { newValue in
                        Task { await store.setThinkingBudget(newValue) }
                    }
                ),
                isDisabled: !deepThinkingEnabled || store.isPending("llm_thinking_budget_tokens")
            )
        }
    }

    // MARK: - Wake word & names card

    private var wakeCard: some View {
        SettingsCard {
            SettingsCardTitle(title: SettingsLogic.wakeSectionTitle)
            SettingsFieldContainer(title: SettingsLogic.roleNameTitle) {
                TextField("", text: $drafts.roleName)
                    .settingsInputStyle()
                    .focused($focusedField, equals: .roleName)
                    .onSubmit { commitOnSubmit(.roleName) }
            }
            SettingsFieldContainer(title: SettingsLogic.wakeWordTitle) {
                TextField("", text: $drafts.wakeWord)
                    .settingsInputStyle()
                    .focused($focusedField, equals: .wakeWord)
                    .onSubmit { commitOnSubmit(.wakeWord) }
            }
            HStack(alignment: .top, spacing: 12) {
                SettingsFieldContainer(title: SettingsLogic.childNameTitle) {
                    TextField("", text: $drafts.childName)
                        .settingsInputStyle()
                        .focused($focusedField, equals: .childName)
                        .onSubmit { commitOnSubmit(.childName) }
                }
                SettingsFieldContainer(title: SettingsLogic.childAgeTitle) {
                    TextField("", text: $drafts.childAge)
                        .keyboardType(.numberPad)
                        .settingsInputStyle()
                        .focused($focusedField, equals: .childAge)
                        .onSubmit { commitOnSubmit(.childAge) }
                }
                .frame(width: 100)
            }
        }
    }

    // MARK: - Sound & hearing protection card

    private func soundCard(settings: SettingsDTO) -> some View {
        let current = store.settings ?? settings
        let deviceResult = SettingsLogic.outputOptions(
            devices: store.devices ?? AudioDevicesResponse(),
            settings: current
        )
        let poemPaceOptions = SettingsLogic.poemPaceOptions(current: current.poemTargetCharsPerSec)
        let capPercent = Int(volumeCapPercent.rounded())
        return SettingsCard {
            SettingsCardTitle(title: SettingsLogic.soundSectionTitle)

            VStack(alignment: .leading, spacing: 6) {
                Text(SettingsLogic.outputDeviceTitle)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(Theme.ink)
                Picker(
                    "",
                    selection: Binding(
                        get: {
                            let result = SettingsLogic.outputOptions(
                                devices: store.devices ?? AudioDevicesResponse(),
                                settings: store.settings ?? current
                            )
                            return result.options.first(where: { $0.isSelected })?.value ?? ""
                        },
                        set: { newValue in
                            Task { await store.setOutputDevice(newValue) }
                        }
                    )
                ) {
                    ForEach(deviceResult.options) { option in
                        Text(option.label).tag(option.value)
                    }
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .tint(Theme.ink)
                .frame(maxWidth: .infinity, alignment: .leading)
                .disabled(store.isPending("output_device_name"))
                .opacity(store.isPending("output_device_name") ? 0.5 : 1)
            }

            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(SettingsLogic.volumeCapTitle)
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(Theme.ink)
                    Text("\(capPercent)%")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(Theme.accentStrong)
                }
                Text(SettingsLogic.volumeCapDescription)
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.inkMuted)
                Slider(
                    value: $volumeCapPercent,
                    in: 20...100,
                    step: 1,
                    onEditingChanged: { editing in
                        handleVolumeCapEditingChanged(editing)
                    }
                )
                .tint(Theme.accent)
            }

            SettingsSelectRow(
                title: SettingsLogic.poemPaceTitle,
                description: SettingsLogic.poemPaceDescription,
                options: poemPaceOptions,
                selection: Binding(
                    get: {
                        let value = (store.settings ?? current).poemTargetCharsPerSec
                        let options = SettingsLogic.poemPaceOptions(current: value)
                        return options.first(where: { abs($0.value - value) < 0.005 })?.value ?? SettingsLogic.defaultPoemPace
                    },
                    set: { newValue in
                        Task { await store.setPoemPace(newValue) }
                    }
                ),
                isDisabled: store.isPending("poem_target_chars_per_sec")
            )

            SettingsToggleRow(
                title: SettingsLogic.localMicTitle,
                description: SettingsLogic.localMicDescription,
                isOn: Binding(
                    get: { (store.settings ?? current).enableLocalMic },
                    set: { newValue in
                        Task { await store.setEnableLocalMic(newValue) }
                    }
                ),
                isDisabled: store.isPending("enable_local_mic")
            )

            SettingsFieldContainer(title: SettingsLogic.localMicKeywordTitle) {
                TextField(SettingsLogic.localMicKeywordPlaceholder, text: $drafts.inputDeviceName)
                    .settingsInputStyle()
                    .focused($focusedField, equals: .inputDeviceName)
                    .onSubmit { commitOnSubmit(.inputDeviceName) }
            }
        }
    }

    // MARK: - Content & records card

    private func contentCard(settings: SettingsDTO) -> some View {
        let current = store.settings ?? settings
        return SettingsCard {
            SettingsCardTitle(title: SettingsLogic.contentSectionTitle)
            SettingsToggleRow(
                title: SettingsLogic.autoSaveClipsTitle,
                description: SettingsLogic.autoSaveClipsDescription,
                isOn: Binding(
                    get: { (store.settings ?? current).autoSaveUtteranceClips },
                    set: { newValue in
                        Task { await store.setAutoSaveUtteranceClips(newValue) }
                    }
                ),
                isDisabled: store.isPending("auto_save_utterance_clips")
            )
            SettingsToggleRow(
                title: SettingsLogic.bilibiliTitle,
                description: SettingsLogic.bilibiliDescription,
                isOn: Binding(
                    get: { (store.settings ?? current).enableBilibiliSearch },
                    set: { newValue in
                        Task { await store.setEnableBilibiliSearch(newValue) }
                    }
                ),
                isDisabled: store.isPending("enable_bilibili_search")
            )
        }
    }

    // MARK: - Dock entry card

    private func dockCard(settings: SettingsDTO) -> some View {
        SettingsCard {
            SettingsCardTitle(title: SettingsLogic.dockSectionTitle)
            Text(SettingsLogic.dockDescription(wakeWord: settings.wakeWord))
                .font(.system(size: 13))
                .foregroundStyle(Theme.inkMuted)
                .fixedSize(horizontal: false, vertical: true)
            SettingsPrimaryButton(
                title: SettingsLogic.dockButtonTitle,
                isDisabled: store.isEnteringDock
            ) {
                Task { await store.enterDock(model: model) }
            }
        }
    }

    // MARK: - Text editing

    private func handleDraftsChange(from oldValue: SettingsDrafts, to newValue: SettingsDrafts) {
        if oldValue.roleName != newValue.roleName { scheduleCommit(for: .roleName) }
        if oldValue.wakeWord != newValue.wakeWord { scheduleCommit(for: .wakeWord) }
        if oldValue.childName != newValue.childName { scheduleCommit(for: .childName) }
        if oldValue.childAge != newValue.childAge { scheduleCommit(for: .childAge) }
        if oldValue.inputDeviceName != newValue.inputDeviceName { scheduleCommit(for: .inputDeviceName) }
    }

    private func scheduleCommit(for field: SettingsTextField) {
        debounceTasks[field]?.cancel()
        debounceTasks[field] = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 480_000_000)
            guard !Task.isCancelled else { return }
            await commit(field)
        }
    }

    private func commitOnSubmit(_ field: SettingsTextField) {
        debounceTasks[field]?.cancel()
        debounceTasks[field] = nil
        Task { @MainActor in
            await commit(field)
        }
    }

    private func commit(_ field: SettingsTextField) async {
        debounceTasks[field]?.cancel()
        debounceTasks[field] = nil
        let value = draftValue(for: field)
        let baseline = lastSubmitted[field] ?? serverValueString(for: field)
        guard value != baseline else { return }
        lastSubmitted[field] = value
        let ok: Bool
        switch field {
        case .roleName:
            ok = await store.commitRoleName(value)
        case .wakeWord:
            ok = await store.commitWakeWord(value)
        case .childName:
            ok = await store.commitChildName(value)
        case .childAge:
            ok = await store.commitChildAge(value)
        case .inputDeviceName:
            ok = await store.commitInputDeviceName(value)
        }
        guard !ok else { return }
        let restored = serverValueString(for: field)
        setDraft(restored, for: field)
        lastSubmitted[field] = restored
    }

    private func handleFocusChange(from oldValue: SettingsTextField?, to newValue: SettingsTextField?) {
        if let oldValue {
            store.endEditing(oldValue.key)
            debounceTasks[oldValue]?.cancel()
            debounceTasks[oldValue] = nil
            Task { @MainActor in
                await commit(oldValue)
                if focusedField != oldValue {
                    syncSingleFieldFromStore(oldValue)
                }
            }
        }
        if let newValue {
            store.beginEditing(newValue.key)
        }
    }

    private func flushPendingEdits() {
        for task in debounceTasks.values { task.cancel() }
        debounceTasks.removeAll()
        store.endAllEditing()
        var pending: [(SettingsTextField, String)] = []
        for field in SettingsTextField.allCases {
            let value = draftValue(for: field)
            let baseline = lastSubmitted[field] ?? serverValueString(for: field)
            if value != baseline {
                pending.append((field, value))
                lastSubmitted[field] = value
            }
        }
        focusedField = nil
        for (field, value) in pending {
            let settingsStore = store
            switch field {
            case .roleName:
                Task { _ = await settingsStore.commitRoleName(value) }
            case .wakeWord:
                Task { _ = await settingsStore.commitWakeWord(value) }
            case .childName:
                Task { _ = await settingsStore.commitChildName(value) }
            case .childAge:
                Task { _ = await settingsStore.commitChildAge(value) }
            case .inputDeviceName:
                Task { _ = await settingsStore.commitInputDeviceName(value) }
            }
        }
    }

    private func resetTextBaselines() {
        for field in SettingsTextField.allCases {
            lastSubmitted[field] = draftValue(for: field)
        }
    }

    private func updateTextBaselinesFromStore() {
        for field in SettingsTextField.allCases where focusedField != field {
            lastSubmitted[field] = serverValueString(for: field)
        }
    }

    private func syncSingleFieldFromStore(_ field: SettingsTextField) {
        let value = serverValueString(for: field)
        setDraft(value, for: field)
        lastSubmitted[field] = value
    }

    private func draftValue(for field: SettingsTextField) -> String {
        switch field {
        case .roleName: return drafts.roleName
        case .wakeWord: return drafts.wakeWord
        case .childName: return drafts.childName
        case .childAge: return drafts.childAge
        case .inputDeviceName: return drafts.inputDeviceName
        }
    }

    private func setDraft(_ value: String, for field: SettingsTextField) {
        var copy = drafts
        switch field {
        case .roleName: copy.roleName = value
        case .wakeWord: copy.wakeWord = value
        case .childName: copy.childName = value
        case .childAge: copy.childAge = value
        case .inputDeviceName: copy.inputDeviceName = value
        }
        drafts = copy
    }

    private func serverValueString(for field: SettingsTextField) -> String {
        let settings = store.settings ?? SettingsDTO()
        switch field {
        case .roleName: return settings.roleName
        case .wakeWord: return settings.wakeWord
        case .childName: return settings.childName
        case .childAge: return String(settings.childAgeMonths)
        case .inputDeviceName: return settings.inputDeviceName
        }
    }

    // MARK: - Volume cap editing

    private func handleVolumeCapEditingChanged(_ editing: Bool) {
        if editing {
            isDraggingVolumeCap = true
            store.beginEditing("max_volume_cap")
            return
        }
        isDraggingVolumeCap = false
        store.endEditing("max_volume_cap")
        let percent = Int(volumeCapPercent.rounded())
        Task { @MainActor in
            let ok = await store.setVolumeCapPercent(percent)
            if !ok {
                volumeCapPercent = Double(
                    SettingsLogic.volumeCapPercent(fromSettings: store.settings ?? SettingsDTO())
                )
            }
        }
    }

    // MARK: - Session events

    private func registerHandler() {
        guard handlerID == nil else { return }
        let settingsStore = store
        handlerID = model.session.addEventHandler { message, _ in
            settingsStore.handleEvent(message)
        }
    }

    private func unregisterHandler() {
        if let handlerID {
            model.session.removeEventHandler(handlerID)
            self.handlerID = nil
        }
    }
}

// MARK: - Text field enum & drafts

private enum SettingsTextField: Hashable, CaseIterable {
    case roleName
    case wakeWord
    case childName
    case childAge
    case inputDeviceName

    var key: String {
        switch self {
        case .roleName: return "role_name"
        case .wakeWord: return "wake_word"
        case .childName: return "child_name"
        case .childAge: return "child_age_months"
        case .inputDeviceName: return "input_device_name"
        }
    }
}

/// 设置页文本字段本地编辑态；失焦/提交/防抖后经 SettingsStore 自动保存，失败回滚。
private struct SettingsDrafts: Equatable {
    var roleName = ""
    var wakeWord = ""
    var childName = ""
    var childAge = ""
    var inputDeviceName = ""

    mutating func sync(from settings: SettingsDTO?, focused: SettingsTextField?) {
        guard let settings else { return }
        if focused != .roleName { roleName = settings.roleName }
        if focused != .wakeWord { wakeWord = settings.wakeWord }
        if focused != .childName { childName = settings.childName }
        if focused != .childAge { childAge = String(settings.childAgeMonths) }
        if focused != .inputDeviceName { inputDeviceName = settings.inputDeviceName }
    }
}
