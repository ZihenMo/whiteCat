import XCTest
@testable import BaiMaoCore

final class ServerConfigTests: XCTestCase {
    func testDefaultBaseURL() {
        let config = ServerConfig()
        XCTAssertEqual(config.baseURLString, "http://win-desk.local:8686")
        XCTAssertEqual(ServerConfig.defaultBaseURLString, "http://win-desk.local:8686")
    }

    func testNormalizedURLAddsSchemeAndPortAndTrimsWhitespaceAndSlash() throws {
        XCTAssertEqual(
            try ServerConfig.normalizedBaseURL(from: "  win-desk.local  ").absoluteString,
            "http://win-desk.local:8686"
        )
        XCTAssertEqual(
            try ServerConfig.normalizedBaseURL(from: "192.168.1.10/").absoluteString,
            "http://192.168.1.10:8686"
        )
        XCTAssertEqual(
            try ServerConfig.normalizedBaseURL(from: "http://win-desk.local:8686/").absoluteString,
            "http://win-desk.local:8686"
        )
        XCTAssertEqual(
            try ServerConfig.normalizedBaseURL(from: "https://win-desk.local:8443/").absoluteString,
            "https://win-desk.local:8443"
        )
    }

    func testNormalizedURLKeepsPathPrefix() throws {
        XCTAssertEqual(
            try ServerConfig.normalizedBaseURL(from: "https://example.com:8443/prefix/").absoluteString,
            "https://example.com:8443/prefix"
        )
        XCTAssertEqual(
            try ServerConfig.normalizedBaseURL(from: "http://example.com/prefix/").absoluteString,
            "http://example.com:8686/prefix"
        )
    }

    func testNormalizedURLRejectsEmptyInputWithChineseMessage() {
        XCTAssertThrowsError(try ServerConfig.normalizedBaseURL(from: "   \n")) { error in
            guard let configError = error as? ServerConfigError else {
                return XCTFail("期望 ServerConfigError，实际 \(error)")
            }
            XCTAssertEqual(configError, .empty)
            XCTAssertEqual(configError.errorDescription, "服务器地址不能为空")
        }
    }

    func testNormalizedURLRejectsUnsupportedScheme() {
        XCTAssertThrowsError(try ServerConfig.normalizedBaseURL(from: "ftp://win-desk.local:8686")) { error in
            guard let configError = error as? ServerConfigError else {
                return XCTFail("期望 ServerConfigError，实际 \(error)")
            }
            if case .unsupportedScheme = configError {
                XCTAssertTrue(configError.errorDescription?.contains("仅支持 http 或 https") == true)
            } else {
                XCTFail("期望 unsupportedScheme，实际 \(configError)")
            }
        }
    }

    func testNormalizedURLRejectsInvalidPort() {
        for raw in ["http://win-desk.local:abc", "http://win-desk.local:0", "http://win-desk.local:70000", "http://win-desk.local:"] {
            XCTAssertThrowsError(try ServerConfig.normalizedBaseURL(from: raw), "应拒绝 \(raw)") { error in
                guard let configError = error as? ServerConfigError else {
                    return XCTFail("期望 ServerConfigError，实际 \(error)")
                }
                switch configError {
                case .invalidPort:
                    XCTAssertTrue(configError.errorDescription?.contains("端口") == true)
                default:
                    XCTFail("\(raw) 期望 invalidPort，实际 \(configError)")
                }
            }
        }
    }

    func testNormalizedURLRejectsMissingHost() {
        XCTAssertThrowsError(try ServerConfig.normalizedBaseURL(from: "http://")) { error in
            guard let configError = error as? ServerConfigError else {
                return XCTFail("期望 ServerConfigError，实际 \(error)")
            }
            switch configError {
            case .missingHost, .invalidURL:
                XCTAssertNotNil(configError.errorDescription)
            default:
                XCTFail("期望 missingHost，实际 \(configError)")
            }
        }
    }

