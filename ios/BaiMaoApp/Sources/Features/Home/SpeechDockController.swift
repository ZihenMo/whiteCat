import Foundation
import Observation
import BaiMaoCore

/// 播报条状态机：对齐 app.js setSpeechDock / showHeardDock / showThinkingDock / showReplyDock 与事件流。
@MainActor
@Observable
final class SpeechDockController {
    enum Mode: Equatable {
        case idle
        case heard
        case thinking
        case reply
    }

    struct Content: Equatable {
        var mode: Mode = .idle
        var tag: String = ""
        var bodyText: String = ""
        var blocks: [MarkdownBlock] = []
        var status: String = ""
        var heardLine: String = ""
        var isSpeaking: Bool = false

        var isVisible: Bool { mode != .idle }
        var isReply: Bool { mode == .reply }
        /// 对齐 PWA：听到 / 已唤醒 / 异常提示均使用 mode="heard" 的绿系标签样式。
        var isHeardStyle: Bool { mode == .heard }
    }

    private(set) var content = Content()
    /// 渐进显示当前允许的可见字符数；nil 表示完整显示。
    private(set) var revealLimit: Int?

    @ObservationIgnored private var hideTask: Task<Void, Never>?
    @ObservationIgnored private var revealTask: Task<Void, Never>?

    // MARK: - Event handling

    /// 处理已由 SessionStore 更新全局状态后转发的事件。
    func handle(message: WSMessage, state: SessionState) {
        switch message.event {
        case WSEvent.wakeDetected.rawValue:
            let keyword = Self.nonEmpty(message.data["keyword"]?.stringValue)
                ?? HomePresentation.wakeWord(state.settings.wakeWord)
            show(
                mode: .heard,
                tag: "已唤醒",
                bodyText: "请说“\(keyword)”，我在听...",
                status: "",
                heardLine: "",
                speaking: false,
                holdMs: 6000
            )

        case WSEvent.asrTranscript.rawValue:
            let heard = state.lastTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !heard.isEmpty else { return }
            let thinking = state.effectiveState == .thinking
            show(
                mode: .heard,
                tag: "听到",
                bodyText: "“\(heard)”",
                status: thinking ? "正在思考..." : "",
                heardLine: "",
                speaking: false,
                holdMs: thinking ? 0 : 9000
            )

        case WSEvent.stateChanged.rawValue:
            handleStateChanged(state)

        case WSEvent.baimaoReply.rawValue:
            let clean = state.lastReply.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !clean.isEmpty else { return }
            showReply(
                text: clean,
                role: HomePresentation.roleName(role: state.settings.roleName),
                isSpeaking: state.interactionState == .speaking,
                heard: state.lastTranscript
            )

        case WSEvent.systemError.rawValue:
            // 异常 toast 由 SessionStore 统一弹出，此处只更新播报条，避免重复提示。
            let text = Self.nonEmpty(message.data["message"]?.stringValue)
                ?? HomePresentation.defaultSystemErrorMessage
            show(
                mode: .heard,
                tag: "异常提示",
                bodyText: text,
                status: "",
                heardLine: "",
                speaking: false,
                holdMs: 9000
            )

        default:
            break
        }
    }

    /// 首页出现时结合当前会话状态做初始同步（避免切 Tab 重建后播报条空白）。
    func syncFromState(_ state: SessionState) {
        guard content.mode == .idle else { return }
        let role = HomePresentation.roleName(role: state.settings.roleName)

        if state.interactionState == .speaking {
            let reply = state.lastReply.trimmingCharacters(in: .whitespacesAndNewlines)
            if !reply.isEmpty {
                populateReply(text: reply, role: role, isSpeaking: true, heard: state.lastTranscript, progressive: false)
                return
            }
        }
        if state.interactionState == .thinking || state.effectiveState == .thinking {
            show(
                mode: .thinking,
                tag: role,
                bodyText: "正在思考...",
                status: "",
                heardLine: state.lastTranscript,
                speaking: false,
                holdMs: 0
            )
            return
        }
        let reply = state.lastReply.trimmingCharacters(in: .whitespacesAndNewlines)
        if !reply.isEmpty {
            populateReply(text: reply, role: role, isSpeaking: false, heard: state.lastTranscript, progressive: false)
            return
        }
        let transcript = state.lastTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
        if !transcript.isEmpty {
            let thinking = state.effectiveState == .thinking
            show(
                mode: .heard,
                tag: "听到",
                bodyText: "“\(transcript)”",
                status: thinking ? "正在思考..." : "",
                heardLine: "",
                speaking: false,
                holdMs: 0
            )
        }
    }

