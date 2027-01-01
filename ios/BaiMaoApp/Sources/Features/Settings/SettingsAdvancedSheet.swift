import SwiftUI
import BaiMaoCore

/// 高级设置 Sheet：LLM 地址/模型、TTS 引擎、条件显示的 Qwen3 API 地址/音色、试听、测试连接与完成。
struct SettingsAdvancedSheet: View {
    @Environment(\.dismiss) private var dismiss
    let store: SettingsStore
    @State private var drafts = AdvancedDrafts()
    @FocusState private var focusedField: AdvancedTextField?
    @State private var debounceTasks: [AdvancedTextField: Task<Void, Never>] = [:]
    @State private var lastSubmitted: [AdvancedTextField: String] = [:]

    var body: some View {
        let settings = store.settings ?? SettingsDTO()
        let engine = SettingsLogic.resolvedTTSEngine(settings.ttsEngine)
        return VStack(spacing: 0) {
            header
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    SettingsFieldContainer(title: SettingsLogic.llmBaseUrlTitle) {
                        TextField(SettingsLogic.llmBaseUrlPlaceholder, text: $drafts.llmBaseUrl)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .settingsInputStyle()
                            .focused($focusedField, equals: .llmBaseUrl)
                            .onSubmit { commitOnSubmit(.llmBaseUrl) }
                    }

                    SettingsFieldContainer(
                        title: SettingsLogic.llmModelTitle,
                        hint: SettingsLogic.llmModelHint
                    ) {
                        TextField(SettingsLogic.llmModelPlaceholder, text: $drafts.llmModel)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .settingsInputStyle()
                            .focused($focusedField, equals: .llmModel)
                            .onSubmit { commitOnSubmit(.llmModel) }
                    }

                    SettingsFieldContainer(title: SettingsLogic.ttsEngineTitle) {
                        Picker(
                            "",
                            selection: Binding(
                                get: {
                                    SettingsLogic.resolvedTTSEngine(
                                        (store.settings ?? settings).ttsEngine
                                    )
                                },
                                set: { newValue in
                                    Task { await store.setTTSEngine(newValue) }
                                }
                            )
                        ) {
                            ForEach(SettingsLogic.ttsEngineOptions) { option in
                                Text(option.label).tag(option.value)
                            }
                        }
                        .labelsHidden()
                        .pickerStyle(.menu)
                        .tint(Theme.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .disabled(store.isPending("tts_engine"))
                        .opacity(store.isPending("tts_engine") ? 0.5 : 1)
                    }

                    if SettingsLogic.showQwen3APIURL(ttsEngine: engine) {
                        SettingsFieldContainer(
                            title: SettingsLogic.qwen3ApiUrlTitle,
                            hint: SettingsLogic.qwen3ApiUrlHint
                        ) {
                            TextField(SettingsLogic.qwen3ApiUrlPlaceholder, text: $drafts.qwen3ApiUrl)
                                .keyboardType(.URL)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .settingsInputStyle()
                                .focused($focusedField, equals: .qwen3ApiUrl)
                                .onSubmit { commitOnSubmit(.qwen3ApiUrl) }
                        }
                    }

                    if SettingsLogic.showQwen3Voice(ttsEngine: engine) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(SettingsLogic.qwen3VoiceTitle)
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(Theme.ink)
                            HStack(spacing: 10) {
                                Picker(
                                    "",
                                    selection: Binding(
                                        get: {
                                            SettingsLogic.resolvedQwen3Voice(
                                                (store.settings ?? settings).qwen3TtsVoice
                                            )
                                        },
                                        set: { newValue in
                                            Task { await store.setQwen3Voice(newValue) }
                                        }
                                    )
                                ) {
                                    ForEach(SettingsLogic.qwen3VoiceOptions) { option in
                                        Text(option.label).tag(option.value)
                                    }
                                }
                                .labelsHidden()
                                .pickerStyle(.menu)
                                .tint(Theme.ink)
                                .disabled(store.isPending("qwen3_tts_voice"))
                                .opacity(store.isPending("qwen3_tts_voice") ? 0.5 : 1)
                                Spacer(minLength: 0)
                                SettingsSmallButton(
                                    title: store.isTestingTTS
                                        ? SettingsLogic.auditioningButtonTitle
                                        : SettingsLogic.auditionButtonTitle,
                                    isDisabled: store.isTestingTTS
                                ) {
                                    Task { await store.runTestTTS() }
                                }
                            }
                        }
                    }
                }
                .padding(.horizontal, 16)
                .padding(.top, 8)
                .padding(.bottom, 20)
            }
            footer
        }
        .background(Theme.background.ignoresSafeArea())
        .task {
            drafts.sync(from: store.settings, focused: nil)
            resetTextBaselines()
        }
        .onChange(of: store.settings) { _, newValue in
            drafts.sync(from: newValue, focused: focusedField)
            updateTextBaselinesFromStore()
        }
        .onChange(of: drafts) { oldValue, newValue in
            handleDraftsChange(from: oldValue, to: newValue)
        }
        .onChange(of: focusedField) { oldValue, newValue in
            handleFocusChange(from: oldValue, to: newValue)
        }
        .onDisappear {
            flushPendingEdits()
        }
    }

    // MARK: - Header & footer

    private var header: some View {
        HStack(alignment: .center) {
            Text(SettingsLogic.advancedSheetTitle)
                .font(.system(size: 17, weight: .bold))
                .foregroundStyle(Theme.ink)
            Spacer()
            Button {
                dismiss()
            } label: {
                Text(SettingsLogic.advancedCloseButtonTitle)
                    .font(.system(size: 20, weight: .medium))
                    .foregroundStyle(Theme.inkMuted)
                    .frame(width: 36, height: 36)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭")
        }
        .padding(.horizontal, 16)
        .padding(.top, 14)
        .padding(.bottom, 6)
    }

    private var footer: some View {
        HStack(spacing: 12) {
            Button {
                Task { await store.runTestLLM() }
            } label: {
                Text(
                    store.isTestingLLM
                        ? SettingsLogic.testingButtonTitle
                        : SettingsLogic.testConnectionButtonTitle
                )
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.ink)
                .frame(maxWidth: .infinity, minHeight: 44)
                .background(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(Theme.surfaceSoft)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .stroke(Theme.border, lineWidth: 1)
                )
                .opacity(store.isTestingLLM ? 0.55 : 1)
            }
            .buttonStyle(.plain)
            .disabled(store.isTestingLLM)

            SettingsPrimaryButton(title: SettingsLogic.doneButtonTitle) {
                dismiss()
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .background(Theme.surface.opacity(0.96))
        .overlay(alignment: .top) {
            Rectangle()
                .fill(Theme.border)
                .frame(height: 1)
        }
    }

    // MARK: - Text editing

    private func handleDraftsChange(from oldValue: AdvancedDrafts, to newValue: AdvancedDrafts) {
        if oldValue.llmBaseUrl != newValue.llmBaseUrl { scheduleCommit(for: .llmBaseUrl) }
        if oldValue.llmModel != newValue.llmModel { scheduleCommit(for: .llmModel) }
        if oldValue.qwen3ApiUrl != newValue.qwen3ApiUrl { scheduleCommit(for: .qwen3ApiUrl) }
    }

    private func scheduleCommit(for field: AdvancedTextField) {
        debounceTasks[field]?.cancel()
        debounceTasks[field] = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 480_000_000)
            guard !Task.isCancelled else { return }
            await commit(field)
        }
    }

    private func commitOnSubmit(_ field: AdvancedTextField) {
        debounceTasks[field]?.cancel()
        debounceTasks[field] = nil
        Task { @MainActor in
            await commit(field)
        }
    }

    private func commit(_ field: AdvancedTextField) async {
        debounceTasks[field]?.cancel()
        debounceTasks[field] = nil
        let value = draftValue(for: field)
        let baseline = lastSubmitted[field] ?? serverValueString(for: field)
        guard value != baseline else { return }
        lastSubmitted[field] = value
        let ok: Bool
        switch field {
        case .llmBaseUrl:
            ok = await store.commitLLMBaseUrl(value)
        case .llmModel:
            ok = await store.commitLLMModel(value)
        case .qwen3ApiUrl:
            ok = await store.commitQwen3APIUrl(value)
        }
        guard !ok else { return }
        let restored = serverValueString(for: field)
        setDraft(restored, for: field)
        lastSubmitted[field] = restored
    }

    private func handleFocusChange(from oldValue: AdvancedTextField?, to newValue: AdvancedTextField?) {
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
        var pending: [(AdvancedTextField, String)] = []
        for field in AdvancedTextField.allCases {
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
            case .llmBaseUrl:
                Task { _ = await settingsStore.commitLLMBaseUrl(value) }
            case .llmModel:
                Task { _ = await settingsStore.commitLLMModel(value) }
            case .qwen3ApiUrl:
                Task { _ = await settingsStore.commitQwen3APIUrl(value) }
            }
        }
    }

    private func resetTextBaselines() {
        for field in AdvancedTextField.allCases {
            lastSubmitted[field] = draftValue(for: field)
        }
    }

    private func updateTextBaselinesFromStore() {
        for field in AdvancedTextField.allCases where focusedField != field {
            lastSubmitted[field] = serverValueString(for: field)
        }
    }

    private func syncSingleFieldFromStore(_ field: AdvancedTextField) {
        let value = serverValueString(for: field)
        setDraft(value, for: field)
        lastSubmitted[field] = value
    }

    private func draftValue(for field: AdvancedTextField) -> String {
        switch field {
        case .llmBaseUrl: return drafts.llmBaseUrl
        case .llmModel: return drafts.llmModel
        case .qwen3ApiUrl: return drafts.qwen3ApiUrl
        }
    }

    private func setDraft(_ value: String, for field: AdvancedTextField) {
        var copy = drafts
        switch field {
        case .llmBaseUrl: copy.llmBaseUrl = value
        case .llmModel: copy.llmModel = value
        case .qwen3ApiUrl: copy.qwen3ApiUrl = value
        }
        drafts = copy
    }

    private func serverValueString(for field: AdvancedTextField) -> String {
        let settings = store.settings ?? SettingsDTO()
        switch field {
        case .llmBaseUrl: return settings.llmBaseUrl
        case .llmModel: return settings.llmModel
        case .qwen3ApiUrl: return settings.qwen3TtsApiUrl
        }
    }
}

// MARK: - Advanced text fields & drafts

private enum AdvancedTextField: Hashable, CaseIterable {
    case llmBaseUrl
    case llmModel
    case qwen3ApiUrl

    var key: String {
        switch self {
        case .llmBaseUrl: return "llm_base_url"
        case .llmModel: return "llm_model"
        case .qwen3ApiUrl: return "qwen3_tts_api_url"
        }
    }
}

private struct AdvancedDrafts: Equatable {
    var llmBaseUrl = ""
    var llmModel = ""
    var qwen3ApiUrl = ""

    mutating func sync(from settings: SettingsDTO?, focused: AdvancedTextField?) {
        guard let settings else { return }
        if focused != .llmBaseUrl { llmBaseUrl = settings.llmBaseUrl }
        if focused != .llmModel { llmModel = settings.llmModel }
        if focused != .qwen3ApiUrl { qwen3ApiUrl = settings.qwen3TtsApiUrl }
    }
}
