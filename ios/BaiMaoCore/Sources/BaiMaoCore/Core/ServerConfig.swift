import Foundation

/// 服务器地址校验与归一化失败的显式错误，原因使用中文便于前端直接展示。
public enum ServerConfigError: Error, LocalizedError, Equatable {
    case empty
    case unsupportedScheme(String)
    case missingHost
    case invalidURL(String)
    case invalidPort(String)

    public var errorDescription: String? {
        switch self {
        case .empty:
            return "服务器地址不能为空"
        case .unsupportedScheme(let scheme):
            return "仅支持 http 或 https 协议的服务器地址（当前：\(scheme)）"
        case .missingHost:
            return "服务器地址缺少主机名"
        case .invalidURL(let raw):
            return "服务器地址格式不正确：\(raw)"
        case .invalidPort(let detail):
            return "服务器端口不合法：\(detail)"
        }
    }
}

/// 服务器连接配置：负责默认地址、地址归一化、REST 与 WebSocket URL 推导。
public struct ServerConfig: Equatable, Sendable {
    public static let defaultBaseURLString = "http://win-desk.local:8686"
    public static let defaultPort = 8686
    public static let webSocketPath = "/ws/client"

    public var baseURLString: String

    public init(baseURLString: String = ServerConfig.defaultBaseURLString) {
        self.baseURLString = baseURLString
    }

    /// 归一化地址：去空白、缺 scheme 默认 http://、缺端口默认 8686、去尾部 /，仅接受 http/https。
    public static func normalizedBaseURL(from raw: String) throws -> URL {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { throw ServerConfigError.empty }

        let withScheme: String
        if let schemeRange = trimmed.range(of: "://") {
            let scheme = String(trimmed[..<schemeRange.lowerBound]).lowercased()
            guard scheme == "http" || scheme == "https" else {
                throw ServerConfigError.unsupportedScheme(scheme)
            }
            withScheme = trimmed
        } else {
            withScheme = "http://" + trimmed
        }

        let explicitPort = try parseExplicitPort(from: withScheme)

        guard var components = URLComponents(string: withScheme) else {
            throw ServerConfigError.invalidURL(raw)
        }
        guard let scheme = components.scheme?.lowercased(), scheme == "http" || scheme == "https" else {
            throw ServerConfigError.unsupportedScheme(components.scheme ?? "")
        }
        guard let host = components.host, !host.isEmpty else {
            throw ServerConfigError.missingHost
        }

        if let port = explicitPort {
            guard port >= 1 && port <= 65535 else {
                throw ServerConfigError.invalidPort("端口需在 1-65535 之间（当前：\(port)）")
            }
            components.port = port
        } else {
            components.port = defaultPort
        }

        components.path = normalizedPath(components.path)
        components.query = nil
        components.fragment = nil
        components.user = nil
        components.password = nil

        guard let url = components.url else {
            throw ServerConfigError.invalidURL(raw)
        }
        return url
    }

    public var normalizedURL: URL {
        get throws {
            try ServerConfig.normalizedBaseURL(from: baseURLString)
        }
    }

