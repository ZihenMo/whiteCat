# 留声机（T-018）

本页是 iOS 原生版的「留声机」Tab，对齐 PWA 的 `app/web/js/views/moments.js` + `app/api/routes_moments.py`，复用 T-013 的 `SessionStore`（`state.interactionState == .recordingClip`、`state.settings`、`state.streamModeActive`、`addEventHandler`）完成状态驱动的录制按钮与事件刷新。

## 1. 文件与职责

| 路径 | 职责 |
| --- | --- |
| `BaiMaoCore/Sources/BaiMaoCore/Moments/MomentsModels.swift` | 留声机/统计 DTO：`MomentDTO`、`MomentsResponse`、`StartRecordingRequest`、`StopRecordingResponse`、`UpdateMomentRequest`、`DeleteMomentResponse`、`TopTrackDTO`、`StatsSummaryDTO`；字段容错（bool/int、数字/字符串、null/空串、未知字段忽略） |
| `BaiMaoCore/Sources/BaiMaoCore/Moments/MomentsAPI.swift` | `extension APIClient`：`fetchMoments`、`startRecording`、`stopRecording`、`updateMoment`、`deleteMoment`、`fetchStatsSummary`、`momentAudioURL`（曲目下拉复用 `LibraryAPI.fetchTracks()`） |
| `BaiMaoCore/Sources/BaiMaoCore/Moments/MomentsLogic.swift` | 文案/格式化/过滤纯逻辑：`formatSeconds`、`formatMinutes`、`momentTitle`、`momentTypeLabel`、`momentTypeBadgeKind`、`momentSubtitle`、`hasAudioClip`、`recordingHint`、`recordButtonTitle`、`trackPickerTitle`、`visibleTopTracks`、`statsTopTrackBadge`、空态/确认文案 |
| `BaiMaoCore/Tests/BaiMaoCoreTests/Moments/MomentsModelsTests.swift` | DTO 真实字段样本解码（含 null/空串/整型 bool/未知字段/未知类型） |
| `BaiMaoCore/Tests/BaiMaoCoreTests/Moments/MomentsAPITests.swift` | `URLProtocol` stub 断言 7 个接口路径/query/method/body、响应解码、4xx detail 错误、`momentAudioURL` 绝对/带路径 base 拼接、`fetchTracks()` 曲目列表 |
| `BaiMaoCore/Tests/BaiMaoCoreTests/Moments/MomentsLogicTests.swift` | 全部文案与规则边界覆盖 |
| `BaiMaoApp/Sources/Features/Moments/MomentsStore.swift` | `@MainActor @Observable` 页级 Store：并发刷新（列表/统计/曲库）、筛选切换、手动录制、星标、删除、事件刷新节流、Toast |
| `BaiMaoApp/Sources/Features/Moments/MomentsView.swift` | 页面：成长概览卡片、手动录宝宝卡片、宝宝原声时间线卡片、删除确认对话框、事件订阅与生命周期 |
| `BaiMaoApp/Sources/Features/Moments/MomentAudioPlayer.swift` | 基于 `AVPlayer` 的 Moment 音频播放器（供时间线内嵌播放/暂停/进度/失败提示） |

## 2. 组件级对齐表（iOS ↔ PWA moments.js）

