# 磨耳朵清单与曲库管理（T-20270102-015）

本页记录 iOS 原生“磨耳朵”Tab 的实现范围、与 PWA 的行为对齐关系、REST 契约、纯逻辑规则、曲目编辑/歌词匹配流程以及 T-20270102-016 的预留接口。在线搜索、链接导入、多文件上传、扫描本地目录归 T-20270102-016，本票仅保留占位组件。

## 1. 文件与职责

| 文件 | 职责 |
| --- | --- |
| `ios/BaiMaoCore/Sources/BaiMaoCore/Library/LibraryModels.swift` | 曲库 DTO 与请求体：`TracksResponse`、`WeeklyPlaylistResponse`、`PlaybackControlResponse`、`PlayTrackResponse`、`TrackUpdateRequest`、`WeeklyToggleRequest`、`WeeklyPlaylistUpdateRequest`、`LyricsFetchResponse`、`DeleteTrackResponse`（字段容错默认值、未知字段忽略） |
| `ios/BaiMaoCore/Sources/BaiMaoCore/Library/LibraryAPI.swift` | `extension APIClient`：曲库/周清单/播放/编辑/歌词/删除 9 个 REST 方法 |
| `ios/BaiMaoCore/Sources/BaiMaoCore/Library/LibraryLogic.swift` | `LibraryCategory` 与 `LibraryLogic` 纯逻辑：分类标签、筛选、搜索、周清单排序、校验、badge/副标题/时长/歌词 toast 文案 |
| `ios/BaiMaoCore/Tests/BaiMaoCoreTests/Library/LibraryModelsTests.swift` | DTO 解码样本（含缺字段）与请求体编码断言 |
| `ios/BaiMaoCore/Tests/BaiMaoCoreTests/Library/LibraryAPITests.swift` | URLProtocol stub 覆盖各方法路径/HTTP 方法/body JSON/错误 detail |
| `ios/BaiMaoCore/Tests/BaiMaoCoreTests/Library/LibraryLogicTests.swift` | 筛选/搜索/排序/校验/文案/时长格式化边界测试 |
| `ios/BaiMaoApp/Sources/Features/Library/LibraryStore.swift` | `@MainActor @Observable LibraryStore`：状态、筛选计算属性、刷新、播放/清单/删除/保存/歌词匹配操作与 toast |
| `ios/BaiMaoApp/Sources/Features/Library/LibraryView.swift` | 磨耳朵页面：周清单卡片、导入区占位、全部曲库卡片、删除确认、`listen_recorded` 订阅 |
| `ios/BaiMaoApp/Sources/Features/Library/LibraryComponents.swift` | 卡片/小按钮/badge/pill tabs 通用视图 |
| `ios/BaiMaoApp/Sources/Features/Library/TrackEditSheet.swift` | 曲目编辑 Sheet：标题/作者/分类、匹配歌词、取消、保存 |
| `ios/BaiMaoApp/Sources/Features/Library/LibraryImportSection.swift` | T-20270102-016 导入区占位（保持 `init(store:model:)` 签名） |
| `ios/docs/library.md` | 本文件 |

## 2. 与 PWA `app/web/js/views/library.js` 对齐表

