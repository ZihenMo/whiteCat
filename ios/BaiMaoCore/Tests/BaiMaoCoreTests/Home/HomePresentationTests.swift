import XCTest
@testable import BaiMaoCore

final class HomePresentationTests: XCTestCase {
    // MARK: - Orb content

    func testOrbContentPrioritizesPTTHolding() {
        let state = SessionState(
            interactionState: .listening,
            playback: PlaybackSnapshot(status: "playing"),
            conversationActive: true,
            handsFreeWake: true,
            pttHolding: true
        )
        XCTAssertEqual(
            HomePresentation.orbContent(state: state),
            OrbContent(icon: "🗣️", label: "正在听你说...", sub: "松开手指立即执行")
        )
    }

    func testOrbContentListeningSubtitlesFollowConversationActive() {
        let listeningState = SessionState(interactionState: .listening, handsFreeWake: true)
        XCTAssertEqual(
            HomePresentation.orbContent(state: listeningState),
            OrbContent(icon: "🗣️", label: "正在听你说...", sub: "说完停顿一下自动识别")
        )

        let conversationState = SessionState(interactionState: .idle, conversationActive: true, handsFreeWake: true)
        XCTAssertEqual(
            HomePresentation.orbContent(state: conversationState),
            OrbContent(icon: "🗣️", label: "正在听你说...", sub: "可直接接着说 · 说“退下吧”结束")
        )
    }

    func testOrbContentThinkingIsSuppressedWhilePlayingMedia() {
        let thinking = SessionState(interactionState: .thinking, handsFreeWake: true)
        XCTAssertEqual(
            HomePresentation.orbContent(state: thinking),
            OrbContent(icon: "💭", label: "正在思考...", sub: "正在整理回答，稍等片刻")
        )

        let thinkingWhilePlaying = SessionState(
            interactionState: .thinking,
            playback: PlaybackSnapshot(status: "playing"),
            handsFreeWake: true
        )
        XCTAssertEqual(
            HomePresentation.orbContent(state: thinkingWhilePlaying),
            OrbContent(icon: "🎙️", label: "按住说话", sub: "喊“白猫白猫”免提 · 也可按住说话，松开发送")
        )
    }

    func testOrbContentSpeakingAndHandsFreeAndIdle() {
        let custom = SettingsDTO(roleName: "小白", wakeWord: "小白小白")
        let speaking = SessionState(interactionState: .speaking, settings: custom, handsFreeWake: true)
        XCTAssertEqual(
            HomePresentation.orbContent(state: speaking),
            OrbContent(icon: "🔊", label: "小白正在回答", sub: "按住可随时打断重说")
        )

        let handsFree = SessionState(settings: custom, handsFreeWake: true)
        XCTAssertEqual(
            HomePresentation.orbContent(state: handsFree),
            OrbContent(icon: "🎙️", label: "按住说话", sub: "喊“小白小白”免提 · 也可按住说话，松开发送")
        )

        let idle = SessionState(handsFreeWake: false)
        XCTAssertEqual(
            HomePresentation.orbContent(state: idle),
            OrbContent(icon: "🎙️", label: "按住说话", sub: "按住说话，松开发送")
        )
    }

    func testOrbContentFallsBackToDefaultRoleAndWakeWord() {
        let settings = SettingsDTO(roleName: "", wakeWord: "")
        let speaking = SessionState(interactionState: .speaking, settings: settings, handsFreeWake: true)
        XCTAssertEqual(HomePresentation.orbContent(state: speaking).label, "白猫正在回答")

        let handsFree = SessionState(settings: settings, handsFreeWake: true)
        XCTAssertEqual(HomePresentation.orbContent(state: handsFree).sub, "喊“白猫白猫”免提 · 也可按住说话，松开发送")
    }

