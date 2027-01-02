# 磨耳朵在线获取：B 站搜索、链接导入、多文件上传与扫描本地目录（T-20270102-016）

本页记录 iOS 磨耳朵页在线获取能力的实现范围、与 PWA `app/web/js/views/library.js` 的对齐关系、REST/multipart 契约、纯逻辑规则、长时间请求处理与手动验证步骤。周清单、曲库列表与编辑弹窗由 T-20270102-015 负责（见 [library.md](library.md)），本票仅替换 `LibraryImportSection` 占位组件。

## 1. 文件与职责

| 文件 | 职责 |
| --- | --- |
| `ios/BaiMaoCore/Sources/BaiMaoCore/LibraryImport/LibraryImportModels.swift` | 导入 DTO：`BilibiliCandidateDTO`、`BilibiliSearchResponse`、`TrackImportResponse`、`UploadedFilePart`、`UploadErrorItem`、`TrackUploadResponse`、`TrackScanResponse`（字段容错默认值、未知字段忽略） |
| `ios/BaiMaoCore/Sources/BaiMaoCore/LibraryImport/LibraryImportAPI.swift` | `extension APIClient`：`searchBilibiliCandidates`、`importTrackURL`、`uploadTracks`、`scanLocalTracks` 四个方法；导入/上传统一使用 `libraryImportTimeout = 180s` 长超时 |
| `ios/BaiMaoCore/Sources/BaiMaoCore/LibraryImport/LibraryImportLogic.swift` | `LibraryImportCategory`、`DirectImportRequest` 与 `LibraryImportLogic` 纯逻辑：分类选项、候选标题/URL 校验、toast 文案、扩展名白名单与文件名清洗、候选副标题 |
| `ios/BaiMaoCore/Tests/BaiMaoCoreTests/LibraryImport/LibraryImportModelsTests.swift` | DTO 样本解码（候选、import-url、upload created/errors、scan、缺字段） |
| `ios/BaiMaoCore/Tests/BaiMaoCoreTests/LibraryImport/LibraryImportAPITests.swift` | URLProtocol stub 覆盖路径/方法/JSON/multipart/长超时/错误 detail |
| `ios/BaiMaoCore/Tests/BaiMaoCoreTests/LibraryImport/LibraryImportLogicTests.swift` | 分类、标题规则、空 URL、全部 toast 文案、扩展名、文件名清洗、候选副标题边界 |
| `ios/BaiMaoApp/Sources/Features/Library/Import/LibraryImportStore.swift` | `@MainActor @Observable LibraryImportStore`：搜索候选、候选入库、链接导入、多文件上传、扫描本地目录的状态与 toast/刷新 |
| `ios/BaiMaoApp/Sources/Features/Library/Import/LibraryOnlineImportCard.swift` | 搜索/链接导入卡片子视图（关键词、分类 Picker、候选列表、URL 输入） |
| `ios/BaiMaoApp/Sources/Features/Library/Import/LibraryUploadCard.swift` | 本地上传卡片子视图（扫描按钮、文件多选 `.fileImporter`、分类 Picker、加入最近清单开关） |
| `ios/BaiMaoApp/Sources/Features/Library/LibraryImportSection.swift` | 保持 `init(store:model:)` 签名，持有 `@State importStore` 并在 `onAppear` 注入 `model` 与 `LibraryStore`，组合两张卡片 |
| `ios/docs/library-import.md` | 本文件 |

## 2. 与 PWA `library.js` 对齐表

