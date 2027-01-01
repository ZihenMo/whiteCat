# iOS 原生 App 架构与契约

本文档是 iOS 原生化的公共契约：目录归属、分层约定、网络与 ATS 决策、自动签名、测试命令与禁止事项。后续票只修改各自拥有的目录，不得改动公共契约或本票基础设施语义。

## 1. 目录契约与票归属

```text
ios/
├── project.yml                      # 唯一工程真源（XcodeGen）；禁止提交 BaiMao.xcodeproj
├── Config/Signing.xcconfig          # 自动签名（CODE_SIGN_STYLE / DEVELOPMENT_TEAM）
├── scripts/{test,build,verify_signing}.sh
├── docs/                            # 本目录文档（各 feature 文档归对应票）
├── BaiMaoCore/
│   ├── Package.swift                # swift-tools-version 5.9；platforms iOS 17 / macOS 14；零外部依赖
│   ├── Sources/BaiMaoCore/Core/     # 本票（T-012）基础设施与共享 DTO
│   ├── Sources/BaiMaoCore/Session/  # T-013
│   ├── Sources/BaiMaoCore/<Feature>/# T-014 ~ T-019 各自拥有
│   └── Tests/BaiMaoCoreTests/{Core,Session,<Feature>}/
└── BaiMaoApp/Sources/
    ├── App/                         # BaiMaoApp.swift、RootView.swift、AppModel.swift（T-013 扩展 AppModel）
    ├── UI/                          # Theme、ToastCenter/ToastOverlay 等共享 UI（T-012）
    ├── Resources/                   # Info.plist、Assets.xcassets
    ├── Session/                     # T-013
    └── Features/<Feature>/          # T-014 ~ T-019 替换本票占位视图
```

### 各票所有权

| 票 | 拥有目录 | 说明 |
| --- | --- | --- |
| T-012（本票） | `BaiMaoCore/Sources/BaiMaoCore/Core/**`、`Tests/.../Core/**`、`BaiMaoApp/Sources/App/**`（初始）、`UI/**`、`Resources/**`、`Features/*/占位文件`、`scripts/**`、`project.yml`、`Config/**`、`ios/docs/architecture.md` 与各文档桩 | 工程骨架、自动签名、网络与协议基础层、共享 DTO、五 Tab 外壳 |
| T-013 | `BaiMaoApp/Sources/Session/**`、`BaiMaoCore/Sources/BaiMaoCore/Session/**`、`Tests/.../Session/**`、`ios/docs/session.md`；扩展 `AppModel.swift` 增加 `session` 会话层 | 语音采集、PTT、实时流、会话状态机 |
| T-014 | `Features/Home/**`、`BaiMaoCore/Sources/BaiMaoCore/Home/**`、`Tests/.../Home/**`、`docs/home.md` | 遥控台 |
| T-015 | `Features/Library/**`、`BaiMaoCore/Sources/BaiMaoCore/Library/**`、`Tests/.../Library/**`、`docs/library.md` | 磨耳朵清单与曲库管理 |
| T-016 | `Features/LibraryImport/**`（或与 T-015 约定的 `Features/Library/` 子目录）、`BaiMaoCore/Sources/BaiMaoCore/LibraryImport/**`、`Tests/.../LibraryImport/**`、`docs/library-import.md` | 磨耳朵在线获取 |
| T-017 | `Features/Animals/**`、`BaiMaoCore/Sources/BaiMaoCore/Animals/**`、`Tests/.../Animals/**`、`docs/animals.md` | 动物园 |
| T-018 | `Features/Moments/**`、`BaiMaoCore/Sources/BaiMaoCore/Moments/**`、`Tests/.../Moments/**`、`docs/moments.md` | 留声机 |
| T-019 | `Features/Settings/**`、`BaiMaoCore/Sources/BaiMaoCore/Settings/**`、`Tests/.../Settings/**`、`docs/settings.md` | 设置 |

- `project.yml` 的 `sources` 指向 `BaiMaoApp/Sources` 目录级纳入，后续票新增 Swift 文件无需修改 `project.yml`。
- `BaiMaoCore` 的 SwiftPM target path 为 `Sources/BaiMaoCore`、测试 path 为 `Tests/BaiMaoCoreTests`，新增子目录自动纳入。
- 后续票不得在本票公共文件（`Core/ServerConfig.swift`、`Core/APIClient.swift`、`Core/BaiMaoSocket.swift`、`Core/WSProtocol.swift`、`Core/JSONValue.swift`、`Core/Models.swift`）中添加 feature 业务逻辑；需要新增接口时用 `extension APIClient` 放在对应 `<Feature>/` 目录。