    // MARK: - Actions

    func hide() {
        cancelHide()
        cancelReveal()
        revealLimit = nil
        content = Content()
    }

    func setSpeaking(_ speaking: Bool) {
        content.isSpeaking = speaking
        if content.mode == .reply {
            content.status = speaking ? "正在说..." : "已说完"
        }
    }

    /// 视图消失时清理计时与渐进任务；内容保留供再次出现时使用。
    func cancelTimers() {
        cancelHide()
        cancelReveal()
    }

    // MARK: - State machine helpers

    private func handleStateChanged(_ state: SessionState) {
        switch state.interactionState {
        case .speaking:
            if content.mode == .reply {
                setSpeaking(true)
            }
        case .thinking:
            setSpeaking(false)
            showThinking(
                role: HomePresentation.roleName(role: state.settings.roleName),
                lastTranscript: state.lastTranscript
            )
        case .idle:
            switch content.mode {
            case .reply:
                setSpeaking(false)
                scheduleHide(ms: 9000)
            case .thinking:
                hide()
            case .heard:
                content.status = ""
                scheduleHide(ms: 4000)
            case .idle:
                break
            }
        default:
            setSpeaking(false)
        }
    }

    private func showThinking(role: String, lastTranscript: String) {
        if content.mode == .heard {
            cancelHide()
            content.status = "正在思考..."
            return
        }
        show(
            mode: .thinking,
            tag: role,
            bodyText: "正在思考...",
            status: "",
            heardLine: lastTranscript,
            speaking: false,
            holdMs: 0
        )
    }

    private func showReply(text: String, role: String, isSpeaking: Bool, heard: String) {
        populateReply(text: text, role: role, isSpeaking: isSpeaking, heard: heard, progressive: true)
        if !isSpeaking {
            scheduleHide(ms: 9000)
        }
    }

    private func populateReply(text: String, role: String, isSpeaking: Bool, heard: String, progressive: Bool) {
        cancelHide()
        cancelReveal()
        let parsed = MarkdownLite.parse(text)
        let blocks = parsed.isEmpty
            ? [MarkdownBlock.paragraph(lines: [[.text(text)]])]
            : parsed
        let totalChars = MarkdownLite.plainText(from: blocks).count
        content = Content(
            mode: .reply,
            tag: role,
            bodyText: text,
            blocks: blocks,
            status: isSpeaking ? "正在说..." : "已说完",
            heardLine: heard,
            isSpeaking: isSpeaking
        )
        if progressive {
            startReveal(totalChars: totalChars)
        } else {
            revealLimit = nil
        }
    }

    private func show(
        mode: Mode,
        tag: String,
        bodyText: String,
        status: String,
        heardLine: String,
        speaking: Bool,
        holdMs: Int
    ) {
        cancelHide()
        cancelReveal()
        revealLimit = nil
        content = Content(
            mode: mode,
            tag: tag,
            bodyText: bodyText,
            blocks: [],
            status: status,
            heardLine: heardLine,
            isSpeaking: speaking
        )
        if holdMs > 0 {
            scheduleHide(ms: holdMs)
        }
    }

    // MARK: - Timers

    private func scheduleHide(ms: Int) {
        cancelHide()
        guard ms > 0 else { return }
        hideTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(ms) * 1_000_000)
            guard !Task.isCancelled else { return }
            self?.hide()
        }
    }

    private func cancelHide() {
        hideTask?.cancel()
        hideTask = nil
    }

    private func startReveal(totalChars: Int) {
        revealTask?.cancel()
        revealTask = nil
        guard totalChars >= 2 else {
            revealLimit = nil
            return
        }
        let durationMs = SpeechReveal.durationMs(totalChars: totalChars)
        revealLimit = 0
        revealTask = Task { [weak self] in
            let startedAt = Date()
            while !Task.isCancelled {
                let elapsedMs = Date().timeIntervalSince(startedAt) * 1000
                let progress = durationMs > 0 ? elapsedMs / durationMs : 1
                let visible = SpeechReveal.visibleCharacterCount(totalChars: totalChars, progress: progress)
                self?.revealLimit = visible
                if progress >= 1 { break }
                try? await Task.sleep(nanoseconds: 16_000_000)
            }
            guard !Task.isCancelled else { return }
            self?.revealLimit = nil
            self?.revealTask = nil
        }
    }

    private func cancelReveal() {
        revealTask?.cancel()
        revealTask = nil
        revealLimit = nil
    }

    private static func nonEmpty(_ value: String?) -> String? {
        guard let value, !value.isEmpty else { return nil }
        return value
    }
}