| PWA 功能/文案 | iOS 对应文件/方法 |
| --- | --- |
| `CATEGORY_TABS`（全部/儿歌/诗词/故事/歌曲） | `LibraryCategory.tabs` + `LibraryPillTabs` |
| `categoryLabel()`（未知默认儿歌） | `LibraryCategory.label(for:)` / `LibraryLogic.categoryLabel(_:)` |
| 周清单按分类过滤 | `LibraryLogic.filterWeekly(_:filter:)` → `LibraryStore.filteredWeekly` |
| 曲库分类过滤 + 搜索（title/pinyin/lyrics_text 小写包含，不匹配 author） | `LibraryLogic.filterTracks(_:filter:search:)` → `LibraryStore.filteredTracks` |
| 顺序播放 `POST /api/playback/control {action:"play_weekly"}`，toast `开始播放本周主听清单` | `LibraryStore.playWeekly()`（经 `SessionStore.withListeningPending`） |
| 单曲播放 `POST /api/tracks/{id}/play {prefer_mode}`，toast `已开始播放` | `LibraryStore.play(track:preferMode:)`（经 `withListeningPending`） |
| 加入/移出周清单 `POST /api/playlists/weekly/{id}` | `LibraryStore.toggleWeekly(track:inWeekly:)`，toast `已加入最近主听清单` / `已移出最近主听清单` |
| 周清单 ↑/↓ 交换，`PUT /api/playlists/weekly {track_ids}` | `LibraryLogic.swapWeeklyIds` + `canMoveUp/canMoveDown` → `LibraryStore.moveWeekly(from:to:)` |
| `audio_path` → `有音频` 否则 `${role}朗读` | `LibraryLogic.audioBadgeText(track:role:)`（角色名读 `model.session.state.settings.roleName`，空时回退 `白猫`） |
| 周清单副标题 `已听 X 遍 · 宝宝开口 Y 次` | `LibraryLogic.weeklySubtitle(track:)` |
| 曲库副标题 `[author · ]听过 X 遍 · 开口 Y 次[ · m:ss]` | `LibraryLogic.librarySubtitle(track:)` |
| `formatSeconds()`（向下取整 `m:ss`） | `LibraryLogic.formatSeconds(_:)` |
| `lyrics_text` 非空才显示 `念`（`prefer_mode:"tts"`） | `LibraryLogic.canRecite(track:)` |
| 仅非 `tts_only` 显示 `删`，二次确认 `确定删除这首曲目及其缓存音频吗？` | `LibraryLogic.canDelete(track:)` + `LibraryView` `.alert` + `LibraryStore.deleteTrack(_:)`，toast `已删除` |
| 周清单空态 `清单为空，从下方曲库点“+ 清单”加入即可。` / `当前分类下暂无曲目。` | `LibraryView.weeklySection` |
| 曲库标题 `📚 全部曲库（N）`、`主听`/`已缓存` badge、搜索占位 | `LibraryView.librarySection` / `libraryRow` |
| 编辑弹窗 `openEditTrackModal`：曲目名称 / 歌手·作者 / 所属分类 / 匹配歌词 / 取消 / 保存 | `TrackEditSheet` |
| 空标题 toast `歌名不能为空` | `LibraryLogic.validateTrackTitle(_:)` + `LibraryStore.saveTrack` |
| 保存 `PATCH /api/tracks/{id} {title, author, category}`，toast `已更新《title》` | `LibraryStore.saveTrack(id:title:author:category:)` |
| 匹配歌词 `POST /api/tracks/{id}/lyrics/fetch {title, author, force:true}` | `LibraryStore.matchLyrics(trackId:title:author:)` |
| 成功 toast `已匹配歌词：${matched_title \|\| title}（时长差 Xs）` | `LibraryLogic.lyricsSuccessToast(response:fallbackTitle:)`（时长按 JS 数字格式省略 `.0`） |
| 失败 toast `detail` 或 `未找到匹配歌词` | `LibraryStore.matchLyrics` |
| 作者为空且返回 `matched_artist` 回填输入框 | `TrackEditSheet.matchLyrics()` |
| `listen_recorded` 事件后刷新曲库 | `LibraryView` 注册 `SessionStore.addEventHandler`，`onDisappear` 移除 |
| 切 Tab 重新进入刷新 | `LibraryView.onAppear` 再次 `store.refresh()`（`LibraryStore.refresh` 对并发调用去重） |

说明：`settings_updated` 更新角色名无需额外订阅——页面直接读取 `model.session.state.settings.roleName`，`SessionStore` 的 `@Observable` 状态变化会驱动 SwiftUI 刷新。

## 3. REST 契约（`LibraryAPI.swift`）

