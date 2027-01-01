import Foundation
import Observation
import BaiMaoCore

/// 音量手势与 HUD 状态：阈值判定、节流、串行提交泵、失败回滚与自动隐藏。
@MainActor
@Observable
final class HomeVolumeController {
    var isVisible = false
    var percent = 50
    var capPercent = 70
    private(set) var isDragging = false

    @ObservationIgnored private var dragState: DragState?
    @ObservationIgnored private var pendingPercent: Int?
    @ObservationIgnored private var isSending = false
    @ObservationIgnored private var lastCommittedPercent = 50
    @ObservationIgnored private var hideTask: Task<Void, Never>?
    @ObservationIgnored private var api: APIClient?
    @ObservationIgnored private var toast: ToastCenter?

    private struct DragState {
        var startY: Double
        var startX: Double
        var model: VolumeGestureModel
        var active = false
        var rejected = false
        var throttle = VolumeCommitThrottle()
    }

    func configure(api: APIClient, toast: ToastCenter) {
        self.api = api
        self.toast = toast
    }

    /// 同步播放快照；拖动或请求中不打断当前显示。
    func syncFromPlayback(_ playback: PlaybackSnapshot) {
        guard !isDragging, pendingPercent == nil, !isSending else { return }
        let cap = HomePresentation.capPercent(playback.maxVolumeCap)
        let volume = HomePresentation.volumePercent(volume: playback.volume, cap: playback.maxVolumeCap)
        capPercent = cap
        percent = volume
        lastCommittedPercent = volume
    }

    // MARK: - Drag handling

    func dragChanged(
        startLocation: CGPoint,
        currentLocation: CGPoint,
        playback: PlaybackSnapshot,
        screenHeight: Double
    ) {
        if dragState == nil {
            let cap = HomePresentation.capPercent(playback.maxVolumeCap)
            let startVolume = HomePresentation.volumePercent(volume: playback.volume, cap: playback.maxVolumeCap)
            let model = VolumeGestureModel(
                startVolumePercent: startVolume,
                capPercent: cap,
                screenHeight: screenHeight,
                startY: Double(startLocation.y)
            )
            dragState = DragState(
                startY: Double(startLocation.y),
                startX: Double(startLocation.x),
                model: model
            )
        }
        guard var state = dragState, !state.rejected else { return }
        let dy = Double(currentLocation.y) - state.startY
        let dx = Double(currentLocation.x) - state.startX

        if !state.active {
            if abs(dy) < 12 { return }
            if abs(dy) <= abs(dx) * 1.15 {
                state.rejected = true
                dragState = state
                return
            }
            state.active = true
            state.throttle.reset()
            isDragging = true
            showHUD()
            percent = state.model.startVolumePercent
            capPercent = state.model.capPercent
        }

        let next = state.model.percent(atCurrentY: Double(currentLocation.y))
        percent = next
        let nowMs = ProcessInfo.processInfo.systemUptime * 1000
        if state.throttle.shouldCommit(at: nowMs) {
            dragState = state
            enqueueCommit(next)
        } else {
            dragState = state
        }
    }

    func dragEnded(currentLocation: CGPoint) {
        guard let state = dragState else { return }
        dragState = nil
        let wasActive = state.active
        isDragging = false
        guard wasActive else { return }
        let finalPercent = state.model.percent(atCurrentY: Double(currentLocation.y))
        percent = finalPercent
        enqueueCommit(finalPercent)
        scheduleHide()
    }

    /// 视图消失时结束手势并清理计时。
    func cancelDragAndTimers() {
        hideTask?.cancel()
        hideTask = nil
        if let state = dragState, state.active {
            dragState = nil
            isDragging = false
            enqueueCommit(percent)
        } else {
            dragState = nil
            isDragging = false
        }
        isVisible = false
    }

    // MARK: - Commit pump

    private func enqueueCommit(_ value: Int) {
        pendingPercent = HomePresentation.clampVolumePercent(Double(value), capPercent: capPercent)
        pump()
    }

    private func pump() {
        guard !isSending, let api, let toast else { return }
        isSending = true
        Task { @MainActor [weak self] in
            guard let self else { return }
            while let next = self.pendingPercent {
                self.pendingPercent = nil
                do {
                    let result = try await api.setPlaybackVolume(Double(next) / 100.0)
                    self.lastCommittedPercent = next
                    if !self.isDragging, let playback = result.playback {
                        self.capPercent = HomePresentation.capPercent(playback.maxVolumeCap)
                        self.percent = HomePresentation.volumePercent(
                            volume: playback.volume,
                            cap: playback.maxVolumeCap
                        )
                    }
                } catch {
                    self.pendingPercent = nil
                    self.percent = self.lastCommittedPercent
                    toast.show(Self.errorMessage(error), duration: 2.6)
                    break
                }
            }
            self.isSending = false
        }
    }

    private static func errorMessage(_ error: Error) -> String {
        if let localized = error as? LocalizedError,
           let description = localized.errorDescription,
           !description.isEmpty {
            return description
        }
        return HomePresentation.volumeFailureMessage
    }

    // MARK: - HUD visibility

    private func showHUD() {
        hideTask?.cancel()
        hideTask = nil
        isVisible = true
    }

    private func scheduleHide() {
        hideTask?.cancel()
        hideTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 1_200_000_000)
            guard !Task.isCancelled else { return }
            guard let self else { return }
            if !self.isDragging {
                self.isVisible = false
            }
        }
    }
}
