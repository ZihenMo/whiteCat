# 动物园（T-017）

本页是 iOS 原生版的「动物园」Tab，逐项对齐 PWA 的 `app/web/js/views/animals.js`（游戏与点播文案/交互）和 `app/api/routes_sfx.py`、`app/audio/state_machine.py`（接口契约与游戏状态机）。音频一律由后端音箱统一播放，App 只发送指令并展示状态，不在 iOS 本地播放动物音频。

## 1. 文件与职责

| 路径 | 职责 |
| --- | --- |
| `BaiMaoCore/Sources/BaiMaoCore/Animals/AnimalsModels.swift` | `AnimalsResponse`、`PlayAnimalResponse`、`StartGameRequest`、`StartGameResponse`、`StopGameResponse`；复用 `Core/Models.swift` 的 `AnimalDTO` / `AnimalGameAnimal` / `AnimalGameState` |
| `BaiMaoCore/Sources/BaiMaoCore/Animals/AnimalsAPI.swift` | `AnimalsAPIError` 与 `APIClient` 扩展：`fetchAnimals` / `playAnimal` / `startAnimalGame` / `stopAnimalGame` |
| `BaiMaoCore/Sources/BaiMaoCore/Animals/AnimalsLogic.swift` | 可用动物过滤与计数、`tileSubtitle`/`durationText`、游戏 badge/横幅 emoji/状态文案/done 横幅条件/家长顺序、说明与错误文案、`resolvedGame` 兜底选择 |
| `BaiMaoCore/Tests/BaiMaoCoreTests/Animals/*` | `AnimalsModelsTests`、`AnimalsAPITests`（`MockURLProtocol` stub）、`AnimalsLogicTests` |
| `BaiMaoApp/Sources/Features/Animals/AnimalsView.swift` | 零参 `AnimalsView()` 页面根视图、`AnimalsCard` 卡片容器、`.task` 刷新与 `resolvedGame` 选择 |
| `BaiMaoApp/Sources/Features/Animals/AnimalsStore.swift` | `@MainActor @Observable` 页面商店：`animals`、`isLoading`、`isStarting`、`isStopping`、`playingAnimalId`、`loadErrorMessage`、`fallbackGame` 与刷新/开始/停止/点播动作 |
| `BaiMaoApp/Sources/Features/Animals/AnimalsGameCard.swift` | 「听声猜动物」卡片：标题+badge、active 横幅/家长顺序/停止按钮、空闲说明/done 横幅/开始按钮 |
| `BaiMaoApp/Sources/Features/Animals/AnimalsSoundboardCard.swift` | 「真实动物原声点播」卡片：可用数量标题、说明、2～3 列自适应 `LazyVGrid`、加载/空/错误状态与重试 |

## 2. 组件级对齐表（iOS ↔ PWA）

