import Foundation
import Observation
import BaiMaoCore

/// 全局应用模型：服务器配置持久化、REST/WS 客户端、会话层与 Toast 中心。
@MainActor
@Observable
public final class AppModel {
    public let serverConfigStore: ServerConfigStore
    public private(set) var serverConfig: ServerConfig
    public let api: APIClient
    public let socket: BaiMaoSocket
    public let toast: ToastCenter
    public let session: SessionStore
    @ObservationIgnored private let baseURLHolder: ServerBaseURLHolder
    @ObservationIgnored private var hasConnectedSession = false

    public init(
        serverConfigStore: ServerConfigStore = UserDefaultsServerConfigStore(),
        sessionConfiguration: URLSessionConfiguration? = nil
    ) {
        self.serverConfigStore = serverConfigStore
        let loaded = serverConfigStore.load()
        let resolvedBase = (try? ServerConfig.normalizedBaseURL(from: loaded.baseURLString))
            ?? (try! ServerConfig.normalizedBaseURL(from: ServerConfig.defaultBaseURLString))
        let holder = ServerBaseURLHolder(url: resolvedBase)
        self.baseURLHolder = holder
        self.serverConfig = ServerConfig(baseURLString: resolvedBase.absoluteString)
        let apiClient = APIClient(baseURLProvider: { holder.current })
        self.api = apiClient
        let socketClient: BaiMaoSocket
        if let sessionConfiguration {
            socketClient = BaiMaoSocket(sessionConfiguration: sessionConfiguration)
        } else {
            socketClient = BaiMaoSocket()
        }
        self.socket = socketClient
        let toastCenter = ToastCenter()
        self.toast = toastCenter
        self.session = SessionStore(
            transport: socketClient,
            api: apiClient,
            audio: AudioCaptureService(),
            baseURLProvider: { holder.current },
            toast: { [weak toastCenter] message, duration in
                toastCenter?.show(message, duration: duration)
            }
        )
    }

    public var currentBaseURL: URL {
        baseURLHolder.current
    }

    /// 校验并持久化服务器地址；成功时新的 baseURL 立即对 APIClient 生效并重连会话。
    @discardableResult
    public func updateServerBaseURL(_ raw: String) -> Result<Void, Error> {
        do {
            let normalized = try serverConfigStore.update(baseURLString: raw)
            if let url = try? normalized.normalizedURL {
                serverConfig = normalized
                baseURLHolder.update(url)
                session.reconnect()
            }
            return .success(())
        } catch {
            return .failure(error)
        }
    }

    /// 启动时读取持久化的服务器配置并连接会话；重复调用幂等。
    public func bootstrap() {
        let config = serverConfigStore.loadValidated()
        serverConfig = config
        if let url = try? config.normalizedURL {
            baseURLHolder.update(url)
        }
        if !hasConnectedSession {
            hasConnectedSession = true
            session.connect()
        }
    }
}
