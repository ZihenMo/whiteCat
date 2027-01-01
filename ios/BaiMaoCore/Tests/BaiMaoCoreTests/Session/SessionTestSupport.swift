import Foundation
import XCTest
@testable import BaiMaoCore

struct TestLocalizedError: LocalizedError, Equatable {
    let message: String
    var errorDescription: String? { message }
}

final class TestLog {
    private(set) var entries: [String] = []

    func append(_ entry: String) {
        entries.append(entry)
    }

    func clear() {
        entries.removeAll()
    }
}

final class ToastLog {
    private(set) var items: [(message: String, duration: TimeInterval)] = []

    func add(_ message: String, _ duration: TimeInterval) {
        items.append((message, duration))
    }

    var messages: [String] { items.map(\.message) }

    func clear() {
        items.removeAll()
    }
}

final class URLBox {
    var url: URL

    init(_ url: URL) {
        self.url = url
    }
}

final class FakeTransport: SocketTransport {
    let stream: AsyncStream<WSMessage>
    let continuation: AsyncStream<WSMessage>.Continuation
    var connectionState: SocketConnectionState = .disconnected
    var onConnectionChange: ((Bool) -> Void)?
    var commands: [SocketCommand] = []
    var binaryFrames: [Data] = []
    var connectedURLs: [URL] = []
    var disconnectCount = 0
    private let log: TestLog?

    var events: AsyncStream<WSMessage> { stream }

    init(log: TestLog? = nil) {
        let pair = AsyncStream<WSMessage>.makeStream()
        self.stream = pair.stream
        self.continuation = pair.continuation
        self.log = log
    }

    func connect(baseURL: URL) {
        connectedURLs.append(baseURL)
        connectionState = .connecting
        log?.append("connect:\(baseURL.absoluteString)")
    }

    func disconnect() {
        disconnectCount += 1
        connectionState = .disconnected
        log?.append("disconnect")
    }

    func sendJSON(_ command: SocketCommand) {
        guard connectionState == .connected else { return }
        commands.append(command)
        log?.append("cmd:\(command.type)")
    }

    func sendBinary(_ data: Data) {
        guard connectionState == .connected else { return }
        binaryFrames.append(data)
        log?.append("binary:\(data.count)")
    }

    func emit(_ message: WSMessage) {
        continuation.yield(message)
    }

    func emit(event: String, json: String = "{}") {
        if let message = WSMessage.decode(fromText: "{\"event\":\"\(event)\",\"data\":\(json)}") {
            continuation.yield(message)
        }
    }

    func fireConnection(_ online: Bool) {
        connectionState = online ? .connected : .disconnected
        onConnectionChange?(online)
    }

    func reset() {
        commands.removeAll()
        binaryFrames.removeAll()
    }

    deinit {
        continuation.finish()
    }
}

final class FakeAudio: AudioCaptureControlling {
    var isActive: Bool = false
    var currentMode: CaptureMode?
    var onPCM: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var onInterruptionBegan: (() -> Void)?
    var onInterruptionEnded: (() -> Void)?
    var startError: Error?
    var startDelayNanoseconds: UInt64 = 0
    var startedModes: [CaptureMode] = []
    var stopCount = 0
    private let log: TestLog?

    init(log: TestLog? = nil) {
        self.log = log
    }

    func start(mode: CaptureMode) async throws {
        log?.append("audio.start:\(mode == .ptt ? "ptt" : "stream")")
        if startDelayNanoseconds > 0 {
            try? await Task.sleep(nanoseconds: startDelayNanoseconds)
        }
        if let startError {
            throw startError
        }
        startedModes.append(mode)
        currentMode = mode
        isActive = true
    }

    func stop() async {
        log?.append("audio.stop")
        stopCount += 1
        isActive = false
        currentMode = nil
    }
}

final class FakeAPI: SessionAPI {
    var interruptResult = PlaybackControlResult()
    var interruptError: Error?
    var interruptPlaybackCallCount = 0

    var settingsResult = SettingsDTO()
    var settingsError: Error?
    var fetchSettingsCallCount = 0

    func interruptPlayback() async throws -> PlaybackControlResult {
        interruptPlaybackCallCount += 1
        if let interruptError { throw interruptError }
        return interruptResult
    }

    func fetchSettingsSnapshot() async throws -> SettingsDTO {
        fetchSettingsCallCount += 1
        if let settingsError { throw settingsError }
        return settingsResult
    }
}

@MainActor
final class SessionHarness {
    let transport: FakeTransport
    let api: FakeAPI
    let audio: FakeAudio
    let log: TestLog
    let toasts: ToastLog
    let urlBox: URLBox
    let store: SessionStore

    init(baseURLString: String = "http://win-desk.local:8686") {
        let log = TestLog()
        let toasts = ToastLog()
        let url = URL(string: baseURLString)!
        let box = URLBox(url)
        let transport = FakeTransport(log: log)
        transport.connectionState = .connected
        let api = FakeAPI()
        let audio = FakeAudio(log: log)
        self.log = log
        self.toasts = toasts
        self.urlBox = box
        self.transport = transport
        self.api = api
        self.audio = audio
        self.store = SessionStore(
            transport: transport,
            api: api,
            audio: audio,
            baseURLProvider: { box.url },
            toast: { message, duration in toasts.add(message, duration) }
        )
    }

    func message(_ event: String, _ json: String = "{}") -> WSMessage {
        let text = "{\"event\":\"\(event)\",\"data\":\(json)}"
        return WSMessage.decode(fromText: text)!
    }

    func send(_ event: String, _ json: String = "{}") async {
        await store.handle(message(event, json))
    }

    func clearLog() {
        log.clear()
    }

    /// 走用户路径（按住说话松手后启动 stream 失败）把 handsFreeWake 置为 false，再清理记录。
    func turnHandsFreeOff() async {
        await store.orbPressBegan()
        audio.startError = TestLocalizedError(message: "测试启动失败")
        await store.orbPressEnded()
        audio.startError = nil
        clearLog()
        toasts.clear()
        transport.reset()
    }
}

@MainActor
func waitUntil(
    timeout: TimeInterval = 1.5,
    _ condition: @MainActor () -> Bool,
    file: StaticString = #filePath,
    line: UInt = #line
) async {
    let deadline = Date().addingTimeInterval(timeout)
    while !condition() && Date() < deadline {
        await Task.yield()
        try? await Task.sleep(nanoseconds: 5_000_000)
    }
    XCTAssertTrue(condition(), "等待条件超时", file: file, line: line)
}