    func testListeningAndThinkingLayoutHelpers() {
        let listening = SessionState(interactionState: .listening)
        XCTAssertTrue(HomePresentation.listeningFlag(state: listening))
        XCTAssertTrue(HomePresentation.shallAnimateOrb(state: listening))
        XCTAssertFalse(HomePresentation.isThinkingForLayout(state: listening))

        let ptt = SessionState(pttHolding: true)
        XCTAssertTrue(HomePresentation.listeningFlag(state: ptt))
        XCTAssertTrue(HomePresentation.shallAnimateOrb(state: ptt))

        let conversation = SessionState(conversationActive: true)
        XCTAssertTrue(HomePresentation.listeningFlag(state: conversation))

        let idle = SessionState(interactionState: .idle, audioLevel: 0.8)
        XCTAssertFalse(HomePresentation.listeningFlag(state: idle))
        XCTAssertFalse(HomePresentation.shallAnimateOrb(state: idle))

        let thinking = SessionState(interactionState: .thinking)
        XCTAssertTrue(HomePresentation.isThinkingForLayout(state: thinking))
        XCTAssertTrue(HomePresentation.isSpeakingFlag(state: SessionState(interactionState: .speaking)))
        XCTAssertFalse(HomePresentation.isSpeakingFlag(state: thinking))

        let thinkingPlaying = SessionState(
            interactionState: .thinking,
            playback: PlaybackSnapshot(status: "playing")
        )
        XCTAssertFalse(HomePresentation.isThinkingForLayout(state: thinkingPlaying))
    }

    // MARK: - Memory strip

    func testMemoryStripEmptyReturnsNil() {
        XCTAssertNil(HomePresentation.memoryStripText(state: SessionState()))
    }

    func testMemoryStripSuspendedAndPendingBranches() {
        let suspended = WorkingMemoryDTO(
            suspendedMedia: .object([
                "current_track": .object(["title": .string("小星星")]),
            ])
        )
        XCTAssertEqual(
            HomePresentation.memoryStripText(state: SessionState(workingMemory: suspended)),
            "已暂停《小星星》· 说“继续播放刚才的音乐”"
        )

        let suspendedNoTitle = WorkingMemoryDTO(
            suspendedMedia: .object(["current_track": .object(["title": .string("")])])
        )
        XCTAssertNil(HomePresentation.memoryStripText(state: SessionState(workingMemory: suspendedNoTitle)))

        let pending = WorkingMemoryDTO(pendingAction: .object(["title": .string("小兔子乖乖")]))
        XCTAssertEqual(
            HomePresentation.memoryStripText(state: SessionState(workingMemory: pending)),
            "找到《小兔子乖乖》· 说“放吧”播放"
        )

        let pendingNoTitle = WorkingMemoryDTO(pendingAction: .object([:]))
        XCTAssertNil(HomePresentation.memoryStripText(state: SessionState(workingMemory: pendingNoTitle)))
    }

    func testMemoryStripQueueBackgroundTasksAndNotifications() {
        let queued = WorkingMemoryDTO(queuedTurns: [.object([:]), .object([:])])
        XCTAssertEqual(
            HomePresentation.memoryStripText(state: SessionState(workingMemory: queued)),
            "排队 2 句"
        )

        let tasks = WorkingMemoryDTO(backgroundTasks: [
            "1": .object(["status": .string("running")]),
            "2": .object(["status": .string("running")]),
            "3": .object(["status": .string("done")]),
            "4": .object([:]),
        ])
        XCTAssertEqual(
            HomePresentation.memoryStripText(state: SessionState(workingMemory: tasks)),
            "后台找歌中 2"
        )

        let notes = WorkingMemoryDTO(notifications: [
            .object(["text": .string("旧通知")]),
            .object(["text": .string("新通知")]),
        ])
        XCTAssertEqual(
            HomePresentation.memoryStripText(state: SessionState(workingMemory: notes)),
            "新通知"
        )

        // 对齐 home.js：只看最后一条通知的 text，最后一条为空则整条不显示。
        let lastEmpty = WorkingMemoryDTO(notifications: [
            .object(["text": .string("旧通知")]),
            .object(["text": .string("")]),
        ])
        XCTAssertNil(HomePresentation.memoryStripText(state: SessionState(workingMemory: lastEmpty)))
    }