| PWA 功能/文案 | iOS 对应文件/方法 |
| --- | --- |
| 卡片标题 `🌐 搜在线音频 / 粘贴链接入库` | `LibraryOnlineImportCard` |
| 搜索输入占位 `搜儿歌/诗词/故事/歌曲（如：小燕子、卡农）` | `LibraryOnlineImportCard`（`import-bili-query`） |
| 分类 `#bili-cat`（song/poem/story/music，默认 song） | `LibraryImportLogic.importCategories` + `LibraryImportStore.biliCategory` |
| 空 query toast `请输入搜索关键词` | `LibraryImportLogic.missingQueryToast` + `LibraryImportStore.search()` |
| 搜索中 toast `正在搜索 B站儿童音频...` | `LibraryImportLogic.searchProgressToast` + `LibraryImportStore.search()` |
| `POST /api/tracks/search-bilibili {query, category, auto_cache_first:false}` | `APIClient.searchBilibiliCandidates(query:category:)` |
| 空候选 toast `未找到符合儿童安全过滤的结果` | `LibraryImportLogic.searchCandidatesToast(count:)` |
| 候选副标题 `时长 m:ss · uploader` | `LibraryImportLogic.candidateSubtitle(candidate:)` |
| 候选按钮 `缓存入库` / `下载转码中...` | `LibraryOnlineImportCard.candidateRow` + `LibraryImportStore.importingCandidateIndex` |
| 候选入库 `POST /api/tracks/import-url`，title=`query.trim() \|\| cand.title`，`category=当前分类`，`add_to_weekly=true` | `LibraryImportLogic.candidateImportTitle(candidate:query:)` + `LibraryImportStore.importCandidate(at:)` |
| 候选入库成功 toast `已标准化缓存并加入本周清单`、清空候选并刷新曲库 | `LibraryImportLogic.candidateImportSuccessToast()` + `LibraryImportStore.importCandidate(at:)` |
| URL 输入占位 `或直接粘贴 B站/YouTube 链接一键响度标准化入库`（URL 键盘、自动大写关闭） | `LibraryOnlineImportCard.directURLRow`（`import-url-field`） |
| 空链接 toast `请先粘贴链接` | `LibraryImportLogic.missingURLToast` + `LibraryImportStore.importDirectURL()` |
| 导入中 toast `正在下载并做护耳响度标准化，请稍候...` | `LibraryImportLogic.directImportProgressToast` |
| 直接导入 `POST /api/tracks/import-url {url, category, add_to_weekly:true}`（不传 title） | `LibraryImportLogic.directImportRequest(url:category:)` + `APIClient.importTrackURL(url:title:category:addToWeekly:)` |
| 导入成功 toast `导入成功：《标题》`、清空输入并刷新曲库 | `LibraryImportLogic.directImportSuccessToast(title:)` + `LibraryImportStore.importDirectURL()` |
| 上传卡片标题 `📁 本地上传音频（支持多选）` + `扫描本地目录` 按钮 | `LibraryUploadCard`（`import-scan-button`） |
| 说明 `选择 MP3 / M4A / WAV 等音频文件，可多选`、同名古诗自动绑定说明 | `LibraryUploadCard` |
| 上传分类 `#upload-cat` 默认儿歌、`加入最近清单` 默认开 | `LibraryImportStore.uploadCategory = "song"`、`uploadToWeekly = true` |
| `.fileImporter` 多选音频（`.audio`）与 `accept` 扩展名白名单 | `LibraryUploadCard` + `LibraryImportLogic.allowedAudioExtensions` / `isAllowedAudio(filename:)` |
| 不合法扩展名跳过或提示 `不支持的音频格式：文件名` | `LibraryImportLogic.allowedAudioURLs(from:)` + `unsupportedUploadFormatToast(filename:)` |
| 上传中 toast `正在上传 N 个音频...`、按钮 `正在上传...` 禁用 | `LibraryImportLogic.uploadFilesDescription(count:)` + `LibraryImportStore.isUploading` |
| 多文件 multipart：重复 `files` part + 文本字段 `category`、`add_to_weekly`（`"true"`/`"false"`） | `APIClient.uploadTracks(files:category:addToWeekly:)` |
| 上传成功 toast `成功入库 N 首音频` 并刷新；仅 errors 时展示首个 `error` | `LibraryImportLogic.uploadSuccessToast(createdCount:)` + `LibraryImportStore.uploadFiles(_:)` |
| `POST /api/tracks/scan` 成功 toast `扫描完成，新发现 N 首音频` 并刷新 | `APIClient.scanLocalTracks()` + `LibraryImportStore.scanLocal()` |
| 失败统一 toast 中文 `detail`（4s） | `LibraryImportStore.errorText(_:fallback:)`（`APIError.server` 直接取 `detail`；网络错误兜底 `网络请求失败，请检查与白猫服务的连接`） |

说明：PWA 上传卡片的“电脑拖拽”场景在 iOS 不存在，本票不实现拖拽，仅保留 `.fileImporter` 多选；后端同步返回上传结果，不实现进度百分比，以进行中按钮态表达。

## 3. REST 契约（`LibraryImportAPI.swift`）

