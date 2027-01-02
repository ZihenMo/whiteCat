import AVFoundation
import Foundation
import Observation

/// 留声机单条原声播放器：基于 AVPlayer，不修改全局 AVAudioSession（会话层保持 .playAndRecord 以继续采集麦克风）。
@MainActor
@Observable
final class MomentAudioPlayer {
    var playingMomentId: Int?
    var isPlaying = false
    var currentTime: Double = 0
    var duration: Double = 0

    @ObservationIgnored private var player: AVPlayer?
    @ObservationIgnored private var currentURL: URL?
    @ObservationIgnored private var endObserver: NSObjectProtocol?
    @ObservationIgnored private var failureObserver: NSObjectProtocol?
    @ObservationIgnored private var statusObserver: NSKeyValueObservation?
    @ObservationIgnored private var timeObserver: Any?
    @ObservationIgnored private var failureHandler: ((String) -> Void)?

    deinit {
        if let endObserver {
            NotificationCenter.default.removeObserver(endObserver)
        }
        if let failureObserver {
            NotificationCenter.default.removeObserver(failureObserver)
        }
        statusObserver?.invalidate()
    }

    /// 同一 URL 切换播放/暂停；切换到其它 URL 时替换 item 并从头播放。
    func toggle(url: URL, momentId: Int? = nil, onFailure: ((String) -> Void)? = nil) {
        if currentURL == url {
            if let onFailure {
                failureHandler = onFailure
            }
            if isPlaying {
                pause()
            } else {
                if playingMomentId == nil {
                    playingMomentId = momentId
                }
                play()
            }
            return
        }
        stop()
        failureHandler = onFailure
        currentURL = url
        playingMomentId = momentId
        let item = AVPlayerItem(url: url)
        let newPlayer = AVPlayer(playerItem: item)
        player = newPlayer
        observe(item: item, player: newPlayer)
        play()
    }

    /// 停止播放并释放资源（页面消失、删除当前播放记录时调用）。
    func stop() {
        releasePlayer()
        currentURL = nil
        playingMomentId = nil
        isPlaying = false
        currentTime = 0
        duration = 0
        failureHandler = nil
    }

    // MARK: - Playback control

    private func play() {
        player?.play()
        isPlaying = true
    }

    private func pause() {
        player?.pause()
        isPlaying = false
    }

    private func handlePlaybackEnded() {
        player?.pause()
        player?.seek(to: .zero)
        currentTime = 0
        isPlaying = false
        playingMomentId = nil
    }

    private func handleFailure() {
        let handler = failureHandler
        stop()
        handler?("录音播放失败")
    }

    private func updateProgress(time: CMTime) {
        let seconds = time.seconds
        if seconds.isFinite {
            currentTime = max(0, seconds)
        }
        if let total = player?.currentItem?.duration.seconds, total.isFinite, total > 0 {
            duration = total
        }
    }

    // MARK: - Observation & teardown

    private func observe(item: AVPlayerItem, player: AVPlayer) {
        endObserver = NotificationCenter.default.addObserver(
            forName: .AVPlayerItemDidPlayToEndTime,
            object: item,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.handlePlaybackEnded()
            }
        }
        failureObserver = NotificationCenter.default.addObserver(
            forName: .AVPlayerItemFailedToPlayToEndTime,
            object: item,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.handleFailure()
            }
        }
        statusObserver = item.observe(\.status, options: [.new]) { [weak self] _, change in
            guard change.newValue == .failed else { return }
            Task { @MainActor [weak self] in
                self?.handleFailure()
            }
        }
        let interval = CMTime(seconds: 0.2, preferredTimescale: 600)
        timeObserver = player.addPeriodicTimeObserver(forInterval: interval, queue: .main) { [weak self] time in
            Task { @MainActor [weak self] in
                self?.updateProgress(time: time)
            }
        }
    }

    private func releasePlayer() {
        if let timeObserver, let player {
            player.removeTimeObserver(timeObserver)
        }
        timeObserver = nil
        if let endObserver {
            NotificationCenter.default.removeObserver(endObserver)
        }
        endObserver = nil
        if let failureObserver {
            NotificationCenter.default.removeObserver(failureObserver)
        }
        failureObserver = nil
        statusObserver?.invalidate()
        statusObserver = nil
        player?.pause()
        player = nil
    }
}
