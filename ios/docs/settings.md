# 设置（T-019）

本页是 iOS 原生版的「设置」Tab，逐项对齐 PWA 的 `app/web/js/views/settings.js`（分组/字段/文案/交互）、`app/api/routes_settings.py`（健康检查、设置 PATCH、测试连接/试听契约）与 `app/api/routes_playback.py::get_audio_devices`（音频设备枚举）。另有一个原生专属的「白猫服务连接」入口：配置白猫服务地址（默认 `http://win-desk.local:8686`，持久化在 `UserDefaults`，校验/持久化/重连由 T-012/T-013 的 `ServerConfigStore` 与 `AppModel.updateServerBaseURL` 提供）。

## 1. 文件与职责

| 路径 | 职责 |
| --- | --- |
| `BaiMaoCore/Sources/BaiMaoCore/Settings/SettingsModels.swift` | `AudioDeviceDTO`、`AudioDevicesResponse`、`TestLLMResponse`、`TestTTSResponse`、`SettingsPatch`（强类型字段 → `[String: JSONValue]`）；`ServerConfig.currentDisplayString` 展示别名 |
| `BaiMaoCore/Sources/BaiMaoCore/Settings/SettingsAPI.swift` | `APIClient` 扩展：`fetchHealth` / `fetchSettings` / `patchSettings` / `testLLMConnection` / `testTTSVoice` / `fetchAudioDevices` |
| `BaiMaoCore/Sources/BaiMaoCore/Settings/SettingsLogic.swift` | 纯逻辑：`StatusDot`、引擎状态推导（LLM/KWS/VAD/ASR/TTS）、输出设备筛选/去重/rank/匹配、四组选项列表（超时/思考预算/古诗语速/TTS 引擎与音色）、高级字段显隐、PATCH 构造与数值换算、`mergeSettings`、全部 toast 与页面文案常量 |
| `BaiMaoCore/Tests/BaiMaoCoreTests/Settings/*` | `SettingsModelsTests`、`SettingsAPITests`（`MockURLProtocol` stub）、`SettingsLogicTests` |
| `BaiMaoApp/Sources/Features/Settings/SettingsStore.swift` | `@MainActor @Observable` 页面商店：`health`/`settings`/`devices`/`isLoading`/`isSaving`/`serverAddressText`/`isApplyingServer`，并发 `refresh`、`patch` 统一自动保存与回滚、逐字段动作、服务器重连、测试连接/试听与底座入口 |
| `BaiMaoApp/Sources/Features/Settings/SettingsView.swift` | 零参 `SettingsView()` 根视图：服务器连接卡、本地引擎状态卡、8 个分组卡片与高级 Sheet 入口；文本草稿、480ms 防抖、失焦/提交、WS `settings_updated` 订阅 |
| `BaiMaoApp/Sources/Features/Settings/SettingsAdvancedSheet.swift` | `高级设置` Sheet：LLM 地址/模型、TTS 引擎、条件显示的 Qwen3 API 地址/音色、`试听`、`测试连接`、`完成`/`×` 关闭与字段自动保存 |
| `BaiMaoApp/Sources/Features/Settings/SettingsComponents.swift` | 设置卡片、行标题、开关行、下拉行、文本字段容器与输入样式、小按钮/主按钮、状态圆点/状态行 |

## 2. 分组/字段对齐表（iOS ↔ PWA `settings.js`）