| 组件 | PWA 参考（`animals.js`） | iOS 实现 | 对齐要点 |
| --- | --- | --- | --- |
| 游戏卡片头部 | `card-header` + `h2.card-title` + `badge weekly` | `AnimalsGameCard.header` + `AnimalsLogic.gameTitle` / `gameBadgeText` | 标题 `🎲 听声猜动物（随机 2～3 种 · 间隔 5 秒）`；仅 `active` 显示 `播放中 ${max(1, current_index + 1)} / ${total}`，`current_index=-1` 时显示 `1 / total` |
| 播放中横幅 | `.quiz-banner` | `AnimalsGameCard.activeContent` + `gameBannerEmoji` / `gameStatusText` | `phase == "waiting"` → `⏳👂`，其余 → `🔊🐾`；`status_text` 为空回退 `正在播放动物声音...` |
| 家长查看顺序 | `<details>` + `badge` | `DisclosureGroup` + `parentOrderItems` | `active` 时显示；摘要 `👀 家长查看本轮动物顺序`；条目 `idx + 1. emoji name` |
| 停止按钮 | `#btn-game-stop`（`btn danger-solid`） | `AnimalsGameCard.stopButton` → `AnimalsStore.stopGame` | `⏹️ 停止播放`，请求中禁用并显示 `正在停止...` |
| 空闲说明 | `.muted` 文案 | `AnimalsGameCard.idleContent` + `gameDescriptionText` | 逐字复用 PWA 中文说明 |
| 完成横幅 | `.quiz-banner`（`phase == "done" && status_text`） | `AnimalsGameCard.idleContent` + `gameDoneBannerText` | 仅 `!active && phase == "done" && status_text 非空` 显示加粗 `status_text` |
| 开始按钮 | `#btn-game-start`（`btn primary`） | `AnimalsGameCard.startButton` → `AnimalsStore.startGame` | `🎲 随机放 2～3 种动物声音`，请求中禁用并显示 `正在准备...`，成功后不额外 toast |
| 点播标题 | `🐾 真实动物原声点播（${availableCount} 种 · 6～8秒淡入淡出）` | `AnimalsSoundboardCard.header` + `soundboardTitle(availableCount:)` | 可用数量由 `availableAnimals`/`availableCount` 计算 |
| 点播说明 | `.muted` 文案 | `soundboardDescriptionText(role:)` | 逐字复用 PWA 中文说明（PWA 文案不含角色名，`role` 参数保留以匹配调用契约） |
| 动物网格 | `.animal-grid` + `.animal-tile` | `LazyVGrid`（`.adaptive(minimum: 96)`，手机 2～3 列）+ `animalTile` | tile 展示 emoji、名称、`tileSubtitle`；可用 `声音词 · 秒数s`（如 `汪汪叫 · 6.2s`），不可用 `未下载`、透明度 0.45 且禁用 |
| 动物点播 | `[data-play-animal]` 点击 | `AnimalsStore.play(animal:using:)` | `withListeningPending` 包裹 `POST /api/sfx/animals/{id}/play?announce=false`；请求期间全部 tile 禁用防重复，当前请求 tile 高亮；成功不 toast，失败 toast detail 4s |
| 列表刷新 | `app.js` `refreshAnimals` | `AnimalsView.task` → `AnimalsStore.refresh` | 页面出现拉取 `GET /api/sfx/animals`；失败 toast 中文错误并保留/展示空错误状态与重试 |

## 3. API 契约

所有请求通过 `AppModel.api`（`APIClient`）发起；开始/停止/点播均包在 `model.session.withListeningPending { ... }` 中，让顶部状态在请求期间显示 THINKING。

| 方法 | 路径 | Query / Body | 成功响应 | 失败与错误文案 |
| --- | --- | --- | --- | --- |
| `fetchAnimals()` | `GET /api/sfx/animals` | 无 | `AnimalsResponse`：`animals: [AnimalDTO]`、`available_count: Int?`、`game: AnimalGameState?` | 4xx/5xx 走 `APIError.server(detail)`；网络错误 `APIError.transport` 中文 `网络请求失败：...`；兜底 `加载动物列表失败` |
| `playAnimal(id:announce:)` | `POST /api/sfx/animals/{id}/play` | `announce=false`（必须，默认值；`announce=true` 仅在显式传入时使用） | `PlayAnimalResponse`（`ok/animal/name/played_sec/reason` 可选容错），`playAnimal` 返回 `Void` | HTTP 404 等返回 `APIError.server`，`errorDescription` 直接取 FastAPI `detail`（如 `本地尚未下载小猫原声文件`）；200 但 `ok == false` 且 `reason == "file_missing"` → `本地尚未下载该动物原声文件`，其他 `ok == false` → `播放动物声音失败` |
| `startAnimalGame(gapSec:)` | `POST /api/game/animals/start` | JSON `{"gap_sec": 5.0}`，**不传 `count`**（后端随机 2～3 种） | `StartGameResponse`，解析 `game` 返回 `AnimalGameState` | `reason == "no_animal_sfx"` → `本地还没有准备好动物原声文件，请先下载动物音效包哦`；缺 `game` → `启动动物游戏失败`；HTTP 错误取 `detail` |
| `stopAnimalGame()` | `POST /api/game/animals/stop` | 无 | `StopGameResponse`，解析 `game` 返回 `AnimalGameState` | 缺 `game` → `停止动物声音播放失败`；HTTP 错误取 `detail` |

