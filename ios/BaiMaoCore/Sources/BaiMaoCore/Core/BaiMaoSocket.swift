import Foundation

/// 会话层可注入的 WebSocket 传输协议（T-013 可用假实现替换）。
public protocol SocketTransport: AnyObject {
    func connect(baseURL: URL)
    func disconnect()
    func sendJSON(_ command: SocketCommand)
    func sendBinary(_ data: Data)
    var events: AsyncStream<WSMessage> { get }
    var connectionState: SocketConnectionState { get }
    var onConnectionChange: ((Bool) -> Void)? { get set }
}

/// 基于 URLSessionWebSocketTask 的 WebSocket 客户端：事件流、命令发送与断线自动重连。
public final class BaiMaoSocket: NSObject, SocketTransport, @unchecked Sendable {
    public private(set) var connectionState: SocketConnectionState = .disconnected
    public var onConnectionChange: ((Bool) -> Void)?
    public var events: AsyncStream<WSMessage> { eventStream }
    public let reconnectDelay: TimeInterval

    private let eventStream: AsyncStream<WSMessage>
    private let continuation: AsyncStream<WSMessage>.Continuation
    private let lock = NSLock()
    private var machine: SocketConnectionMachine
    private var webSocketTask: URLSessionWebSocketTask?
    private var lastBaseURL: URL?
    private var reconnectWorkItem: DispatchWorkItem?
    private var session: URLSession!

    public init(
        reconnectDelay: TimeInterval = 2.0,
        sessionConfiguration: URLSessionConfiguration = .default
    ) {
        let streamPair = AsyncStream<WSMessage>.makeStream()
        self.eventStream = streamPair.stream
        self.continuation = streamPair.continuation
        self.reconnectDelay = reconnectDelay
        self.machine = SocketConnectionMachine(reconnectDelay: reconnectDelay)
        super.init()
        self.session = URLSession(configuration: sessionConfiguration, delegate: self, delegateQueue: nil)
    }

    deinit {
        reconnectWorkItem?.cancel()
        webSocketTask?.cancel(with: .goingAway, reason: nil)
        session?.invalidateAndCancel()
        continuation.finish()
    }

    public func connect(baseURL: URL) {
        lock.lock()
        reconnectWorkItem?.cancel()
        reconnectWorkItem = nil
        lastBaseURL = baseURL
        let transition = machine.transition(for: .connectRequested)
        connectionState = transition.state
        lock.unlock()

        let wsURL = ServerConfig().webSocketURL(for: baseURL)
        let task = session.webSocketTask(with: wsURL)
        lock.lock()
        webSocketTask = task
        lock.unlock()

        task.resume()
        receiveLoop(task: task)
    }

    public func disconnect() {
        lock.lock()
        reconnectWorkItem?.cancel()
        reconnectWorkItem = nil
        let transition = machine.transition(for: .disconnectRequested)
        connectionState = transition.state
        let task = webSocketTask
        webSocketTask = nil
        lastBaseURL = nil
        lock.unlock()

        task?.cancel(with: .goingAway, reason: nil)
        if let notify = transition.notifyOnline {
            notifyConnection(notify)
        }
    }

    public func sendJSON(_ command: SocketCommand) {
        lock.lock()
        let task = webSocketTask
        let state = connectionState
        lock.unlock()
        guard state == .connected, let task else { return }
        guard let data = try? JSONEncoder().encode(command),
              let text = String(data: data, encoding: .utf8)
        else { return }
        task.send(.string(text)) { _ in }
    }

    public func sendBinary(_ data: Data) {
        lock.lock()
        let task = webSocketTask
        let state = connectionState
        lock.unlock()
        guard state == .connected, let task else { return }
        task.send(.data(data)) { _ in }
    }

    // MARK: - Receiving

    private func receiveLoop(task: URLSessionWebSocketTask) {
        task.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case .success(let message):
                switch message {
                case .string(let text):
                    if let parsed = WSMessage.decode(fromText: text) {
                        self.continuation.yield(parsed)
                    }
                case .data(let data):
                    if let parsed = WSMessage.decode(from: data) {
                        self.continuation.yield(parsed)
                    }
                @unknown default:
                    break
                }
                self.receiveLoop(task: task)
            case .failure:
                self.handleTermination(task: task, event: .failed)
            }
        }
    }

    // MARK: - Lifecycle

    private func handleOpened(task: URLSessionWebSocketTask) {
        lock.lock()
        guard webSocketTask === task else {
            lock.unlock()
            return
        }
        let transition = machine.transition(for: .opened)
        connectionState = transition.state
        let notify = transition.notifyOnline
        lock.unlock()

        if let notify {
            notifyConnection(notify)
        }
    }

    private func handleTermination(task: URLSessionWebSocketTask, event: SocketLifecycleEvent) {
        lock.lock()
        guard webSocketTask === task else {
            lock.unlock()
            return
        }
        webSocketTask = nil
        let transition = machine.transition(for: event)
        connectionState = transition.state
        let notify = transition.notifyOnline
        let shouldReconnect = transition.shouldReconnect
        let delay = transition.reconnectDelay ?? reconnectDelay
        lock.unlock()

        if let notify {
            notifyConnection(notify)
        }
        if shouldReconnect {
            scheduleReconnect(after: delay)
        }
    }

    private func scheduleReconnect(after delay: TimeInterval) {
        lock.lock()
        guard !machine.manualDisconnect, lastBaseURL != nil else {
            lock.unlock()
            return
        }
        reconnectWorkItem?.cancel()
        let item = DispatchWorkItem { [weak self] in
            self?.reconnectIfNeeded()
        }
        reconnectWorkItem = item
        lock.unlock()
        DispatchQueue.global().asyncAfter(deadline: .now() + delay, execute: item)
    }

    private func reconnectIfNeeded() {
        lock.lock()
        let baseURL = lastBaseURL
        let manual = machine.manualDisconnect
        reconnectWorkItem = nil
        lock.unlock()
        guard !manual, let baseURL else { return }
        connect(baseURL: baseURL)
    }

    private func notifyConnection(_ online: Bool) {
        DispatchQueue.main.async { [weak self] in
            self?.onConnectionChange?(online)
        }
    }
}

extension BaiMaoSocket: URLSessionWebSocketDelegate {
    public func urlSession(
        _ session: URLSession,
        webSocketTask: URLSessionWebSocketTask,
        didOpenWithProtocol protocol: String?
    ) {
        handleOpened(task: webSocketTask)
    }

    public func urlSession(
        _ session: URLSession,
        webSocketTask: URLSessionWebSocketTask,
        didCloseWith closeCode: URLSessionWebSocketTask.CloseCode,
        reason: Data?
    ) {
        handleTermination(task: webSocketTask, event: .closed)
    }

    public func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard error != nil, let wsTask = task as? URLSessionWebSocketTask else { return }
        handleTermination(task: wsTask, event: .failed)
    }
}