| 方法 | HTTP | 路径 | 请求体 | 超时 | 返回 |
| --- | --- | --- | --- | --- | --- |
| `searchBilibiliCandidates(query:category:)` | POST | `/api/tracks/search-bilibili` | JSON：`{"query":..., "category":..., "auto_cache_first":false}` | 默认 30s | `[BilibiliCandidateDTO]`（取 `BilibiliSearchResponse.candidates`） |
| `importTrackURL(url:title:category:addToWeekly:)` | POST | `/api/tracks/import-url` | JSON：`{"url":..., "title":...（nil 省略）, "category":..., "add_to_weekly":bool}` | 180s（`libraryImportTimeout`） | `TrackDTO`（解包 `TrackImportResponse.track`） |
| `uploadTracks(files:category:addToWeekly:)` | POST | `/api/tracks/upload` | `multipart/form-data`：每个 `UploadedFilePart` 以 `name="files"` 追加（含 filename/Content-Type/二进制）；文本字段 `category`、`add_to_weekly`=`"true"`/`"false"` | 180s（`libraryImportTimeout`） | `TrackUploadResponse`（`created`、`errors`） |
| `scanLocalTracks()` | POST | `/api/tracks/scan` | 无 body | 默认 30s | `Int`（取 `TrackScanResponse.added`） |

- `UploadedFilePart.contentType` 为 nil 时 multipart part 使用 `application/octet-stream`。
- 长耗时路径通过 `APIClient.transfer` / `APIClient.upload` 的 `timeout` 覆盖实现，不依赖修改 `Core/APIClient.swift`；请求在后台 `async/await` 执行且按钮禁用，UI 不阻塞。
- 错误统一抛 `APIError`：FastAPI `{"detail": "..."}` / `{"detail":[{"msg":...}]}` 由 `APIClient.extractDetail` 解析为中文原因，Store 用 `model.toast.show(..., duration: 4.0)` 显式反馈，不静默失败。

## 4. 纯逻辑规则（`LibraryImportLogic.swift`）

- **分类**：`importCategories` 为 `song/poem/story/music` → `儿歌/诗词/故事/歌曲`，默认 `song`。
- **候选标题**：`candidateImportTitle(candidate:query:)` 中 `query` trim 后非空取 `query`，否则取 `candidate.title`；`add_to_weekly` 固定 `true`、`category` 取当前选择。
- **链接校验**：`directImportRequest(url:category:)` 对 URL trim 后为空返回 `nil`；否则返回 `DirectImportRequest`（`title=nil`、`addToWeekly=true`）。
- **Toast 文案**：`searchCandidatesToast(count:)`（0 → `未找到符合儿童安全过滤的结果`，>0 → `nil`）、`candidateImportSuccessToast`、`directImportSuccessToast(title:)`、`uploadSuccessToast(createdCount:)`、`scanSuccessToast(added:)`、`uploadFilesDescription(count:)` 与缺失 query/URL、上传进度、不支持格式文案，全部与 PWA 一致。
- **音频扩展名**：`allowedAudioExtensions = ["mp3","m4a","wav","flac","ogg","opus","aac"]`；`isAllowedAudio(filename:)` 大小写不敏感；`sanitizeUploadFilename(path:)` 取 `lastPathComponent`。
- **上传辅助**：`allowedAudioURLs(from:)` 按原顺序过滤合法 URL；`uploadedFilePart(filename:data:contentType:)` 校验扩展名并清洗文件名；`uploadedFileParts(from:readData:)` 通过注入的读取闭包顺序读取合法 URL（UI 在后台任务中处理 security-scoped 访问后传入）。
- **候选副标题**：`candidateSubtitle(candidate:)` 输出 `时长 m:ss`（复用 `LibraryLogic.formatSeconds`），`uploader` 非空时追加 ` · uploader`。

## 5. UI 状态与流程（`LibraryImportStore` + 卡片）