| 分组 | PWA 字段 / 控件 | iOS 控件 | `SettingsStore` 方法 / PATCH 键 |
| --- | --- | --- | --- |
| 服务器连接（原生专属） | 无（iOS 原生新增） | `TextField`（`keyboardType(.URL)`，占位 `http://win-desk.local:8686`）+ `保存并重连` 按钮；显示版本/局域网 IP 与 WS 在线状态；说明文案 | `applyServerAddress(model:)`（校验/持久化/重连由 `AppModel.updateServerBaseURL` 完成） |
| 本地引擎状态 | `刷新`、`编辑` + 大模型/唤醒与端点/语音识别/语音合成 4 行 | 标题栏 `刷新`/`编辑` + 4 行圆点/标签/值（大模型行附 detail） | `refreshStatus()` / `showingAdvanced` → `SettingsAdvancedSheet` |
| 连续对话 | `#set-continuous-enabled`（switch）、`#set-continuous-timeout`（select） | `Toggle` + `Picker`（`timeoutOptions`，关闭连续对话时禁用置灰） | `setContinuousConversationEnabled` → `continuous_conversation_enabled`；`setContinuousTimeout` → `continuous_conversation_timeout_sec` |
| 回答方式 | `#set-deep-thinking`（switch）、`#set-thinking-budget`（select） | `Toggle`（`深度思考` = `!llm_disable_thinking`）+ `Picker`（`thinkingBudgetOptions`，关闭深度思考时禁用置灰） | `setDeepThinkingEnabled` → `llm_disable_thinking`（取反）；`setThinkingBudget` → `llm_thinking_budget_tokens` |
| 唤醒与称呼 | `#set-role-name`、`#set-wake-word`、`#set-child-name`、`#set-child-age`（number 6…96） | 4 个 `TextField`；月龄数字键盘，输入后按 `SettingsLogic.childAgeValue` 解析并 clamp 到 6…96 | `commitRoleName` → `role_name`；`commitWakeWord` → `wake_word`；`commitChildName` → `child_name`；`commitChildAge` → `child_age_months` |
| 声音与护耳 | `#set-output-device`（select）、`#set-volume-cap`（range 20–100）、`#set-poem-pace`（select）、`#set-local-mic`（switch）、`#set-input-device`（text） | 设备 `Picker`（`outputOptions`：系统默认输出 + 设备列表）、音量上限 `Slider`（20…100，显示 `${percent}%`）、语速 `Picker`（`poemPaceOptions`）、无线麦 `Toggle`、关键词 `TextField`（占位 `例如：Wireless Mic / USB`） | `setOutputDevice` → `output_device_name`（空值 = 系统默认）；`setVolumeCapPercent` → `max_volume_cap`（`Double(percent)/100`）；`setPoemPace` → `poem_target_chars_per_sec`；`setEnableLocalMic` → `enable_local_mic`；`commitInputDeviceName` → `input_device_name` |
| 内容与记录 | `#set-auto-clips`（switch）、`#set-bilibili-search`（switch） | 2 个 `Toggle` | `setAutoSaveUtteranceClips` → `auto_save_utterance_clips`；`setEnableBilibiliSearch` → `enable_bilibili_search` |
| 旧手机纯黑常驻底座 | 说明文案 + `#btn-enter-dock` | 说明 `SettingsLogic.dockDescription(wakeWord:)` + 主按钮 `启动纯黑桌面收音底座模式` | `enterDock(model:)` → `model.session.enterDockMode()`（进入后由 T-014 的底座全屏层接管；失败 toast 由 `SessionStore` 给出） |
| 高级设置 Sheet | `#adv-llm-url`、`#adv-llm-model`、`#adv-tts-engine`、`#adv-qwen3-api-url`、`#adv-qwen3-voice` + `试听`、`#adv-test-llm`、`#adv-done` | 同名 `TextField`/`Picker`；`×` 与 `完成` 关闭；`试听` 请求中显示 `试听中...`；`测试连接` 请求中显示 `测试中...` | `commitLLMBaseUrl` → `llm_base_url`；`commitLLMModel` → `llm_model`；`setTTSEngine` → `tts_engine`；`commitQwen3APIUrl` → `qwen3_tts_api_url`；`setQwen3Voice` → `qwen3_tts_voice`；`runTestLLM()`；`runTestTTS()` |

### 文案与选项

所有分组标题、说明文案、占位符、提示与按钮标题集中在 `SettingsLogic`，逐字对齐 `settings.js`（如 `唤醒或点按说完后继续聆听；说“退下吧”会关闭本模式并回到待唤醒`、`任何播控都无法超过此安全阈值`、`在 GPU 机器运行 python -m app.ai.tts.server --host 0.0.0.0 --port 50080` 等）。