## 2. 分层约定

- **`AppModel`**（`BaiMaoApp/Sources/App/AppModel.swift`，`@Observable`）：全局唯一应用模型，持有 `serverConfigStore`、`serverConfig`、`api: APIClient`、`socket: BaiMaoSocket`、`toast: ToastCenter`。职责仅限全局配置与基础设施；T-013 在此增加 `session`（会话层）并在 `bootstrap()` 中连接 WebSocket。
- **`SessionStore` / Session 层**（T-013）：负责语音采集、PTT/连续对话、WebSocket 连接态与事件分发；通过 `SocketTransport` 协议注入，测试可用假实现。
- **Feature Store**（T-014 ~ T-019）：各功能页自己的 `@Observable` Store/ViewModel，放在 `BaiMaoCore/Sources/BaiMaoCore/<Feature>/`（纯逻辑、可 XCTest）或 `BaiMaoApp/Sources/Features/<Feature>/`（UI 状态）。Feature Store 通过 `AppModel.api`（`APIClient`）调用 REST，通过会话层订阅 WS 事件，不直接创建 `URLSession`。
- **视图**：SwiftUI View 只读 Store/AppModel 并发送意图；Bluetooth/AVAudioSession 等平台能力留在 App target 的 Session 层，不进入 `BaiMaoCore` 纯逻辑包。

## 3. 基础层公共接口（T-012 提供，后续票复用）

- `ServerConfig`：`normalizedBaseURL(from:)` 归一化（默认 `http://win-desk.local:8686`、缺 scheme 默认 http、缺端口默认 8686、去尾斜杠、仅 http/https、非法输入中文报错）；`webSocketURL(for:)`（http→ws / https→wss，路径固定 `/ws/client` 并保留前缀）；`httpURL(path:)`；`ServerConfigStore` + `UserDefaultsServerConfigStore`（键 `baimao.server_base_url`）。
- `JSONValue`：任意 JSON 值（null/bool/number/string/array/object），支持下标、`decode(_:)` 强类型转换与任意 round-trip，用于 WS `data`、动态 PATCH 与 `SettingsDTO.raw`。
- `APIClient`：`get/post/patch/put/delete` 泛型 JSON 接口、`upload`（multipart，file 字段名默认 `files`，`fields` 追加文本字段，默认 120s 超时）、`transfer`（长任务 120s 超时）、`makeURL(path:query:)`、`buildMultipartBody(...)`。错误模型 `APIError`（`.invalidURL` / `.transport(Error)` / `.server(status:detail:)` / `.decoding(Error)`），解析 FastAPI `{"detail": "..."}` 与 `{"detail": [{"msg": ...}]}`，`errorDescription` 优先返回 detail。支持注入 `URLSession`（测试用 `URLProtocol` stub）与 `baseURLProvider` 闭包（运行期读取最新服务器地址）。
- `SocketTransport` 协议：`connect(baseURL:)`、`disconnect()`、`sendJSON(_:)`、`sendBinary(_:)`、`events: AsyncStream<WSMessage>`、`connectionState`、`onConnectionChange`。`BaiMaoSocket` 为真实实现（`URLSessionWebSocketTask`，2s 自动重连、`disconnect()` 后不再重连、`deinit` 清理）。
- 协议类型：`SocketCommand`（7 种命令，JSON `type` 与 `text` 对齐 `app/api/ws_audio.py`）、`WSEvent`（覆盖 `app/web/js/app.js` 事件，含后续新增 `reminders_delivered`；未知事件解码为 `WSMessage` 后由调用方安全忽略）、`WSMessage`、`SocketConnectionState`、`SocketConnectionMachine`（纯逻辑连接态/重连推导，可注入重连间隔）。
- 共享 DTO（`Core/Models.swift`）：`TrackDTO`（含 `categoryLabel`：song→儿歌 / poem→诗词 / story→故事 / music→歌曲 / 未知→儿歌，与 `api.js` 一致）、`PlaybackSnapshot`、`SettingsDTO`（全部 `get_settings_dict()` 键 + `raw: JSONValue`）、`WorkingMemoryDTO`、`AnimalDTO`、`AnimalGameAnimal`、`AnimalGameState`、`EngineInfo`、`HealthEngines`、`LocalMicInfo`、`HealthResponse`、`InitPayload`。所有 DTO 对缺省可选字段有默认值、未知字段自动忽略。