    /// 从 http(s) 基础地址推导 WebSocket 地址（http→ws、https→wss），保留路径前缀并追加 /ws/client。
    public func webSocketURL(for baseURL: URL) -> URL {
        guard var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false) else {
            return baseURL
        }
        switch (components.scheme ?? "http").lowercased() {
        case "https", "wss":
            components.scheme = "wss"
        default:
            components.scheme = "ws"
        }
        let basePath = ServerConfig.normalizedPath(components.path)
        components.path = ServerConfig.appendPath(basePath: basePath, path: ServerConfig.webSocketPath)
        components.query = nil
        components.fragment = nil
        return components.url ?? baseURL
    }

    /// 由当前服务器配置拼接 REST 请求地址（含路径前缀）。
    public func httpURL(path: String) throws -> URL {
        let base = try ServerConfig.normalizedBaseURL(from: baseURLString)
        return ServerConfig.httpURL(baseURL: base, path: path)
    }

    /// 由给定基础地址拼接 REST 请求地址（含路径前缀）。
    public static func httpURL(baseURL: URL, path: String) -> URL {
        guard var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false) else {
            return baseURL
        }
        components.path = appendPath(basePath: components.path, path: path)
        components.query = nil
        components.fragment = nil
        return components.url ?? baseURL
    }

    /// 拼接基路径与附加路径，兼容尾部斜杠与前导斜杠。
    public static func appendPath(basePath: String, path: String) -> String {
        let trimmedBase = basePath.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        var trimmedPath = path.trimmingCharacters(in: .whitespacesAndNewlines)
        while trimmedPath.hasPrefix("/") {
            trimmedPath.removeFirst()
        }
        var result = ""
        if !trimmedBase.isEmpty {
            result += "/" + trimmedBase
        }
        if !trimmedPath.isEmpty {
            result += "/" + trimmedPath
        }
        return result
    }

    private static func normalizedPath(_ path: String) -> String {
        var trimmed = path
        while trimmed.hasSuffix("/") {
            trimmed.removeLast()
        }
        if trimmed == "/" {
            return ""
        }
        return trimmed
    }

    /// 从 authority 中提取显式端口；无端口返回 nil，非法端口抛中文错误。
    private static func parseExplicitPort(from urlString: String) throws -> Int? {
        guard let schemeRange = urlString.range(of: "://") else { return nil }
        let afterScheme = urlString[schemeRange.upperBound...]
        let authorityEnd = afterScheme.firstIndex(where: { $0 == "/" || $0 == "?" || $0 == "#" }) ?? afterScheme.endIndex
        var authority = String(afterScheme[..<authorityEnd])

        if let atIndex = authority.lastIndex(of: "@") {
            authority = String(authority[authority.index(after: atIndex)...])
        }
        if authority.isEmpty {
            throw ServerConfigError.missingHost
        }

        let portText: String?
        if authority.hasPrefix("[") {
            guard let closing = authority.firstIndex(of: "]") else {
                throw ServerConfigError.invalidURL(urlString)
            }
            let remainder = authority[authority.index(after: closing)...]
            if remainder.hasPrefix(":") {
                portText = String(remainder.dropFirst())
            } else {
                portText = nil
            }
        } else if let colonIndex = authority.lastIndex(of: ":") {
            portText = String(authority[authority.index(after: colonIndex)...])
        } else {
            portText = nil
        }

        guard let portText else { return nil }
        guard !portText.isEmpty, portText.allSatisfy({ $0.isNumber }), let port = Int(portText) else {
            throw ServerConfigError.invalidPort("端口必须为数字（当前：\(portText)）")
        }
        return port
    }
}

/// 服务器配置持久化接口。
public protocol ServerConfigStore {
    func load() -> ServerConfig
    func save(_ config: ServerConfig)
    func resetToDefault()
}

/// UserDefaults 持久化实现，键固定为 baimao.server_base_url。
public final class UserDefaultsServerConfigStore: ServerConfigStore, @unchecked Sendable {
    public static let key = "baimao.server_base_url"

    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func load() -> ServerConfig {
        let raw = defaults.string(forKey: Self.key)?.trimmingCharacters(in: .whitespacesAndNewlines)
        if let raw, !raw.isEmpty {
            return ServerConfig(baseURLString: raw)
        }
        return ServerConfig()
    }

    public func save(_ config: ServerConfig) {
        defaults.set(config.baseURLString, forKey: Self.key)
    }

    public func resetToDefault() {
        defaults.removeObject(forKey: Self.key)
    }
}

public extension ServerConfigStore {
    /// 校验并保存服务器地址；校验失败不写入并抛出中文错误，成功返回归一化后的配置。
    @discardableResult
    func update(baseURLString raw: String) throws -> ServerConfig {
        let url = try ServerConfig.normalizedBaseURL(from: raw)
        let config = ServerConfig(baseURLString: url.absoluteString)
        save(config)
        return config
    }

    /// 读取持久化地址并归一化；若存储值非法则回退默认地址并写回。
    func loadValidated() -> ServerConfig {
        let loaded = load()
        if let url = try? ServerConfig.normalizedBaseURL(from: loaded.baseURLString) {
            return ServerConfig(baseURLString: url.absoluteString)
        }
        let fallback = ServerConfig()
        save(fallback)
        return fallback
    }
}

/// 线程安全的基础地址容器，供 APIClient 闭包读取在运行期被更新的服务器地址。
public final class ServerBaseURLHolder: @unchecked Sendable {
    private let lock = NSLock()
    private var url: URL

    public init(url: URL) {
        self.url = url
    }

    public var current: URL {
        lock.lock()
        defer { lock.unlock() }
        return url
    }

    public func update(_ newURL: URL) {
        lock.lock()
        url = newURL
        lock.unlock()
    }
}