- `timeoutOptions(current:)`：基准 `0`（持续（仅前台））/`30`/`60`/`90`/`120` 秒；当前值不在基准中时追加 `"\(current) 秒"`；**始终按 value 升序排序（0 在最前）**。
- `thinkingBudgetOptions(current:)`：基准 `64/128/192/256` 对应 `简短/适中/较深入/充分（约 N token）`；自定义当前值追加 `"约 \(current) token"` 后升序。
- `poemPaceOptions(current:)`：基准 `1.7/1.85/2.0` 对应 `慢读启蒙/舒缓适中/偏快自然`；与基准差值 `>= 0.005` 时追加 `"\(current) 字/秒"`（数字格式化去掉整数的 `.0`）后升序。
- `ttsEngineOptions`：`qwen3` / `qwen3_api` / `cosyvoice` / `system` 四项；`resolvedTTSEngine` 对空值/未知值回落 `qwen3`。
- `qwen3VoiceOptions`：`serena` / `vivian` / `sohee` / `uncle_fu` / `dylan` / `eric` 六项；`resolvedQwen3Voice` 大小写不敏感匹配，空值/未知值回落 `serena`。
- 显隐：`showQwen3APIURL(ttsEngine:)` 仅 `qwen3_api`；`showQwen3Voice(ttsEngine:)` 为 `qwen3` 或 `qwen3_api`（Sheet 传入 `resolvedTTSEngine` 后的下拉值，与 PWA 下拉显隐一致）。

## 3. 状态摘要与输出设备算法

### 3.1 引擎状态（`SettingsLogic`）

| 行 | 圆点 | 值 | 备注 |
| --- | --- | --- | --- |
| 大模型 | `llm.online` → online；否则 `llm.server_reachable` → warn；否则 offline | `${就绪 \| 模型未加载 \| 未连接} · ${resolvedModel}` | `resolvedModel`：`settings.llm_model` 非空且非 `auto` 时用其值，否则 `engines.llm.available_models.first ?? "自动探测"`；`detail` 取 `engines.llm.detail`（卡片在大模型行下展示） |
| 唤醒与端点 | `kws.ready` → online/offline | `KWS ${就绪\|待就绪} · VAD ${就绪\|待就绪}` | 圆点只看 KWS |
| 语音识别 | `asr.ready` → online/offline | `${就绪\|待就绪} · SenseVoice` | 固定 SenseVoice 文案 |
| 语音合成 | `tts.ready` → online/offline | `${name} · ${就绪\|待就绪}` | `name` 取 `engines.tts.name` 非空 → `settings.tts_engine` 非空 → `"TTS"` |

圆点颜色：online 绿（`Theme.sage` + 软光晕）、warn 橙（`#D99A2B` + 暖光晕）、offline 灰红（`Theme.danger`），对齐 PWA `.status-dot`。

### 3.2 输出设备筛选（`outputOptions(devices:settings:)`）

严格移植 `settings.js` 顶部逻辑：

1. 过滤 `is_hfp_warning == true` 的设备得到 `nonHfp`；
2. `wasapi = nonHfp` 中 `hostapi` 大小写不敏感包含 `WASAPI` 的设备；`candidates = wasapi.isEmpty ? nonHfp : wasapi`；`showHostApiTag = wasapi.isEmpty`；
3. 跳过 `name.trim` 为空、包含 `声音映射器`、等于 `主声音驱动程序` 的设备；
4. 按 `name.trim` 去重：同 name 保留 hostapi rank 更高者；rank：`WASAPI=3` > `DIRECTSOUND=2` > `MME=1` > 其他 `0`（大小写不敏感，子串匹配）；rank 相同或更低保留先出现对象；输出顺序按首次出现；
5. 选中目标 `target = (resolved_output_device 非空 ? resolved_output_device : output_device_name).lowercased()`；非空时先精确匹配 `name.lowercased() == target`，再包含匹配 `name.lowercased().contains(target)`；`matchedName` 为命中设备原始 name，无命中为 `nil`；
6. 选项第一项固定 `value: ""` / `label: "系统默认输出"` / `isSelected: matchedName == nil`；设备项 `value = d.name`，`label = showHostApiTag && hostapi 非空 ? "\(d.name) [\(hostapi)]" : d.name`，`isSelected = (matchedName == d.name)`。