### 扩展 APIClient 的方式

不要在 `Core/APIClient.swift` 中添加 feature 专属接口。在对应票自己的目录新增扩展：

```swift
// ios/BaiMaoCore/Sources/BaiMaoCore/Library/LibraryAPI.swift
import Foundation

public struct TracksResponse: Decodable, Equatable, Sendable {
    public let tracks: [TrackDTO]
    public let count: Int
}

public extension APIClient {
    func fetchTracks() async throws -> TracksResponse {
        try await get("/api/tracks")
    }
}
```

App 侧统一通过 `AppModel.api` 调用；测试使用 `URLProtocol` stub（参考 `Core/APIClientTests.swift`）。

## 4. 网络与 ATS 决策

- 默认服务器：`http://win-desk.local:8686`；原生 App 无 Safari HTTPS 麦克风限制，因此不再依赖局域网自签 HTTPS 根证书。
- `Info.plist` 仅设置 `NSAppTransportSecurity.NSAllowsLocalNetworking = true`，允许 `.local` 与局域网 IP 的 HTTP 访问；**禁止**添加 `NSAllowsArbitraryLoads = true`。
- 已声明中文 `NSMicrophoneUsageDescription` 与 `NSLocalNetworkUsageDescription`。
- 仅竖屏（`UISupportedInterfaceOrientations = [UIInterfaceOrientationPortrait]`）、仅 iPhone（`TARGETED_DEVICE_FAMILY = 1`）、`UILaunchScreen` 空字典、SwiftUI App 生命周期。
- `bash ios/scripts/test.sh` 用 `PlistBuddy` / `plutil` 自动断言构建产物中的以上键值。

## 5. 自动签名决策与命令

- `CODE_SIGN_STYLE = Automatic`、`DEVELOPMENT_TEAM = 9C9K388S8H`（`mzh9354@sina.com` 个人团队），`PRODUCT_BUNDLE_IDENTIFIER = com.yonghongshi.baimao`；同时写入 `ios/Config/Signing.xcconfig`（Debug/Release `configFiles`）与 `project.yml` 的 `settings.base`。
- 真机构建统一使用 `-allowProvisioningUpdates -allowProvisioningDeviceRegistration`，由 Xcode 自动生成并续期 profile；`verify_signing.sh --device-build` 额外断言产物存在且 `codesign -dv --verbose=4` 包含 `TeamIdentifier=9C9K388S8H` 与 `Authority=Apple Development`。
- 命令：

```bash
bash ios/scripts/test.sh                        # 完整离线优先测试
bash ios/scripts/build.sh sim Debug             # 模拟器构建
bash ios/scripts/build.sh device Debug          # 真机自动签名构建
bash ios/scripts/verify_signing.sh              # iphoneos 构建设置 4 项断言
bash ios/scripts/verify_signing.sh --device-build  # 断言 + 真机构建 + codesign 校验
```

## 6. 测试命令与约束

- 纯逻辑测试：`xcrun swift test --package-path ios/BaiMaoCore`（必须用 `xcrun swift`，本机 `swift` 指向 swiftly 工具链会报 `-target-arch-variant`）。
- 全量本地校验：`bash ios/scripts/test.sh`（约 1 分钟内，脚本总耗时控制在 5 分钟内）。
- 后端回归：`.venv/bin/pytest -q`。
- 测试使用内存 `URLProtocol` stub / 独立 `UserDefaults(suiteName:)` / 纯逻辑状态机，不连接真实后端、不读取 `data/baimao.db`、不发起真实 WebSocket 网络连接。

## 7. 禁止事项

- 不得修改 `app/**`、`tests/**`、`config*.yaml`、`scripts/*.py`、`pyproject.toml` 等 Python 后端/PWA 代码。
- 不得引入第三方 Swift 包、CocoaPods、SwiftLint 插件或网络下载依赖（`Package.swift` 无外部 dependencies）。
- 不得提交 `ios/BaiMao.xcodeproj`、`ios/build/**`、`.build/**`、`xcuserdata/`、`*.xcuserstate`。
- 不得在 `Info.plist` 开启 `NSAllowsArbitraryLoads`。
- 不得修改本票公共契约（`project.yml` 签名配置、`Core/` 公共接口语义、目录归属）而不经过 PD/评审确认。
- 不得让用户可感知的失败静默无声（后续票遵循 AGENTS.md：错误必须使用 `toast.show` / `system_error` 显式中文反馈）。