1. **搜索候选**：`search()` 空 query → toast `请输入搜索关键词`；否则 `isSearching = true`（搜索按钮禁用）→ toast 搜索中 → `searchBilibiliCandidates` → 候选写入 `candidates`；0 条时 toast 过滤为空；失败 toast 中文 detail（4s）。
2. **候选缓存入库**：点击某行 `缓存入库` → `importingCandidateIndex = index`，该行按钮显示 `下载转码中...` 且所有候选按钮禁用 → `importTrackURL(url:cand.url, title:candidateImportTitle, category:biliCategory, addToWeekly:true)` → 成功 toast `已标准化缓存并加入本周清单`、清空 `candidates`、`await libraryStore.refresh()`；失败 toast detail（4s）；`defer` 清除进行中态。
3. **粘贴链接导入**：`importDirectURL()` 空链接 → toast `请先粘贴链接`；否则 `isImportingURL = true`（导入按钮禁用）→ toast 导入中 → `importTrackURL(url:trimmed, title:nil, category:biliCategory, addToWeekly:true)` → 成功清空输入框、toast `导入成功：《title》`、刷新曲库；失败 toast detail（4s）。
4. **多文件上传**：`.fileImporter(allowedContentTypes: [.audio], allowsMultipleSelection: true)` 选择后调用 `uploadFiles(_:)`：
   - 先按 `isAllowedAudio` 过滤；全部不合法时 toast `不支持的音频格式：文件名` 并返回；合法文件跳过不合法项。
   - `isUploading = true`（上传按钮显示 `正在上传...` 并禁用）→ toast `正在上传 N 个音频...`。
   - 在 `Task.detached` 后台逐个 `startAccessingSecurityScopedResource()` / `defer stopAccessingSecurityScopedResource()` 读取 `Data`，构造 `UploadedFilePart`。
   - `uploadTracks(files:category:uploadCategory, addToWeekly:uploadToWeekly)`：成功且 `created` 非空 → toast `成功入库 N 首音频` 并刷新曲库；`created` 为空且仅有 `errors` → toast 首个 `error`（4s）；失败 toast detail（4s）；`defer` 复位 `isUploading`。
5. **扫描本地目录**：`scanLocal()` 置 `isScanning`（扫描按钮禁用）→ `scanLocalTracks()` → 成功 toast `扫描完成，新发现 N 首音频` 并刷新曲库；失败 toast detail（4s）；`defer` 复位。
6. **注入**：`LibraryImportSection` 保持 `init(store:model:)`，`body` 创建 `@State private var importStore = LibraryImportStore()`，`onAppear` 调用 `importStore.attach(model:libraryStore:)`；`LibraryView` 既有嵌入位置与初始化参数不变。

## 6. 本地测试与手动验证

### 自动测试

```bash
xcrun swift test --package-path ios/BaiMaoCore    # DTO / API 契约（URLProtocol stub）/ 纯逻辑
bash ios/scripts/test.sh                          # Core XCTest + Simulator 构建 + Info.plist 断言
.venv/bin/pytest -q                               # 后端回归
```

### 手动验证（模拟器/真机连接后端）

1. 启动后端并确认 `/api/tracks/search-bilibili`、`/api/tracks/import-url`、`/api/tracks/upload`、`/api/tracks/scan` 可访问；进入“磨耳朵”Tab，确认导入区两张卡片显示在周清单与全部曲库之间，标题、说明与占位符与 PWA 一致。
2. **搜索候选**：关键词留空点 `搜索` → toast `请输入搜索关键词`；输入 `小燕子` 选择 `儿歌` → 搜索按钮禁用，成功展示候选标题与副标题 `时长 m:ss · uploader`；输入无结果关键词（如 `zzzzzz`）→ toast `未找到符合儿童安全过滤的结果`。
3. **候选缓存入库**：点击候选 `缓存入库` → 按钮变为 `下载转码中...` 且禁用 → 成功后 toast `已标准化缓存并加入本周清单`、候选列表清空，全部曲库出现新曲目（`已缓存`/`主听` 标记）并回到周清单。
4. **粘贴链接导入**：链接留空点 `导入` → toast `请先粘贴链接`；粘贴 B 站/YouTube 链接 → toast `正在下载并做护耳响度标准化，请稍候...`，期间按钮禁用；成功后输入框清空、toast `导入成功：《标题》` 并刷新曲库；粘贴非法链接 → toast 后端中文 detail（4s）。
5. **多文件上传**：默认分类 `儿歌`、`加入最近清单` 开；点 `选择音频文件` 多选若干 mp3/m4a/wav → toast `正在上传 N 个音频...`，按钮显示 `正在上传...` 并禁用；成功后 toast `成功入库 N 首音频`，曲库出现新曲目。选择 `.txt` 等非音频/不合法扩展名 → 不发送请求并 toast `不支持的音频格式：文件名`。上传同名古诗音频（如 `咏鹅.mp3`）应绑定到已有古诗条目。
6. **扫描本地目录**：点击 `扫描本地目录`（进行中禁用）→ 成功 toast `扫描完成，新发现 N 首音频` 并刷新曲库；后端停机时 toast 中文失败原因。
7. **失败反馈**：停掉后端后分别执行搜索/导入/上传/扫描，均应 toast 中文错误（`网络请求失败，请检查与白猫服务的连接` 或后端 detail），不得静默失败；验证期间按钮禁用不重复发送。
8. **回归**：确认 `LibraryView` 周清单、全部曲库、编辑 Sheet 与歌词匹配未受影响；`git status --porcelain` 干净。