## 4. API 契约

所有请求通过 `AppModel.api`（`APIClient`）发起；测试全部用 `MockURLProtocol` stub 与样本 JSON，不访问真实后端。

| 方法 | 路径 | Body | 成功响应 | 失败与错误文案 |
| --- | --- | --- | --- | --- |
| `fetchHealth()` | `GET /api/health` | 无 | `HealthResponse`（含 `version`、`lan_ip`、`engines.*`） | `APIError` 中文描述；刷新兜底 `刷新状态失败` |
| `fetchSettings()` | `GET /api/settings` | 无 | 响应 `{"settings": SettingsDTO}`，返回 `settings` | 缺 `settings` 字段抛 `.decoding` |
| `patchSettings(_:)` | `PATCH /api/settings` | `[String: JSONValue]`（`Content-Type: application/json`） | 响应 `{"settings": SettingsDTO}`，返回后端回写的完整 `settings` | 优先展示 FastAPI `detail`；保存兜底 `保存失败` |
| `testLLMConnection()` | `POST /api/settings/test-llm` | 无（无 `Content-Type`） | `TestLLMResponse` | online → `连通成功（Nms）：示例回复`；否则 `error` 非空取 `error`，缺省 `连接失败`；网络错误展示 `errorDescription` |
| `testTTSVoice()` | `POST /api/settings/test-tts` | 无（无 `Content-Type`） | `TestTTSResponse` | 成功 toast `试听成功：${actual_detail ?? engine ?? ""} (Nms)`；网络错误兜底 `试听失败` |
| `fetchAudioDevices()` | `GET /api/audio/devices` | 无 | `AudioDevicesResponse`（`current_output`、`current_local_mic`、`outputs`、`inputs`） | `APIError` 中文描述 |

### 自动保存与失败回滚

- **统一入口**：`SettingsStore.patch(_:rollback:)` 调 `patchSettings`；成功用返回的完整 `settings` 替换本地状态并 toast `已自动保存`（1.3s）；失败 toast 中文错误（`APIError` / `LocalizedError` 优先，缺省 `保存失败`，3.6s）并执行 `rollback`。`isSaving` 通过活动请求计数反映，但不阻塞并发字段（允许逐字段独立提交，参考 PWA `bindAuto*`）。
- **开关 / 下拉 / 滑杆（乐观更新 + 回滚）**：`mutate` 先把字段记入 `pendingFields`（控件禁用防连点）、乐观改本地 `settings`、调用 `patch`；失败恢复动作开始前的完整 `settings` 快照。对应控件在 pending 期间禁用/置灰；连续对话/深度思考关闭时联动禁用静默等待/思考长度。
- **文本字段（防抖 480ms + 失焦/提交）**：`SettingsView` / `SettingsAdvancedSheet` 维护本地草稿 `drafts`、`lastSubmitted` 基线与 `@FocusState`；输入后 480ms 防抖提交，`onSubmit` 与失焦立即提交，草稿与基线相同不重复 PATCH；成功后同步后端 trim/默认值（失焦时），失败恢复上一次成功值。编辑期间通过 `SettingsStore.editingFields` 抑制 WS `settings_updated` 外部合并；非编辑态收到 `settings_updated` 用 `SettingsLogic.mergeSettings` 按字段合并部分字段。
- **音量上限**：拖动中只更新本地百分比（20…100），松手提交 `SettingsLogic.volumeCapValue(percent:)`（`Double(percent)/100`，范围 clamp 20…100）；失败恢复滑块显示与 store 快照。默认 `max_volume_cap = 0.70` → 70%。
- **取消处理**：页面/任务取消（`CancellationError` / `URLError.cancelled`）不弹错误 toast；挂起中的 `refresh` 用 generation 丢弃过期结果。
- **无静默失败**：加载、保存、测试连接、试听、服务器地址校验失败均 toast 中文原因；页面初始失败时卡片按 `SettingsDTO()` / `HealthResponse()` 默认值展示空状态，不崩溃。

