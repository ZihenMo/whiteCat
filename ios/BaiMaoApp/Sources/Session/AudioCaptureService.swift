import AVFoundation
import BaiMaoCore

/// iOS 麦克风采集层错误，errorDescription 直接展示给用户。
public enum AudioCaptureError: Error, LocalizedError, Equatable {
    case permissionDenied
    case noInputDevice
    case sessionFailed(String)
    case engineFailed(String)
    case cancelled

    public var errorDescription: String? {
        switch self {
        case .permissionDenied:
            return "麦克风权限未授权，请到系统设置开启白猫的麦克风权限"
        case .noInputDevice:
            return "当前设备无法使用麦克风"
        case .sessionFailed(let detail):
            return "无法启动音频会话：\(detail)"
        case .engineFailed(let detail):
            return "麦克风启动失败：\(detail)"
        case .cancelled:
            return "麦克风采集已取消"
        }
    }
}

/// AVAudioEngine 采集实现：AVAudioSession 配置、16kHz 单声道 Int16 小端 PCM 输出与 90ms 节流电平。
public final class AudioCaptureService: NSObject, AudioCaptureControlling, @unchecked Sendable {
    private static let targetSampleRate: Double = PCMConversion.targetSampleRate
    private static let targetFormat: AVAudioFormat = AVAudioFormat(
        commonFormat: .pcmFormatFloat32,
        sampleRate: PCMConversion.targetSampleRate,
        channels: 1,
        interleaved: false
    )!

    private let lock = NSRecursiveLock()
    private let engine = AVAudioEngine()

    private var _isActive = false
    private var _mode: CaptureMode?
    private var _onPCM: ((Data) -> Void)?
    private var _onLevel: ((Double) -> Void)?
    private var _onInterruptionBegan: (() -> Void)?
    private var _onInterruptionEnded: (() -> Void)?
    private var _sessionId = 0
    private var _tapInstalled = false
    private var _lastLevelEmit: TimeInterval = 0
    private var _interrupted = false
    private var _observers: [NSObjectProtocol] = []