| PWA 组件/逻辑 | iOS 实现 | 对齐要点 |
| --- | --- | --- |
| 成长概览卡片 `.stats-grid` / `.stat-box` | `MomentsView.statsCard` + `StatsSummaryDTO` + `MomentsLogic.formatMinutes` | 标题 `📊 近 7 天磨耳朵成长概览`；三块：`recent_effective_plays` 有效听学次数、`recent_listened_minutes` 磨耳朵(分钟)、`total_moments` 珍藏开口片段；未加载显示占位 0 |
| 热门曲目 badges `stats.top_tracks.slice(0, 8)` | `MomentsLogic.visibleTopTracks` + `statsTopTrackBadge` + `MomentsFlowLayout` | 最多 8 个 badge，文案 `${title} · 听${play_count}遍 / 开口${utterance_count}次`；为空显示 `statsEmptyHint` |
| 手动录制卡片 `#rec-track-select` / `#btn-start-rec` / `#btn-stop-rec` | `MomentsView.recordCard` + `MomentsStore.startRecording/stopRecording` + `MomentsLogic.recordingHint/recordButtonTitle/trackPickerTitle` | 曲目 Picker 首项 `自动识别曲目（不指定）`，其余为 `GET /api/tracks` 的 `《标题》`；`interactionState == .recordingClip` 时显示 `⏹️ 结束并保存`，否则 `🔴 开始录宝宝`；提示文案与 PWA 一致 |
| 开始录制 `apiFetch("/api/moments/record/start", body:{track_id, announce:true})` + `micStreamer.start("stream")` 兜底 | `MomentsStore.startRecording` | 经 `session.withListeningPending` 调 `POST /api/moments/record/start`（body 始终含 `track_id`（null 或整数）、`note`、`announce:true`）；成功后若 `session.state.streamModeActive == false` 调 `session.startDefaultHandsFree()` 兜底（失败不抛错，由会话层 toast 兜底）；成功 toast `已开始录制宝宝原声`；失败 toast 中文 `detail` |
| 结束录制 `apiFetch("/api/moments/record/stop")` | `MomentsStore.stopRecording` | 经 `withListeningPending` 调 `POST /api/moments/record/stop`；成功 toast `录音已保存！` 并 `refresh()`；失败 toast `detail` |
| 筛选按钮 `#btn-filter-star` | `MomentsView.filterButton` + `MomentsStore.toggleStarredFilter` | 标题 `⭐ 只看珍藏` / `☆ 全部片段`；切换 `starredOnly` 后重新 `fetchMoments(starredOnly:)` |
| 时间线列表 `.list-item` | `MomentsView.timelineCard/momentRow` + `MomentsLogic.momentTitle/momentTypeLabel/momentSubtitle/hasAudioClip` | 标题 `《track_title》` 或 `宝宝语音片段`；类型 badge `自动开口抓拍`（橙系）/`家长手动录音`（绿系）；副标题 `recorded_at` + 可选 ` · m:ss` + 可选 ` · 识别：“transcript”`；列表标题 `✨ 宝宝原声留声机（N）` |
| 星标按钮 `[data-star]` | `MomentsView.starButton` + `MomentsStore.toggleStar` | 点击 `PATCH /api/moments/{id} {"is_starred": !is_starred}` → `refresh()`；进行中禁用；失败 toast |
| 删除按钮 `[data-del-moment]` + `confirm(...)` | `MomentsView.deleteButton` + `.confirmationDialog` + `MomentsStore.delete` | 确认文案 `确定删除这条成长留声记录吗？`；确认后删除当前播放记录先 `player.stop()`，调 `DELETE /api/moments/{id}` → toast `已删除` → `refresh()`；失败 toast |
| 内嵌 `<audio src="/api/moments/{id}/audio">` | `MomentsView.audioControls` + `MomentAudioPlayer` | `audio_clip_path` 非空时显示播放/暂停按钮 + 进度/时长；否则显示 `（纯文本记录，未附带音频文件）` |
| 空态 `.muted` | `MomentsLogic.momentsEmptyHint` | `还没有留声记录。当宝宝开口念“鹅鹅鹅”或家长点上方“开始录宝宝”时，原声会自动珍藏在这里。` |
| `moment_captured` / `listen_recorded` → `refreshMoments()` | `MomentsView.subscribeEvents` → `MomentsStore.refreshForEvents` | 订阅 `session.addEventHandler`；收到两个事件时 200ms 合并节流后 `refresh()`（含统计）；`onDisappear` 移除订阅 |
| `formatSeconds`（`api.js`） | `MomentsLogic.formatSeconds` | `m:ss`，`floor`；负数/NaN/无穷按 0 |

## 3. API 契约