## 5. 服务器地址配置与重连流程（原生专属）

1. 根视图 `.task` 中 `store.attach(model:)`、`store.serverAddressText = model.serverConfig.currentDisplayString`（`ServerConfig.currentDisplayString` 为 `baseURLString` 的展示别名）并 `await store.refresh()`。
2. 用户点击 `保存并重连` → `SettingsStore.applyServerAddress(model:)` → `model.updateServerBaseURL(serverAddressText)`：
   - 校验失败（`ServerConfigError`，如空、仅 http/https、缺主机、非法端口）→ `AppModel` 返回 `.failure`，保持原持久化地址与 `ServerBaseURLHolder` 不变，toast 中文校验错误（4s）。
   - 校验成功 → `serverConfigStore.update` 写入 `UserDefaults`（键 `baimao.server_base_url`）→ 更新 `AppModel.serverConfig` 与 `ServerBaseURLHolder`（`APIClient` 立即使用新基址）→ **内部同步调用 `session.reconnect()`** 重新建立 WebSocket（`AppModel.updateServerBaseURL` 的实现，T-013 提供）。
3. `applyServerAddress` 成功后把输入框归一化为 `model.serverConfig.currentDisplayString`、toast `服务器地址已更新，正在重新连接...`，再 `await store.refresh(forceDevices: true)` 从新地址重新拉取 health/settings/devices。
4. 说明文案：`原生 App 通过家庭内网 HTTP 8686 直连白猫服务（默认 http://win-desk.local:8686），无需安装根证书`；版本/局域网 IP 来自 `health.version` / `health.lan_ip`，WS 在线状态来自 `session.state.wsOnline`。

## 6. 手动验证步骤（连真实后端）

自动化覆盖纯逻辑、API 契约与模拟器编译；以下需连接真实白猫服务与音箱：