    public override init() {
        super.init()
        let center = NotificationCenter.default
        _observers.append(
            center.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: nil) { [weak self] note in
                self?.handleInterruption(note)
            }
        )
        _observers.append(
            center.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: nil) { [weak self] note in
                self?.handleRouteChange(note)
            }
        )
    }

    deinit {
        for observer in _observers {
            NotificationCenter.default.removeObserver(observer)
        }
        if engine.isRunning {
            engine.stop()
        }
        if _tapInstalled {
            engine.inputNode.removeTap(onBus: 0)
        }
    }

    // MARK: - AudioCaptureControlling

    public var isActive: Bool {
        lock.lock()
        defer { lock.unlock() }
        return _isActive
    }

    public var currentMode: CaptureMode? {
        lock.lock()
        defer { lock.unlock() }
        return _mode
    }

    public var onPCM: ((Data) -> Void)? {
        get {
            lock.lock()
            defer { lock.unlock() }
            return _onPCM
        }
        set {
            lock.lock()
            _onPCM = newValue
            lock.unlock()
        }
    }

    public var onLevel: ((Double) -> Void)? {
        get {
            lock.lock()
            defer { lock.unlock() }
            return _onLevel
        }
        set {
            lock.lock()
            _onLevel = newValue
            lock.unlock()
        }
    }

    public var onInterruptionBegan: (() -> Void)? {
        get {
            lock.lock()
            defer { lock.unlock() }
            return _onInterruptionBegan
        }
        set {
            lock.lock()
            _onInterruptionBegan = newValue
            lock.unlock()
        }
    }

    public var onInterruptionEnded: (() -> Void)? {
        get {
            lock.lock()
            defer { lock.unlock() }
            return _onInterruptionEnded
        }
        set {
            lock.lock()
            _onInterruptionEnded = newValue
            lock.unlock()
        }
    }

    public func start(mode: CaptureMode) async throws {
        if isCurrentlyActive() {
            await stop()
        }

        let session = bumpSession()
        try await ensureRecordPermission()
        guard isSessionCurrent(session) else {
            throw AudioCaptureError.cancelled
        }
        try configureAndStart(session: session, mode: mode)
    }

    public func stop() async {
        _ = stopCapture()
    }

    private func isCurrentlyActive() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return _isActive
    }

    @discardableResult
    private func stopCapture(expectedSession: Int? = nil) -> Bool {
        lock.lock()
        if let expectedSession {
            guard _isActive, _sessionId == expectedSession else {
                lock.unlock()
                return false
            }
        }
        _sessionId += 1
        let wasActive = _isActive
        let tapInstalled = _tapInstalled
        _isActive = false
        _mode = nil
        _tapInstalled = false
        let levelCallback = _onLevel
        if wasActive || tapInstalled || engine.isRunning {
            if engine.isRunning {
                engine.stop()
            }
            if tapInstalled {
                engine.inputNode.removeTap(onBus: 0)
            }
            try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        }
        lock.unlock()
        levelCallback?(0)
        return true
    }

    // MARK: - Start / stop internals

    private func bumpSession() -> Int {
        lock.lock()
        defer { lock.unlock() }
        _sessionId += 1
        return _sessionId
    }

    private func isSessionCurrent(_ session: Int) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return session == _sessionId
    }

    private func ensureRecordPermission() async throws {
        let status = AVAudioApplication.shared.recordPermission
        if status == .granted { return }
        if status == .denied {
            throw AudioCaptureError.permissionDenied
        }
        let granted = await withCheckedContinuation { (continuation: CheckedContinuation<Bool, Never>) in
            AVAudioApplication.requestRecordPermission { granted in
                continuation.resume(returning: granted)
            }
        }
        guard granted else {
            throw AudioCaptureError.permissionDenied
        }
    }

    private func configureAndStart(session: Int, mode: CaptureMode) throws {
        lock.lock()
        defer { lock.unlock() }
        guard session == _sessionId else {
            throw AudioCaptureError.cancelled
        }

        let audioSession = AVAudioSession.sharedInstance()
        do {
            try audioSession.setCategory(
                .playAndRecord,
                mode: .default,
                options: [.defaultToSpeaker, .allowBluetoothA2DP]
            )
            try audioSession.setActive(true, options: [])
        } catch {
            throw AudioCaptureError.sessionFailed(error.localizedDescription)
        }

        guard audioSession.isInputAvailable else {
            throw AudioCaptureError.noInputDevice
        }

        let input = engine.inputNode
        let inputFormat = input.inputFormat(forBus: 0)
        guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
            throw AudioCaptureError.noInputDevice
        }

        guard let converter = AVAudioConverter(from: inputFormat, to: Self.targetFormat) else {
            throw AudioCaptureError.engineFailed("无法创建音频格式转换器")
        }

        if _tapInstalled {
            input.removeTap(onBus: 0)
            _tapInstalled = false
        }
        if engine.isRunning {
            engine.stop()
        }
        engine.reset()

        input.installTap(onBus: 0, bufferSize: 2048, format: inputFormat) { [weak self] buffer, _ in
            self?.processTap(buffer: buffer, session: session, converter: converter)
        }
        _tapInstalled = true
        engine.prepare()
        do {
            try engine.start()
        } catch {
            input.removeTap(onBus: 0)
            _tapInstalled = false
            try? audioSession.setActive(false, options: .notifyOthersOnDeactivation)
            throw AudioCaptureError.engineFailed(error.localizedDescription)
        }
        _mode = mode
        _isActive = true
        _lastLevelEmit = 0
    }

    private func processTap(buffer: AVAudioPCMBuffer, session: Int, converter: AVAudioConverter) {
        lock.lock()
        let isCurrent = _isActive && _sessionId == session
        let pcmHandler = _onPCM
        let levelHandler = _onLevel
        lock.unlock()
        guard isCurrent else { return }

        let inputRate = buffer.format.sampleRate
        guard inputRate > 0, buffer.frameLength > 0 else { return }
        let outputFrames = max(
            1,
            Int((Double(buffer.frameLength) * Self.targetSampleRate / inputRate).rounded(.up))
        )
        guard let outputBuffer = AVAudioPCMBuffer(
            pcmFormat: Self.targetFormat,
            frameCapacity: AVAudioFrameCount(outputFrames)
        ) else { return }

        do {
            try converter.convert(to: outputBuffer, from: buffer)
        } catch {
            return
        }
        guard outputBuffer.frameLength > 0, let channelData = outputBuffer.floatChannelData?[0] else { return }

        let sampleCount = Int(outputBuffer.frameLength)
        let samples = Array(UnsafeBufferPointer(start: channelData, count: sampleCount))
        guard !samples.isEmpty else { return }

        let pcm16 = PCMConversion.downsampleToInt16(
            samples,
            inputRate: Self.targetSampleRate,
            targetRate: Self.targetSampleRate
        )
        if !pcm16.isEmpty {
            pcmHandler?(PCMConversion.pcm16Data(pcm16))
        }

        let now = ProcessInfo.processInfo.systemUptime
        lock.lock()
        let shouldEmitLevel = now - _lastLevelEmit >= 0.09
        if shouldEmitLevel {
            _lastLevelEmit = now
        }
        let stillCurrent = _isActive && _sessionId == session
        lock.unlock()
        guard shouldEmitLevel, stillCurrent, let levelHandler else { return }
        levelHandler(PCMConversion.normalizedLevel(samples))
    }

    // MARK: - AVAudioSession notifications

    private func handleInterruption(_ notification: Notification) {
        guard let raw = notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
              let type = AVAudioSession.InterruptionType(rawValue: raw)
        else { return }

        switch type {
        case .began:
            lock.lock()
            let active = _isActive
            if active {
                _interrupted = true
            }
            lock.unlock()
            guard active else { return }
            Task { [weak self] in
                guard let self else { return }
                await self.stop()
                self.notifyInterruptionBegan()
            }
        case .ended:
            lock.lock()
            let wasInterrupted = _interrupted
            _interrupted = false
            let callback = _onInterruptionEnded
            lock.unlock()
            if wasInterrupted {
                callback?()
            }
        @unknown default:
            break
        }
    }

    private func notifyInterruptionBegan() {
        lock.lock()
        let callback = _onInterruptionBegan
        lock.unlock()
        callback?()
    }

    private func handleRouteChange(_ notification: Notification) {
        guard let raw = notification.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt,
              let reason = AVAudioSession.RouteChangeReason(rawValue: raw)
        else { return }

        switch reason {
        case .newDeviceAvailable,
             .oldDeviceUnavailable,
             .routeConfigurationChange,
             .override,
             .categoryChange:
            lock.lock()
            let active = _isActive
            let mode = _mode
            let session = _sessionId
            lock.unlock()
            guard active, let mode else { return }
            Task { [weak self] in
                guard let self else { return }
                // 仅当通知后没有新的 start 覆盖时才重启，避免路由回调打断刚发起的采集。
                guard self.stopCapture(expectedSession: session) else { return }
                do {
                    try await self.start(mode: mode)
                } catch {
                    // 路由切换后重启失败保持停止态，由会话层下次动作重新尝试。
                }
            }
        default:
            break
        }
    }
}