    func testMemoryStripJoinsBranchesInPWAFixedOrder() {
        let memory = WorkingMemoryDTO(
            suspendedMedia: .object([
                "current_track": .object(["title": .string("A")]),
            ]),
            pendingAction: .object(["title": .string("B")]),
            queuedTurns: [.object([:]), .object([:])],
            backgroundTasks: [
                "1": .object(["status": .string("running")]),
                "2": .object(["status": .string("done")]),
            ],
            notifications: [.object(["text": .string("通知")])]
        )
        let expected = "已暂停《A》· 说“继续播放刚才的音乐” · 找到《B》· 说“放吧”播放 · 排队 2 句 · 后台找歌中 1 · 通知"
        XCTAssertEqual(
            HomePresentation.memoryStripText(state: SessionState(workingMemory: memory)),
            expected
        )
    }

    // MARK: - State pill

    func testStatePillLabelsClassesAndStoppable() {
        let cases: [(InteractionState, String, String, Bool)] = [
            (.idle, "待唤醒", "", false),
            (.listening, "聆听中", "listening", false),
            (.thinking, "正在思考", "processing", true),
            (.speaking, "播报中", "speaking", true),
            (.playingMedia, "播放中", "playing", true),
            (.recordingClip, "录制宝宝中", "recording", false),
        ]
        for (state, label, style, stoppable) in cases {
            let pill = HomePresentation.statePill(state: SessionState(interactionState: state))
            XCTAssertEqual(pill.label, label)
            XCTAssertEqual(pill.styleClass, style)
            XCTAssertEqual(pill.stoppable, stoppable, state.rawValue)
        }
    }

    func testStatePillUsesEffectiveStateOverrides() {
        let playingOverThinking = SessionState(
            interactionState: .thinking,
            playback: PlaybackSnapshot(status: "playing")
        )
        let playingPill = HomePresentation.statePill(state: playingOverThinking)
        XCTAssertEqual(playingPill.label, "播放中")
        XCTAssertEqual(playingPill.styleClass, "playing")
        XCTAssertTrue(playingPill.stoppable)

        let pendingIdle = SessionState(interactionState: .idle, pendingListening: 1)
        let pendingPill = HomePresentation.statePill(state: pendingIdle)
        XCTAssertEqual(pendingPill.label, "正在思考")
        XCTAssertEqual(pendingPill.styleClass, "processing")
        XCTAssertTrue(pendingPill.stoppable)

        let speakingWhilePlaying = SessionState(
            interactionState: .speaking,
            playback: PlaybackSnapshot(status: "playing")
        )
        let speakingPill = HomePresentation.statePill(state: speakingWhilePlaying)
        XCTAssertEqual(speakingPill.label, "播报中")
        XCTAssertEqual(speakingPill.styleClass, "speaking")
    }

    func testStatusTextAndPillAccessibilityLabel() {
        XCTAssertEqual(HomePresentation.statusText(state: SessionState()), "白猫 · 待唤醒")

        let custom = SettingsDTO(roleName: "小白")
        let listening = SessionState(interactionState: .listening, settings: custom)
        XCTAssertEqual(HomePresentation.statusText(state: listening), "小白 · 聆听中")

        let emptyRole = SessionState(settings: SettingsDTO(roleName: ""))
        XCTAssertEqual(HomePresentation.statusText(state: emptyRole), "白猫 · 待唤醒")

        let speaking = SessionState(interactionState: .speaking)
        XCTAssertEqual(HomePresentation.pillAccessibilityLabel(state: speaking), "播报中，点击停止")
        XCTAssertEqual(HomePresentation.pillAccessibilityLabel(state: SessionState()), "待唤醒")
    }