1. **进入设置页**：切到「设置」Tab；确认卡片顺序为 服务器连接 → 本地引擎状态 → 连续对话 → 回答方式 → 唤醒与称呼 → 声音与护耳 → 内容与记录 → 旧手机纯黑常驻底座；顶部卡片显示版本/局域网 IP 与 `WebSocket 已连接`。
2. **状态摘要与刷新**：确认 4 行状态圆点/文案与后端实际引擎一致（停掉 LM Studio 后大模型行应变橙 `模型未加载` 或灰红 `未连接` 并显示 detail）；点 `刷新` 确认 toast `状态已刷新` 且设备列表重新拉取。
3. **角色名/唤醒词自动保存**：修改 `伴侣角色名`/`语音唤醒词`，停止输入约 0.5s 或点键盘完成/失焦，确认 toast `已自动保存`，后端 `GET /api/settings` 反映新值；断开后端再改一次，确认 toast 中文网络错误且输入框回滚到上次成功值。
4. **连续对话联动**：关闭 `开启连续对话`，确认 toast `已自动保存` 且 `静默等待` 下拉禁用置灰；重新开启恢复可选；切换 `静默等待` 项确认 PATCH 并保存。
5. **深度思考与预算**：关闭 `深度思考` 确认 PATCH 为 `llm_disable_thinking: true` 且 `思考长度上限` 禁用置灰；开启后修改预算为自定义值（可选列表兜底）确认保存。
6. **唤醒与称呼**：修改 `宝宝昵称` 与 `月龄`（输入 `3` 或 `200` 确认被 clamp 到 6/96 并自动保存）。
7. **输出设备列表与选择**：确认 `音频输出设备` 默认优先 WASAPI（无 WASAPI 时标签带 `[hostapi]`），无 HFP/映射器/主驱动重复项；选择设备后 toast `已自动保存`，后端 `resolved_output_device` 更新；选 `系统默认输出` 提交空字符串。
8. **音量上限与古诗语速**：拖动音量滑杆观察百分比实时变化，松手后 toast `已自动保存` 且后端 `max_volume_cap` 等于 `percent/100`；切换古诗朗诵语速确认保存；将音量滑杆拖到 20%/100% 验证边界。
9. **本地无线麦与内容开关**：切换 `PC 本地无线麦常驻监听`、填写关键词、切换 `自动保存宝宝原声`/`联网补齐曲库`，逐项确认自动保存与后端设置生效。
10. **高级设置 · 测试连接**：点 `编辑` 打开高级 Sheet；确认显示 LLM 地址/模型、TTS 引擎；点 `测试连接` 按钮变 `测试中...`，成功后 toast `连通成功（Nms）：...`（停 LM Studio 后显示后端 error 文案）。
11. **高级设置 · 引擎显隐与试听**：切换 TTS 引擎为 `qwen3_api` 确认出现 `Qwen3-TTS API 地址`；切到 `qwen3`/`qwen3_api` 显示音色下拉与 `试听`，切到 `cosyvoice`/`system` 隐藏音色；点 `试听` 按钮变 `试听中...`，先自动保存引擎/音色再 toast `试听成功：... (Nms)`；分别验证 API 地址/模型字段自动保存与失败回滚；点 `×`/`完成` 关闭。
12. **改服务器地址后重连仍可用**：把地址改为错误值（如 `ftp://x` 或空）点 `保存并重连`，确认 toast 中文校验错误且原连接保持；改为正确地址（可省略 `http://`/`:8686` 验证归一化）点保存，确认 toast `服务器地址已更新，正在重新连接...`、WS 自动重连、状态卡与设备列表按新地址刷新；重启 App 确认地址已持久化。
13. **底座入口**：点 `启动纯黑桌面收音底座模式`，确认调用 `session.enterDockMode()`（进入后由 T-014 的 `DockOverlay` 全屏接管）；在无麦克风权限/启动失败场景确认出现会话层错误 toast。
14. **显式错误反馈**：关闭后端后进入页面/修改任意字段/测试连接/试听，确认全部有中文 toast，不静默、不崩溃。

## 7. 测试命令

```bash
xcrun swift test --package-path ios/BaiMaoCore   # 纯逻辑 XCTest（含 Settings/）
bash ios/scripts/test.sh                         # 上述 + 模拟器构建 + Info.plist 断言
.venv/bin/pytest -q                              # Python 后端回归
```

## 8. 备注

- 未修改 `app/**`、`tests/**`、`Core/**`、`Session/**`、其他 Features、`project.yml`、`scripts/**`；设置接口以 `extension APIClient` 形式放在 `Settings/SettingsAPI.swift`。
- 复用 T-012 的 `SettingsDTO` / `HealthResponse` / `JSONValue` / `ServerConfig` / `AppModel.updateServerBaseURL` 与 T-013 的 `SessionStore`（`state.settings` / `state.wsOnline` / `addEventHandler` / `enterDockMode` / `reconnect`），不重复定义 DTO 或会话能力。
- 未实现上传家长参考音频入口（PWA 设置页当前未暴露，非对齐项）。
- 工单提到的 `model.serverConfig.currentDisplayString` 在 T-012 的 `ServerConfig` 中只有 `baseURLString`；本票在 `Settings/SettingsModels.swift` 用 `ServerConfig` 扩展提供 `currentDisplayString`（返回 `baseURLString`），不修改 `Core/ServerConfig.swift`。
- 工单提到的 `testTSToast` 命名笔误与 `testTTSToast` 并存为一个兼容别名，主实现为 `SettingsLogic.testTTSToast(_:)`。