所有请求经 `AppModel.api`（`APIClient` 扩展位于 Moments 目录，不改 `Core/**`）；base URL 取自 `ServerConfig` 当前地址（用户修改服务器地址后立即生效）。

| 方法 | HTTP 契约 | 说明 |
| --- | --- | --- |
| `fetchMoments(starredOnly:limit:)` | `GET /api/moments?starred_only=<true\|false>&limit=50` | 返回 `moments`、`count`、`is_recording` |
| `startRecording(trackId:note:announce:)` | `POST /api/moments/record/start` body `{"track_id": id\|null, "note": "", "announce": true}` | `track_id` 为 nil 时显式编码 `null`（对齐 PWA）；响应由后端状态机返回，客户端不解析 |
| `stopRecording()` | `POST /api/moments/record/stop` | 返回 `moment`（可能为 null） |
| `updateMoment(id:isStarred:)` | `PATCH /api/moments/{id}` body `{"is_starred": bool}` | 后端返回 `{"moment": ...}` |
| `deleteMoment(id:)` | `DELETE /api/moments/{id}` | 响应 `{"deleted": true, "id": N}` |
| `fetchStatsSummary(days:)` | `GET /api/stats/summary?days=7` | 字段对齐 `Repository.get_stats_summary`：`window_days`、`recent_effective_plays`、`recent_listened_minutes`、`recent_unique_tracks`、`total_moments`、`recent_moments`、`top_tracks` |
| `momentAudioURL(id:baseURL:)` | 纯 URL 计算：`{baseURL}/api/moments/{id}/audio` | 保留 base 路径前缀（`ServerConfig.httpURL(baseURL:path:)`），供 `AVPlayer` 使用 |
| `fetchTracks()` | `GET /api/tracks` | 录制卡片曲目下拉，复用 `LibraryAPI.fetchTracks()`（`GET /api/tracks` 无参默认请求），返回 `tracks` 解码为 `[TrackDTO]` |

错误处理：非 2xx 由 `APIClient` 抛出 `APIError.server(status:detail:)`，`errorDescription` 优先返回 FastAPI `{"detail": "..."}`；`MomentsStore` 将中文原因通过 `model.toast.show` 显式展示，不静默失败。

### 统计与留声 DTO 字段映射

- `MomentDTO` ← `toddler_moments` 行 + `list_moments`/`get_moment` JOIN：`id`、`track_id`、`track_title`（LEFT JOIN 可为 null）、`track_category`、`moment_type`（`auto_utterance` / `manual_recording`，未知值按手动录音展示）、`transcript`、`audio_clip_path`（可为 null/空串）、`duration_sec`、`note`、`is_starred`（SQLite 0/1 与 JSON bool 均兼容）、`recorded_at`。
- `StatsSummaryDTO` ← `get_stats_summary`；`TopTrackDTO` ← `top_tracks` 行（`id/title/category/play_count/utterance_count/recent_plays/last_played_at`）。

## 4. 录音状态机与事件

- 录音是**服务端行为**：iOS 只调用 `POST /api/moments/record/start|stop` 并保证麦克风流可用；4.5 秒静默自动保存由后端完成，iOS 不本地倒计时。
- 按钮与提示由 `model.session.state.interactionState == .recordingClip` 驱动；`SessionStore` 收到 `state_changed` / `init` 后更新 `interactionState`，SwiftUI 通过 `@Observable` 自动切换 `⏹️ 结束并保存` / `🔴 开始录宝宝` 与提示文案。
- 开始录制时若 `state.streamModeActive == false`，调用 `session.startDefaultHandsFree()` 兜底启动免提推流（对齐 PWA `micStreamer.start("stream")` 兜底）；失败由会话层处理，不阻断“已开始录制”提示。
- 离开留声机 Tab：仅停止本地 `AVPlayer` 播放并移除事件订阅，**不停止后端录制**；回到页面仍由 `session.state.interactionState` 显示结束按钮。
- 事件刷新：`moment_captured`、`listen_recorded` → `MomentsStore.refreshForEvents()`（200ms 合并节流）→ 并发重新拉取列表/统计/曲库；`onDisappear` 移除事件处理器。
- 刷新期间保留旧列表（避免闪烁/丢失），`isLoading` 仅显示小进度指示并禁用筛选按钮；动作按钮在各自请求中禁用防重复。