| 方法 | HTTP | 路径 | 请求体 / Query | 返回 |
| --- | --- | --- | --- | --- |
| `fetchTracks(includeBlacklisted:category:search:)` | GET | `/api/tracks` | 可选 query：`include_blacklisted=true`（仅 true 时）、`category`、`search`；默认无参拉全量 | `[TrackDTO]`（取 `TracksResponse.tracks`） |
| `fetchWeeklyPlaylist()` | GET | `/api/playlists/weekly` | 无 | `[TrackDTO]`（取 `WeeklyPlaylistResponse.tracks`） |
| `playWeekly()` | POST | `/api/playback/control` | `{"action":"play_weekly"}` | `PlaybackControlResponse` |
| `playTrack(id:preferMode:)` | POST | `/api/tracks/{id}/play` | `{"prefer_mode":"auto"\|"tts"\|"audio"}` | `PlayTrackResponse` |
| `setTrackWeekly(id:inWeekly:)` | POST | `/api/playlists/weekly/{id}` | `{"in_weekly": bool}` | `[TrackDTO]`（取返回 `tracks`） |
| `replaceWeekly(trackIds:)` | PUT | `/api/playlists/weekly` | `{"track_ids":[Int]}` | `[TrackDTO]`（取返回 `tracks`） |
| `updateTrack(id:title:author:category:lyricsText:)` | PATCH | `/api/tracks/{id}` | 仅发送非 nil 字段（`title`/`author`/`category`/`lyrics_text`/`imagery_note`/`is_blacklisted`） | 解包 `{"track": ...}` 为 `TrackDTO` |
| `deleteTrack(id:)` | DELETE | `/api/tracks/{id}` | 无 | `DeleteTrackResponse`（`deleted`/`id`） |
| `fetchLyrics(trackId:title:author:force:)` | POST | `/api/tracks/{id}/lyrics/fetch` | `{"title":..., "author":..., "force":true}`（默认 true） | `LyricsFetchResponse` |

错误统一抛 `APIError`：FastAPI `{"detail": "..."}` / `{"detail":[{"msg":...}]}` 由 `APIClient.extractDetail` 解析为中文原因，`LibraryStore` 通过 `model.toast.show(...)` 显式反馈，不静默失败。

## 4. 纯逻辑规则（`LibraryLogic.swift`）

- **分类**：`all/song/poem/story/music` → `全部/儿歌/诗词/故事/歌曲`；未知或空分类在 `categoryLabel` 中回退“儿歌”。
- **周清单筛选**：仅按 `category` 过滤；`all` 或空串返回全量。
- **曲库筛选**：先按 `category` 过滤，再对 `search` 执行 `trim` + `lowercased()`，匹配 `title`、`pinyin`、`lyrics_text` 的小写包含；**不匹配 `author`**（对齐 PWA 客户端过滤）。空/纯空白搜索返回分类过滤后的全量。
- **排序**：`swapWeeklyIds(ids, from, to)` 交换两个合法下标的 id，越界或相同原样返回；`canMoveUp/Down(index:count:)` 控制首尾按钮禁用。PWA 只在周清单筛选为 `all` 时显示 ↑/↓，iOS 保持一致。
- **校验**：`validateTrackTitle` 对空/纯空白返回 `歌名不能为空`。
- **文案**：`audioBadgeText`、`weeklySubtitle`、`librarySubtitle`、`formatSeconds`、`lyricsSuccessToast` 严格对齐 PWA 字符串；`formatSeconds` 对负数/NaN/Infinity 回退 `0:00`。
- **条件按钮**：`canDelete = source_type != "tts_only"`；`canRecite = lyrics_text 非空`。

## 5. 编辑 Sheet 与歌词匹配流程（`TrackEditSheet`）

1. 曲库/周清单行点击 `改名` 打开 `TrackEditSheet`，初值取自该曲目（未知分类回退 `song`）。
2. `匹配歌词`：禁用按钮并显示 `匹配中...` → `store.matchLyrics(trackId:title:author:)` → `POST /api/tracks/{id}/lyrics/fetch`（`force: true`）。
   - 成功（`ok == true`）：toast `已匹配歌词：...`（含 `duration_diff_sec` 时追加 `（时长差 Xs）`），刷新曲库；若作者输入框为空且响应带 `matched_artist`，回填作者。
   - 未匹配（`ok == false`）：toast `detail`，否则 `未找到匹配歌词`。
   - 请求失败：toast `APIError` 中文原因（回退 `匹配歌词失败`）。