    // MARK: - Role / output / dock text

    func testRoleTitleAndOutputSubtitle() {
        XCTAssertEqual(HomePresentation.roleTitle(role: nil), "白猫语音助手")
        XCTAssertEqual(HomePresentation.roleTitle(role: ""), "白猫语音助手")
        XCTAssertEqual(HomePresentation.roleTitle(role: "小白"), "小白语音助手")

        XCTAssertEqual(HomePresentation.outputSubtitle(device: nil), "输出：默认音箱")
        XCTAssertEqual(HomePresentation.outputSubtitle(device: ""), "输出：默认音箱")
        XCTAssertEqual(HomePresentation.outputSubtitle(device: "JBL Pulse 3"), "输出：JBL Pulse 3")
        XCTAssertEqual(HomePresentation.outputSubtitle(device: "连接中..."), "输出：连接中...")
    }

    func testDockHintAndTranscript() {
        XCTAssertEqual(HomePresentation.dockHint(wakeWord: nil), "喊“白猫白猫”唤醒 · 双击屏幕退出纯黑底座模式")
        XCTAssertEqual(HomePresentation.dockHint(wakeWord: ""), "喊“白猫白猫”唤醒 · 双击屏幕退出纯黑底座模式")
        XCTAssertEqual(HomePresentation.dockHint(wakeWord: "小白小白"), "喊“小白小白”唤醒 · 双击屏幕退出纯黑底座模式")

        let both = SessionState(lastTranscript: "听到的话", lastReply: "回复的话")
        XCTAssertEqual(HomePresentation.dockTranscript(state: both), "回复的话")
        let transcriptOnly = SessionState(lastTranscript: "听到的话", lastReply: "")
        XCTAssertEqual(HomePresentation.dockTranscript(state: transcriptOnly), "听到的话")
        XCTAssertEqual(HomePresentation.dockTranscript(state: SessionState()), "")
    }

    // MARK: - Volume helpers

    func testVolumePercentMatchesMountHomeView() {
        XCTAssertEqual(HomePresentation.volumePercent(volume: 0.5, cap: 0.7), 50)
        XCTAssertEqual(HomePresentation.volumePercent(volume: 0.9, cap: 0.7), 70)
        XCTAssertEqual(HomePresentation.volumePercent(volume: 0.02, cap: 0.7), 5)
        XCTAssertEqual(HomePresentation.volumePercent(volume: 0, cap: 0.7), 5)
        XCTAssertEqual(HomePresentation.volumePercent(volume: 0.345, cap: 0.7), 35)
        XCTAssertEqual(HomePresentation.volumePercent(volume: 0.5, cap: 0.03), 5)
        XCTAssertEqual(HomePresentation.volumePercent(volume: 0.5, cap: 0.705), 50)
        XCTAssertEqual(HomePresentation.capPercent(0.7), 70)
        XCTAssertEqual(HomePresentation.capPercent(0.705), 71)
        XCTAssertEqual(HomePresentation.volumePercent(volume: .nan, cap: 0.7), 5)
        XCTAssertEqual(HomePresentation.volumePercent(volume: .infinity, cap: 0.7), 5)
        XCTAssertEqual(HomePresentation.volumePercent(volume: 0.5, cap: .nan), 50)
        XCTAssertEqual(HomePresentation.capPercent(.nan), 70)
    }