    func testWebSocketURLConversion() {
        let config = ServerConfig()
        let httpURL = URL(string: "http://win-desk.local:8686")!
        XCTAssertEqual(config.webSocketURL(for: httpURL).absoluteString, "ws://win-desk.local:8686/ws/client")

        let httpsURL = URL(string: "https://win-desk.local:8443")!
        XCTAssertEqual(config.webSocketURL(for: httpsURL).absoluteString, "wss://win-desk.local:8443/ws/client")

        let prefixed = URL(string: "https://example.com:8443/prefix")!
        XCTAssertEqual(config.webSocketURL(for: prefixed).absoluteString, "wss://example.com:8443/prefix/ws/client")
    }

    func testHTTPSURLJoining() throws {
        let config = ServerConfig(baseURLString: "http://192.168.1.10:8686")
        XCTAssertEqual(try config.httpURL(path: "/api/tracks").absoluteString, "http://192.168.1.10:8686/api/tracks")
        XCTAssertEqual(try config.httpURL(path: "api/health").absoluteString, "http://192.168.1.10:8686/api/health")

        let prefixedConfig = ServerConfig(baseURLString: "https://example.com:8443/prefix")
        XCTAssertEqual(
            try prefixedConfig.httpURL(path: "/api/settings").absoluteString,
            "https://example.com:8443/prefix/api/settings"
        )

        let base = URL(string: "http://win-desk.local:8686")!
        XCTAssertEqual(
            ServerConfig.httpURL(baseURL: base, path: "/ws/client").absoluteString,
            "http://win-desk.local:8686/ws/client"
        )
    }

    func testUserDefaultsStoreRoundTripAndReset() {
        let suiteName = "BaiMaoCoreTests.ServerConfig.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let store = UserDefaultsServerConfigStore(defaults: defaults)
        XCTAssertEqual(store.load().baseURLString, ServerConfig.defaultBaseURLString)

        store.save(ServerConfig(baseURLString: "http://192.168.1.20:8686"))
        XCTAssertEqual(
            defaults.string(forKey: "baimao.server_base_url"),
            "http://192.168.1.20:8686"
        )
        XCTAssertEqual(store.load().baseURLString, "http://192.168.1.20:8686")
        XCTAssertEqual(UserDefaultsServerConfigStore.key, "baimao.server_base_url")

        store.resetToDefault()
        XCTAssertNil(defaults.string(forKey: "baimao.server_base_url"))
        XCTAssertEqual(store.load().baseURLString, ServerConfig.defaultBaseURLString)
    }

    func testStoreUpdatePersistsNormalizedConfigAndRejectsInvalidInput() {
        let suiteName = "BaiMaoCoreTests.ServerConfig.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }
        let store = UserDefaultsServerConfigStore(defaults: defaults)

        let updated = try? store.update(baseURLString: "  192.168.1.30/ ")
        XCTAssertEqual(updated?.baseURLString, "http://192.168.1.30:8686")
        XCTAssertEqual(store.load().baseURLString, "http://192.168.1.30:8686")

        XCTAssertThrowsError(try store.update(baseURLString: "   ")) { error in
            XCTAssertEqual(error as? ServerConfigError, .empty)
        }
        // 校验失败不得覆盖已保存的合法地址。
        XCTAssertEqual(store.load().baseURLString, "http://192.168.1.30:8686")
    }

    func testLoadValidatedFallsBackToDefaultWhenStoredValueIsInvalid() {
        let suiteName = "BaiMaoCoreTests.ServerConfig.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }
        let store = UserDefaultsServerConfigStore(defaults: defaults)
        defaults.set("ftp://broken.example", forKey: "baimao.server_base_url")

        let validated = store.loadValidated()
        XCTAssertEqual(validated.baseURLString, ServerConfig.defaultBaseURLString)
        XCTAssertEqual(store.load().baseURLString, ServerConfig.defaultBaseURLString)

        defaults.set("192.168.1.40", forKey: "baimao.server_base_url")
        XCTAssertEqual(store.loadValidated().baseURLString, "http://192.168.1.40:8686")
    }

    func testBaseURLHolderUpdatesThreadSafely() {
        let holder = ServerBaseURLHolder(url: URL(string: "http://one.local:8686")!)
        XCTAssertEqual(holder.current.absoluteString, "http://one.local:8686")
        holder.update(URL(string: "http://two.local:8686")!)
        XCTAssertEqual(holder.current.absoluteString, "http://two.local:8686")
    }
}