3. `取消`：关闭 Sheet（保存进行中禁用）。
4. `保存`：空标题本地 toast `歌名不能为空` 且不关闭；否则 `store.saveTrack` 发送 `PATCH /api/tracks/{id}`（trim 后的 title/author + category）→ 成功 toast `已更新《title》`、刷新并关闭 Sheet；失败 toast 中文原因。保存/匹配进行中按钮禁用防重复提交。

## 6. T-20270102-016 预留接口

- `LibraryImportSection(store: LibraryStore, model: AppModel)` 位于 `Features/Library/LibraryImportSection.swift`，当前仅显示占位文案 `在线获取与上传（T-20270102-016 接入）`；T-20270102-016 直接替换本文件内容，`LibraryView` 中的组件位置与初始化参数保持不变。
- `LibraryStore` 对外公开：`tracks`、`weekly`、`libraryFilter`、`weeklyFilter`、`librarySearch`、`isLoading`、`isMutating`、`errorMessage`、`refresh()`、`filteredWeekly`、`filteredTracks`；T-20270102-016 在导入完成后可直接 `await store.refresh()` 并复用 `model.api`（`APIClient`）。
- 本票不实现 `search-bilibili` / `import-url` / `upload` / `scan` 相关网络逻辑，也不新增上述接口方法。

## 7. 本地测试与手动验证

### 自动测试

```bash
xcrun swift test --package-path ios/BaiMaoCore    # 纯逻辑与 API 契约（XCTest + URLProtocol stub）
bash ios/scripts/test.sh                          # Core XCTest + Simulator 构建 + Info.plist 断言
.venv/bin/pytest -q                               # 后端回归
```

### 手动验证（模拟器/真机连接后端）

1. 启动后端并确认 `/api/tracks` 与 `/api/playlists/weekly` 可访问；进入“磨耳朵”Tab，确认周清单与全部曲库自动加载并显示计数。
2. 周清单卡片：点击 `▶️ 顺序播放` 开始播放并 toast `开始播放本周主听清单`（清单为空时 toast 后端 detail `本周主听清单为空，请先添加曲目`）；切换 全部/儿歌/诗词/故事/歌曲 筛选；仅“全部”下显示 ↑/↓，首尾禁用；点 ↑/↓ 顺序即时变更并持久化（`PUT /api/playlists/weekly`）；`移出` 后从周清单消失并 toast。
3. 全部曲库卡片：切换分类；在搜索框输入 `鹅鹅鹅`、`yong e`（大小写不敏感）验证即时本地过滤且不匹配作者；核对 `主听`/`已缓存` badge 与副标题（作者、听过/开口次数、时长）。
4. 单曲操作：`播` 播放并 toast `已开始播放`；带歌词曲目显示 `念`（`prefer_mode: tts`）；`+ 清单`/`移出清单` 切换并 toast；`tts_only` 曲目无 `删` 按钮；点击 `删` 弹出确认，确认后 toast `已删除` 并刷新。
5. 编辑 Sheet：点 `改名`，清空标题保存 → toast `歌名不能为空`；修改标题/作者/分类保存 → toast `已更新《...》` 并刷新关闭；作者留空点 `匹配歌词` → 按钮显示 `匹配中...`，成功 toast `已匹配歌词：...` 且作者回填 `matched_artist`，失败 toast `detail` 或 `未找到匹配歌词`。
6. 会话事件：让后端触发一次 `listen_recorded`（或模拟），页面曲库计数自动刷新；切到其他 Tab 再切回，页面重新拉取数据；断网/后端停机时进入页面应 toast 中文错误且不无限重试。
7. 角色名联动：在“设置”或后端更新 `role_name`（触发 `settings_updated`）后回到“磨耳朵”，无音频曲目的 badge 应显示 `<新角色名>朗读`。