- 路径中的动物 `id` 会做路径段百分比编码（保留 `/` 时先剔除）。
- 测试用 `MockURLProtocol` 断言方法/路径/query/body、响应解码与 404 detail 错误，不访问真实后端。

## 4. 游戏状态机与事件流

后端 `AnimalGameSession.to_public_dict()` 字段：`active`、`phase`、`total`、`current_index`、`status_text`、`animals[{id,name,emoji,sound_word}]`。

| 阶段 | active | 典型状态 | 说明 |
| --- | --- | --- | --- |
| `idle` | `false` | `status_text = ""`、`current_index = -1` | 初始/停止后；空闲卡片显示说明与开始按钮 |
| `intro` | `true` | `准备播放 N 种动物声音，中间间隔 5 秒...` | `start_animal_game` 选中 2～3 种后立即返回并广播 |
| `playing` | `true` | `正在播放第 i / N 种动物声音...` | 当前动物原声播放中，`current_index = i - 1` |
| `waiting` | `true` | `第 i 种播完啦，留出 5 秒猜一猜...` | 非最后一种播放后的间隔；横幅 emoji 为 `⏳👂` |
| `done` | `false` | `播放完成！刚才依次是：A、B` | 序列自然结束；空闲卡片显示结果横幅 |
| 停止 | `false` | 回到 `idle`、`status_text = ""` | `stop_animal_game` 取消任务并广播状态 |

事件与单一状态源：

- **WS `init`**：后端在 `data.animal_game` 内携带当前游戏状态，`SessionStore.handleInit` 写入 `state.animalGame`。
- **WS `animal_game_state`**：每次推进/结束/停止由后端广播，`SessionStore.handle` 解码后更新 `state.animalGame`；订阅回调只用于转发给其他页面，本页无需额外订阅，直接读取 `model.session.state.animalGame` 即实时刷新界面。
- **REST 兜底**：`AnimalsStore` 保存 `GET /api/sfx/animals` 与 start/stop 响应里的 `game` 为 `fallbackGame`。`AnimalsLogic.resolvedGame(session:fallback:wsOnline:)` 仅在 **WS 离线** 或 **会话状态仍为默认 `AnimalGameState()`（尚未初始化）** 时使用兜底；WS 在线且已初始化时始终以 `session.state.animalGame` 为准，避免双源不一致。
- **语音路径**：语音说“猜动物 / 玩猜动物游戏 / 不玩了 / 学大象叫 / 小狗怎么叫”由后端 fast-router 直接驱动同一个 `InteractionStateMachine`，并通过同一组 `animal_game_state` 事件更新本页；本页只需展示状态，不额外处理语音。

## 5. 交互与错误反馈

- **开始游戏**：`startGame` 防重复（`isStarting` 期间按钮禁用显示 `正在准备...`）；成功不 toast（对齐 PWA，状态由 WS / 响应驱动）；失败 toast 优先 `error.localizedDescription`（`APIError` 已提供中文 `detail`），兜底 `启动动物游戏失败`。
- **停止游戏**：`stopGame` 防重复（`isStopping` 期间按钮禁用显示 `正在停止...`）；成功 toast `已停止动物声音播放`（2.6s，对齐 PWA）；失败 toast 错误 detail，兜底 `停止动物声音播放失败`。
- **动物点播**：仅 `available == true` 可点；`playingAnimalId` 非空期间所有 tile 禁用（对应 tile 高亮），避免重复请求；成功不 toast（音箱直接播）；失败 toast detail 4s，兜底 `播放动物声音失败`。
- **不可用动物**：显示 `未下载`、透明度 0.45、按钮禁用。
- **加载与空状态**：首次加载且列表为空显示 `ProgressView` + `正在加载动物原声...`；加载失败且列表为空显示中文错误 + `重新加载` 按钮，同时弹出 toast（3s，不允许静默）；成功但目录为空显示 `暂无动物原声数据` + 重试。
- **取消处理**：页面切换导致的 `.task` 取消（`CancellationError` / `URLError.cancelled`）不弹错误 toast，也不残留 loading 状态。
- **状态视图**：`active` 时只显示横幅/家长顺序/停止；非 `active` 时只显示说明/done 横幅/开始。