    func testClampVolumePercentBoundsAndRounding() {
        XCTAssertEqual(HomePresentation.clampVolumePercent(4.9, capPercent: 70), 5)
        XCTAssertEqual(HomePresentation.clampVolumePercent(5.0, capPercent: 70), 5)
        XCTAssertEqual(HomePresentation.clampVolumePercent(-10, capPercent: 70), 5)
        XCTAssertEqual(HomePresentation.clampVolumePercent(100, capPercent: 70), 70)
        XCTAssertEqual(HomePresentation.clampVolumePercent(69.6, capPercent: 70), 70)
        XCTAssertEqual(HomePresentation.clampVolumePercent(50.4, capPercent: 70), 50)
        XCTAssertEqual(HomePresentation.clampVolumePercent(50.5, capPercent: 70), 51)
        XCTAssertEqual(HomePresentation.clampVolumePercent(10, capPercent: 3), 5)
        XCTAssertEqual(HomePresentation.clampVolumePercent(10, capPercent: 5), 5)
        XCTAssertEqual(HomePresentation.clampVolumePercent(.nan, capPercent: 70), 5)
        XCTAssertEqual(HomePresentation.clampVolumePercent(.infinity, capPercent: 70), 5)
    }

    func testVolumeRatioMatchesPaintHud() {
        XCTAssertEqual(HomePresentation.volumeRatio(percent: 5, capPercent: 70), 0, accuracy: 0.0001)
        XCTAssertEqual(HomePresentation.volumeRatio(percent: 70, capPercent: 70), 1, accuracy: 0.0001)
        XCTAssertEqual(HomePresentation.volumeRatio(percent: 40, capPercent: 70), 35.0 / 65.0, accuracy: 0.0001)
        XCTAssertEqual(HomePresentation.volumeRatio(percent: 0, capPercent: 70), 0, accuracy: 0.0001)
        XCTAssertEqual(HomePresentation.volumeRatio(percent: 70, capPercent: 5), 0, accuracy: 0.0001)
        XCTAssertEqual(HomePresentation.volumeRatio(percent: 5, capPercent: 5), 0, accuracy: 0.0001)
    }

    // MARK: - Speech reveal

    func testSpeechRevealDurationBounds() {
        XCTAssertEqual(SpeechReveal.durationMs(totalChars: -5), 520)
        XCTAssertEqual(SpeechReveal.durationMs(totalChars: 0), 520)
        XCTAssertEqual(SpeechReveal.durationMs(totalChars: 1), 520)
        XCTAssertEqual(SpeechReveal.durationMs(totalChars: 18), 520)
        XCTAssertEqual(SpeechReveal.durationMs(totalChars: 19), 532)
        XCTAssertEqual(SpeechReveal.durationMs(totalChars: 50), 1400)
        XCTAssertEqual(SpeechReveal.durationMs(totalChars: 85), 2380)
        XCTAssertEqual(SpeechReveal.durationMs(totalChars: 86), 2400)
        XCTAssertEqual(SpeechReveal.durationMs(totalChars: 500), 2400)
    }

    func testSpeechRevealVisibleCharacterDistribution() {
        XCTAssertEqual(SpeechReveal.visibleCharacterCount(totalChars: 0, progress: 0.5), 0)
        XCTAssertEqual(SpeechReveal.visibleCharacterCount(totalChars: 100, progress: 0), 0)
        XCTAssertEqual(SpeechReveal.visibleCharacterCount(totalChars: 100, progress: -1), 0)
        XCTAssertEqual(SpeechReveal.visibleCharacterCount(totalChars: 100, progress: 1), 100)
        XCTAssertEqual(SpeechReveal.visibleCharacterCount(totalChars: 100, progress: 2), 100)
        XCTAssertEqual(SpeechReveal.visibleCharacterCount(totalChars: 100, progress: 0.5), 75)
        XCTAssertEqual(SpeechReveal.visibleCharacterCount(totalChars: 100, progress: 0.25), 44)

        let samples = [0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0]
        let counts = samples.map { SpeechReveal.visibleCharacterCount(totalChars: 80, progress: $0) }
        XCTAssertEqual(counts, counts.sorted(), "渐进字符数应单调递增")
        XCTAssertEqual(counts.first, 0)
        XCTAssertEqual(counts.last, 80)
    }
}