## 5. 音频播放

- `MomentAudioPlayer` 基于系统 `AVPlayer`，暴露 `playingMomentId`、`isPlaying`、`currentTime`、`duration`。
- `toggle(url:momentId:onFailure:)`：同一 URL 在播放/暂停间切换；切换到其它 URL 时先释放旧播放器再替换 `AVPlayerItem` 并从头播放。
- 观察 `AVPlayerItemDidPlayToEndTime` 复位状态（暂停、回到开头、`isPlaying = false`、`playingMomentId = nil`）；观察 `AVPlayerItem.status == .failed` 与 `AVPlayerItemFailedToPlayToEndTime` 时释放并回调中文提示 `录音播放失败`（经 `model.toast.show` 展示）。
- 播放 URL 每次由 `api.momentAudioURL(id:baseURL: model.currentBaseURL)` 计算，动态跟随当前服务器地址，不硬编码主机。
- 不修改全局 `AVAudioSession`（会话层保持 `.playAndRecord` + 默认扬声器），因此播放留声不会中断麦克风采集。
- `stop()` 在页面 `onDisappear`、删除当前正在播放/暂停的记录时调用，移除时间观察者与通知/ KVO 观察者并释放 `AVPlayer`。
- 本地 HTTP 由 `Info.plist` 的 `NSAppTransportSecurity.NSAllowsLocalNetworking = true` 允许，无需额外配置。

## 6. 手动验证步骤（需连接真实后端）

1. 启动后端并打开 iOS App，进入「留声机」Tab：
   - 顶部显示成长概览三统计块与近 7 天热门曲目 badge（超过 8 个只展示前 8 个）；无记录时展示空态提示。
2. 手动录制：
   - 曲目 Picker 可选 `自动识别曲目（不指定）` 或任一曲库曲目；
   - 点 `🔴 开始录宝宝` → 后端状态变为 `RECORDING_CLIP`，按钮切换为 `⏹️ 结束并保存`，提示变为“正在录制宝宝原声...”；
   - 念完后点 `⏹️ 结束并保存`（或静默 4.5 秒自动保存）→ Toast `录音已保存！`，时间线与统计自动刷新。
3. 直接语音触发：对白猫说“下面背一下《咏鹅》”/“录一下《小燕子》”，录制完成后收到 `moment_captured` 事件，页面自动刷新并 toast 留存提示。
4. 时间线：
   - 记录展示标题/类型 badge/时间/时长/识别文本；有 `audio_clip_path` 时显示播放按钮，点击播放/暂停并显示进度与时长，切到另一条记录自动切换播放；无音频时显示纯文本提示；
   - 点 `⭐`/`☆` 切换星标并刷新；开启 `⭐ 只看珍藏` 后列表只显示珍藏记录；
   - 点 `删` 弹出确认对话框，确认后 Toast `已删除` 并刷新；删除正在播放的记录会先停止播放。
5. 异常路径：断开后端后操作（刷新/录制/星标/删除）应弹出中文错误 Toast，不静默失败；播放不存在音频时提示 `录音播放失败`。

## 7. 本地测试命令

```bash
xcrun swift test --package-path ios/BaiMaoCore   # 含 Moments DTO / API / Logic XCTest
bash ios/scripts/test.sh                          # XcodeGen + Core XCTest + Simulator 构建与 Info.plist 断言
.venv/bin/pytest -q                               # 后端回归
```

测试不连接真实网络/真实音频：API 用 `URLProtocol` stub（`MockURLProtocol`），DTO 用对齐后端真实字段的样本 JSON；`AVPlayer` 仅做编译与代码审查，播放需真机/模拟器手动验证。