## 6. 手动验证步骤

自动化测试覆盖纯逻辑、API 契约与模拟器编译；以下需连接真实后端与音箱：

1. **启动与列表**：启动后端并配置 App 服务器地址，切到「动物园」Tab；确认标题显示 `🐾 真实动物原声点播（N 种 · 6～8秒淡入淡出）`，网格展示全部动物，可用 tile 显示 `声音词 · 秒数s`，未下载 tile 置灰显示 `未下载` 且不可点。
2. **开始随机游戏**：点击 `🎲 随机放 2～3 种动物声音`；确认按钮短暂禁用为 `正在准备...`，随后卡片切到 active：标题右侧出现 `播放中 x / n`，横幅显示 emoji 与状态文案；播放到间隔阶段横幅 emoji 变为 `⏳👂`；展开 `👀 家长查看本轮动物顺序` 可见本轮动物顺序。
3. **自然结束**：等待序列播完；确认 `active` 变 false、空闲卡片出现结果横幅 `播放完成！刚才依次是：...`，开始按钮恢复。
4. **中途停止**：再次开始后点击 `⏹️ 停止播放`；确认后端音箱立即停止、toast `已停止动物声音播放`、页面回到空闲，重复点击被禁用拦截。
5. **事件实时性**：观察开始/推进/停止时 UI 随 `animal_game_state` 实时变化；也可用另一台设备/语音触发，确认本页同步刷新。
6. **语音路径**：语音说“猜动物 / 玩猜动物游戏”确认页面进入 active；说“不玩了”确认停止并回到空闲；说“学大象叫 / 小狗怎么叫”确认音箱直接播放对应原声且页面无异常。
7. **动物原声点播**：点击可用动物 tile，确认音箱播放该动物原声（6～8 秒淡入淡出），请求期间 tile 高亮且全部 tile 暂时禁用；连续快速点击不会重复触发播放。
8. **未下载动物**：点击置灰 tile 无反应；如通过其他方式触发 404，确认 toast 显示后端 detail（如 `本地尚未下载小猫原声文件`）。
9. **后端不可达**：停止后端或断开网络后进入/刷新页面；确认 toast 显示中文网络/请求错误，空状态显示错误与 `重新加载`；恢复后端后点 `重新加载` 可恢复列表与可用数量。
10. **断网时兜底**：在 WS 断开但 REST 可用的场景下刷新/开始/停止，确认页面用 REST 返回的 `game` 兜底展示；WS 恢复并收到 `init`/`animal_game_state` 后以会话状态为准。

## 7. 测试命令

```bash
xcrun swift test --package-path ios/BaiMaoCore   # 纯逻辑 XCTest（含 Animals/）
bash ios/scripts/test.sh                         # 上述 + 模拟器构建 + Info.plist 断言
.venv/bin/pytest -q                              # Python 后端回归
```

## 8. 备注

- 未修改 `app/**`、`tests/**`、`Core/**`、`Session/**`、其他 Features、`project.yml`、`scripts/**`；动物接口以 `extension APIClient` 形式放在 `Animals/AnimalsAPI.swift`。
- 动物 DTO 与游戏状态复用 T-012 的 `AnimalDTO` / `AnimalGameAnimal` / `AnimalGameState` 与 T-013 的 `SessionState.animalGame`，不重复定义。
- 不在 iOS 本地播放音频；`playAnimal` 固定 `announce=false`（不额外播报“听听 XX 的声音”）。
- 测试全部使用 `MockURLProtocol` stub 与样本 JSON，不访问真实后端、不依赖真实音频文件。
