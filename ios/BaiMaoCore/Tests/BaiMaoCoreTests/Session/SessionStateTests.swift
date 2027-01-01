import XCTest
@testable import BaiMaoCore

final class SessionStateTests: XCTestCase {
    func testInteractionStateLabelsMatchPWA() {
        XCTAssertEqual(InteractionState.idle.label, "待唤醒")
        XCTAssertEqual(InteractionState.listening.label, "聆听中")
        XCTAssertEqual(InteractionState.thinking.label, "正在思考")
        XCTAssertEqual(InteractionState.speaking.label, "播报中")
        XCTAssertEqual(InteractionState.playingMedia.label, "播放中")
        XCTAssertEqual(InteractionState.recordingClip.label, "录制宝宝中")
        XCTAssertEqual(InteractionState.allCases.map(\.rawValue), [
            "IDLE", "LISTENING", "THINKING", "SPEAKING", "PLAYING_MEDIA", "RECORDING_CLIP",
        ])
    }

    func testDefaultSessionStateMatchesPWAStore() {
        let state = SessionState()
        XCTAssertEqual(state.connectionState, .disconnected)
        XCTAssertFalse(state.wsOnline)
        XCTAssertEqual(state.interactionState, .idle)
        XCTAssertEqual(state.playback, PlaybackSnapshot())
        XCTAssertEqual(state.settings, SettingsDTO())
        XCTAssertTrue(state.handsFreeWake)
        XCTAssertFalse(state.pttHolding)
        XCTAssertFalse(state.streamStarting)
        XCTAssertFalse(state.streamModeActive)
        XCTAssertFalse(state.isDockActive)
        XCTAssertFalse(state.conversationActive)
        XCTAssertEqual(state.pendingListening, 0)
        XCTAssertEqual(state.audioLevel, 0)
        XCTAssertEqual(state.wakeAnimationToken, 0)
        XCTAssertNil(state.lastError)
    }

    func testEffectiveStatePlaybackPlayingOverridesIdleAndThinking() {
        for interaction in [InteractionState.idle, .thinking, .playingMedia] {
            let state = SessionState(interactionState: interaction, playback: PlaybackSnapshot(status: "playing"))
            XCTAssertEqual(state.effectiveState, .playingMedia, "\(interaction) 应显示播放中")
            XCTAssertTrue(state.isStoppable)
        }
    }

    func testEffectiveStatePlaybackPlayingDoesNotOverrideListeningSpeakingRecording() {
        let listening = SessionState(interactionState: .listening, playback: PlaybackSnapshot(status: "playing"))
        XCTAssertEqual(listening.effectiveState, .listening)
        XCTAssertFalse(listening.isStoppable)

        let speaking = SessionState(interactionState: .speaking, playback: PlaybackSnapshot(status: "playing"))
        XCTAssertEqual(speaking.effectiveState, .speaking)
        XCTAssertTrue(speaking.isStoppable)

        let recording = SessionState(interactionState: .recordingClip, playback: PlaybackSnapshot(status: "playing"))
        XCTAssertEqual(recording.effectiveState, .recordingClip)
        XCTAssertFalse(recording.isStoppable)
    }

    func testPendingListeningShowsThinkingOnlyWhenIdleAndNotPlaying() {
        let idlePending = SessionState(interactionState: .idle, pendingListening: 1)
        XCTAssertEqual(idlePending.effectiveState, .thinking)
        XCTAssertTrue(idlePending.isStoppable)

        let listeningPending = SessionState(interactionState: .listening, pendingListening: 1)
        XCTAssertEqual(listeningPending.effectiveState, .listening)
        XCTAssertFalse(listeningPending.isStoppable)

        let idlePlaying = SessionState(
            interactionState: .idle,
            playback: PlaybackSnapshot(status: "playing"),
            pendingListening: 2
        )
        XCTAssertEqual(idlePlaying.effectiveState, .playingMedia)

        let idlePendingPaused = SessionState(
            interactionState: .idle,
            playback: PlaybackSnapshot(status: "paused"),
            pendingListening: 1
        )
        XCTAssertEqual(idlePendingPaused.effectiveState, .thinking)
    }

    func testIsStoppableMatchesStoppableStates() {
        XCTAssertTrue(SessionState(interactionState: .speaking).isStoppable)
        XCTAssertTrue(SessionState(interactionState: .playingMedia).isStoppable)
        XCTAssertTrue(SessionState(interactionState: .thinking).isStoppable)
        XCTAssertFalse(SessionState(interactionState: .idle).isStoppable)
        XCTAssertFalse(SessionState(interactionState: .listening).isStoppable)
        XCTAssertFalse(SessionState(interactionState: .recordingClip).isStoppable)
        // pendingListening 使 IDLE 生效为 THINKING → 可停止。
        XCTAssertTrue(SessionState(interactionState: .idle, pendingListening: 1).isStoppable)
    }
}
