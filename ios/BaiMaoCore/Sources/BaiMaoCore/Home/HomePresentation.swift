import Foundation

/// 语音主按钮文案与图标。
public struct OrbContent: Equatable, Sendable {
    public let icon: String
    public let label: String
    public let sub: String

    public init(icon: String, label: String, sub: String) {
        self.icon = icon
        self.label = label
        self.sub = sub
    }
}

/// 顶部状态胶囊展示数据：中文 label、CSS 风格类与是否可点击停止。
public struct StatePillPresentation: Equatable, Sendable {
    public let label: String
    public let styleClass: String
    public let stoppable: Bool

    public init(label: String, styleClass: String, stoppable: Bool) {
        self.label = label
        self.styleClass = styleClass
        self.stoppable = stoppable
    }
}

/// 播报条文案与渐进显示纯逻辑，对齐 app.js revealSpeechProgressively 的缓动与时长公式。
public enum SpeechReveal {
    /// 渐进总时长（毫秒）：min(2400, max(520, 字符数 * 28))。
    public static func durationMs(totalChars: Int) -> Double {
        let chars = max(0, totalChars)
        return Double(min(2400, max(520, chars * 28)))
    }

    /// progress(0...1) 经 easeOutQuad 缓动后应显示的字符数。
    public static func visibleCharacterCount(totalChars: Int, progress: Double) -> Int {
        guard totalChars > 0 else { return 0 }
        let clamped = min(1, max(0, progress))
        let eased = 1 - pow(1 - clamped, 2)
        return Int((Double(totalChars) * eased).rounded())
    }
}

/// 遥控台纯展示逻辑：逐条对齐 home.js updateHomeViewInPlace 与 app.js updateHeader / 事件文案。
public enum HomePresentation {
    public static let defaultRoleName = "白猫"
    public static let defaultWakeWord = "白猫白猫"
    public static let defaultOutputDevice = "默认音箱"
    public static let defaultSystemErrorMessage = "系统处理遇到异常，请检查服务状态"
    public static let minPercent = 5
    public static let volumeFailureMessage = "音量调节失败"

    /// 刷新按钮 toast。
    public static let reconnectingToast = "正在重新连接并刷新配置..."

    // MARK: - Settings-derived text

    public static func roleName(role: String?) -> String {
        guard let role, !role.isEmpty else { return defaultRoleName }
        return role
    }

    public static func wakeWord(_ wakeWord: String?) -> String {
        guard let wakeWord, !wakeWord.isEmpty else { return defaultWakeWord }
        return wakeWord
    }

    public static func roleTitle(role: String?) -> String {
        "\(roleName(role: role))语音助手"
    }

    public static func outputSubtitle(device: String?) -> String {
        if let device, !device.isEmpty {
            return "输出：\(device)"
        }
        return "输出：\(defaultOutputDevice)"
    }

    // MARK: - Orb

    /// 主按钮状态判断：ptt 按住 || LISTENING || 连续对话。
    public static func listeningFlag(state: SessionState) -> Bool {
        state.pttHolding || state.interactionState == .listening || state.conversationActive
    }

    /// 声波环/电平动画是否响应：空闲环境音不得动画。
    public static func shallAnimateOrb(state: SessionState) -> Bool {
        listeningFlag(state: state)
    }

    /// 布局用的思考态：播放媒体时 interactionState==THINKING 不视为思考。
    public static func isThinkingForLayout(state: SessionState) -> Bool {
        state.interactionState == .thinking && state.playback.status != "playing"
    }

    public static func isSpeakingFlag(state: SessionState) -> Bool {
        state.interactionState == .speaking
    }

    /// 严格对齐 home.js updateHomeViewInPlace 的优先级。
    public static func orbContent(state: SessionState) -> OrbContent {
        let role = roleName(role: state.settings.roleName)
        let wake = wakeWord(state.settings.wakeWord)
        let listening = listeningFlag(state: state)
        let thinking = isThinkingForLayout(state: state)
        let speaking = isSpeakingFlag(state: state)

        if state.pttHolding {
            return OrbContent(icon: "🗣️", label: "正在听你说...", sub: "松开手指立即执行")
        }
        if listening {
            let sub = state.conversationActive
                ? "可直接接着说 · 说“退下吧”结束"
                : "说完停顿一下自动识别"
            return OrbContent(icon: "🗣️", label: "正在听你说...", sub: sub)
        }
        if thinking {
            return OrbContent(icon: "💭", label: "正在思考...", sub: "正在整理回答，稍等片刻")
        }
        if speaking {
            return OrbContent(icon: "🔊", label: "\(role)正在回答", sub: "按住可随时打断重说")
        }
        if state.handsFreeWake {
            return OrbContent(icon: "🎙️", label: "按住说话", sub: "喊“\(wake)”免提 · 也可按住说话，松开发送")
        }
        return OrbContent(icon: "🎙️", label: "按住说话", sub: "按住说话，松开发送")
    }

