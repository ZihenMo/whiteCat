# 白猫 iOS 原生 App（BaiMao iOS）

白猫 iOS 原生客户端（SwiftUI，iOS 17.0+，零第三方依赖），替代原 Safari PWA 前端。本目录是后续 iOS 系列票（T-013 ~ T-019）的统一工程骨架。

## 目录总览

```text
ios/
├── project.yml                      # XcodeGen 工程定义（唯一真源，生成物不入库）
├── Config/Signing.xcconfig          # 自动签名设置（Automatic + 团队 9C9K388S8H）
├── README.md                        # 本文件
├── docs/
│   ├── architecture.md              # 架构、目录契约、网络/签名/测试决策
│   ├── session.md                   # T-013 语音采集与实时会话
│   ├── home.md                      # T-014 遥控台
│   ├── library.md                   # T-015 磨耳朵清单与曲库管理
│   ├── library-import.md            # T-016 磨耳朵在线获取
│   ├── animals.md                   # T-017 动物园
│   ├── moments.md                   # T-018 留声机
│   └── settings.md                  # T-019 设置
├── scripts/
│   ├── test.sh                      # 生成工程 + swift test + 模拟器构建 + Info.plist 断言
│   ├── build.sh                     # build.sh [sim|device] [Debug|Release]
│   └── verify_signing.sh            # 自动签名断言；--device-build 真机签名构建
├── BaiMaoCore/                      # 纯逻辑 SwiftPM 包（iOS 17 / macOS 14，XCTest）
│   ├── Package.swift
│   ├── Sources/BaiMaoCore/Core/     # ServerConfig / JSONValue / APIClient / WS / DTO
│   └── Tests/BaiMaoCoreTests/Core/  # XCTest
└── BaiMaoApp/Sources/
    ├── App/                         # BaiMaoApp、RootView、AppModel
    ├── UI/                          # Theme、ToastCenter/ToastOverlay、占位组件
    ├── Resources/                   # Info.plist、Assets.xcassets
    └── Features/                    # 五个 Tab 占位视图（后续票替换）
```

## 命令速查

所有命令可在仓库根或任意目录执行（脚本自动解析仓库根）。

```bash
# 完整本地测试：xcodegen → xcrun swift test → iOS Simulator Debug 构建 → Info.plist 断言
bash ios/scripts/test.sh

# 仅自动签名配置断言（xcodebuild -showBuildSettings -sdk iphoneos）
bash ios/scripts/verify_signing.sh

# 自动签名配置断言 + 真机自动签名构建与 codesign 校验
bash ios/scripts/verify_signing.sh --device-build

# 构建
bash ios/scripts/build.sh sim Debug      # 默认
bash ios/scripts/build.sh sim Release
bash ios/scripts/build.sh device Debug
```

> 工具链注意：本机 `swift` 可能指向 swiftly 工具链，必须使用 `xcrun swift test --package-path ios/BaiMaoCore`；`xcodegen` 不在 PATH 时脚本会回退 `/opt/homebrew/bin/xcodegen`。

## 用 Xcode 打开

```bash
xcodegen generate --spec ios/project.yml --project ios
open ios/BaiMao.xcodeproj
```

`ios/BaiMao.xcodeproj`、`ios/build/**`、`.build/**` 均为生成物/构建产物，已被 `.gitignore` 忽略，**不要提交**。`ios/project.yml` 是唯一工程真源，后续新增 Swift 文件由目录级 `sources` 自动纳入，无需改 `project.yml`。

## 自动签名

- `CODE_SIGN_STYLE = Automatic`，`DEVELOPMENT_TEAM = 9C9K388S8H`（`mzh9354@sina.com` 所属个人团队），Bundle ID `com.yonghongshi.baimao`。
- 真机构建统一追加 `-allowProvisioningUpdates -allowProvisioningDeviceRegistration`，由 Xcode 自动生成/续期个人团队 provisioning profile，无需手工创建 profile。
- 如需更换团队：修改 `ios/Config/Signing.xcconfig` 与 `ios/project.yml` 中的 `DEVELOPMENT_TEAM`，并确认 `verify_signing.sh` 中的断言值同步更新。
- 个人团队 profile 会过期，重新执行 `bash ios/scripts/verify_signing.sh --device-build` 或 `bash ios/scripts/build.sh device Debug` 即可续期。

## 服务器连接与本地网络权限

- 默认服务器地址：`http://win-desk.local:8686`（`ServerConfig.defaultBaseURLString`，持久化键 `baimao.server_base_url`）。
- 原生 App 无浏览器 HTTPS 麦克风限制，默认使用 HTTP `8686` 端口；`Info.plist` 仅开启 `NSAppTransportSecurity.NSAllowsLocalNetworking = true`（覆盖 `.local` 与局域网 IP），**不开启** `NSAllowsArbitraryLoads`，无需在 iPhone 安装自签根证书。
- 已声明 `NSMicrophoneUsageDescription` 与 `NSLocalNetworkUsageDescription`（中文说明）。
- 服务器地址归一化规则：去空白、缺 scheme 默认 `http://`、缺端口默认 `8686`、去尾部 `/`，仅接受 `http`/`https`；设置页编辑入口由 T-019 实现，本票只提供持久化与 `AppModel.updateServerBaseURL(_:)`。

## 文档索引

- 架构与目录/类型契约：[docs/architecture.md](docs/architecture.md)
- 语音采集与实时会话（T-013）：[docs/session.md](docs/session.md)
- 遥控台（T-014）：[docs/home.md](docs/home.md)
- 磨耳朵清单与曲库管理（T-015）：[docs/library.md](docs/library.md)
- 磨耳朵在线获取（T-016）：[docs/library-import.md](docs/library-import.md)
- 动物园（T-017）：[docs/animals.md](docs/animals.md)
- 留声机（T-018）：[docs/moments.md](docs/moments.md)
- 设置（T-019）：[docs/settings.md](docs/settings.md)
