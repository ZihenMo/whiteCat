import Foundation
import Observation
import BaiMaoCore

/// 全局应用模型：服务器配置持久化、REST/WS 客户端与 Toast 中心。
@Observable
public final class AppModel {
    public let serverConfigStore: ServerConfigStore
    public private(set) var serverConfig: ServerConfig
    public let api: APIClient
    public let socket: BaiMaoSocket
    public let toast: ToastCenter
    private let baseURLHolder: ServerBaseURLHolder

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
        self.api = APIClient(baseURLProvider: { holder.current })
        if let sessionConfiguration {
            self.socket = BaiMaoSocket(sessionConfiguration: sessionConfiguration)
        } else {
            self.socket = BaiMaoSocket()
        }
        self.toast = ToastCenter()
    }

    public var currentBaseURL: URL {
        baseURLHolder.current
    }

    /// 校验并持久化服务器地址；成功时新的 baseURL 立即对 APIClient 生效。
    @discardableResult
    public func updateServerBaseURL(_ raw: String) -> Result<Void, Error> {
        do {
            let normalized = try serverConfigStore.update(baseURLString: raw)
            if let url = try? normalized.normalizedURL {
                serverConfig = normalized
                baseURLHolder.update(url)
            }
            return .success(())
        } catch {
            return .failure(error)
        }
    }

    /// 启动时读取持久化的服务器配置；本票不自动连接 WebSocket（由 T-013 会话层负责）。
    public func bootstrap() {
        let config = serverConfigStore.loadValidated()
        serverConfig = config
        if let url = try? config.normalizedURL {
            baseURLHolder.update(url)
        }
    }
}