    // MARK: - Top bar / dock status

    /// effectiveState 中文 label、样式类与可停止标记。
    public static func statePill(state: SessionState) -> StatePillPresentation {
        let effective = state.effectiveState
        let styleClass: String
        switch effective {
        case .idle: styleClass = ""
        case .listening: styleClass = "listening"
        case .thinking: styleClass = "processing"
        case .speaking: styleClass = "speaking"
        case .playingMedia: styleClass = "playing"
        case .recordingClip: styleClass = "recording"
        }
        return StatePillPresentation(
            label: effective.label,
            styleClass: styleClass,
            stoppable: state.isStoppable
        )
    }

    /// 底座标题与无障碍描述：`${role} · ${effectiveState label}`。
    public static func statusText(state: SessionState) -> String {
        "\(roleName(role: state.settings.roleName)) · \(statePill(state: state).label)"
    }

    /// 状态胶囊无障碍标签：可停止时追加“点击停止”。
    public static func pillAccessibilityLabel(state: SessionState) -> String {
        let pill = statePill(state: state)
        return pill.stoppable ? "\(pill.label)，点击停止" : pill.label
    }

    // MARK: - Memory strip

    /// 短期记忆条：按 home.js 顺序拼接 working_memory 摘要，全部为空返回 nil。
    public static func memoryStripText(state: SessionState) -> String? {
        let memory = state.workingMemory
        var bits: [String] = []

        if let title = nonEmptyString(memory.suspendedMedia?["current_track"]?["title"]?.stringValue) {
            bits.append("已暂停《\(title)》· 说“继续播放刚才的音乐”")
        }
        if let title = nonEmptyString(memory.pendingAction?["title"]?.stringValue) {
            bits.append("找到《\(title)》· 说“放吧”播放")
        }
        if !memory.queuedTurns.isEmpty {
            bits.append("排队 \(memory.queuedTurns.count) 句")
        }
        let runningTasks = memory.backgroundTasks.values.filter { task in
            task["status"]?.stringValue == "running"
        }.count
        if runningTasks > 0 {
            bits.append("后台找歌中 \(runningTasks)")
        }
        if let last = memory.notifications.last,
           let text = nonEmptyString(last["text"]?.stringValue) {
            bits.append(text)
        }
        guard !bits.isEmpty else { return nil }
        return bits.joined(separator: " · ")
    }

    // MARK: - Volume

    /// 播放快照换算成 HUD 百分比：max(5, min(round(volume*100), round(cap*100)))，对齐 home.js mountHomeView。
    public static func volumePercent(volume: Double, cap: Double) -> Int {
        guard volume.isFinite else { return minPercent }
        let capPercent = self.capPercent(cap)
        let rawPercent = volume * 100
        let clamped = max(5.0, min(rawPercent.rounded(), Double(capPercent)))
        guard clamped.isFinite else { return minPercent }
        return Int(clamped)
    }

    /// 护耳上限百分比：round(cap * 100)。
    public static func capPercent(_ cap: Double) -> Int {
        let scaled = cap * 100
        guard scaled.isFinite else { return 70 }
        let rounded = scaled.rounded()
        if rounded >= Double(Int.max) { return Int.max }
        if rounded <= Double(Int.min) { return Int.min }
        return Int(rounded)
    }

    /// 手势百分比 clamp：对齐 paintVolume / _paintVolumeHud 的 max(5, min(cap, value))，结果取整。
    public static func clampVolumePercent(_ value: Double, capPercent: Int) -> Int {
        guard value.isFinite else { return minPercent }
        let clamped = max(5.0, min(Double(capPercent), value.rounded()))
        guard clamped.isFinite else { return minPercent }
        return Int(clamped)
    }

    /// HUD 进度比例：(clamped - 5) / max(1, cap - 5)，对齐 _paintVolumeHud 的 --vol-ratio。
    public static func volumeRatio(percent: Int, capPercent: Int) -> Double {
        let clamped = max(5.0, min(Double(capPercent), Double(percent)))
        let ratio = (clamped - 5) / max(1.0, Double(capPercent) - 5)
        guard ratio.isFinite else { return 0 }
        return min(1, max(0, ratio))
    }

    // MARK: - Dock overlay

    public static func dockHint(wakeWord: String?) -> String {
        "喊“\(HomePresentation.wakeWord(wakeWord))”唤醒 · 双击屏幕退出纯黑底座模式"
    }

    public static func dockTranscript(state: SessionState) -> String {
        state.lastReply.isEmpty ? state.lastTranscript : state.lastReply
    }

    // MARK: - Helpers

    private static func nonEmptyString(_ value: String?) -> String? {
        guard let value, !value.isEmpty else { return nil }
        return value
    }
}
