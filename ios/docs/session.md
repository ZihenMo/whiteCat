# 语音采集与实时会话（T-013）

本票实现 iOS 原生 App 的语音输入与 WebSocket 实时会话层，完整替代 PWA 的 `app/web/js/audio_capture.js` + `app/web/js/app.js` + `views/home.js` 语音链路。

## 1. 目录与职责

| 路径 | 职责 |
| --- | --- |
| `BaiMaoCore/Sources/BaiMaoCore/Session/PCMConversion.swift` | 16kHz 单声道 Int16 PCM 下采样、小端字节序列化、RMS 电平公式 |
| `BaiMaoCore/Sources/BaiMaoCore/Session/SessionState.swift` | `InteractionState`、`SessionState`、`effectiveState`、`isStoppable` |
| `BaiMaoCore/Sources/BaiMaoCore/Session/SessionContracts.swift` | `CaptureMode`、`AudioCaptureControlling`、`SessionAPI`、`PlaybackControlResult` |
| `BaiMaoCore/Sources/BaiMaoCore/Session/APIClient+Session.swift` | `APIClient: SessionAPI`：`interruptPlayback`、`fetchSettingsSnapshot` |
| `BaiMaoCore/Sources/BaiMaoCore/Session/SessionStore.swift` | `@MainActor @Observable` 全局会话状态机、事件分发、动作与命令顺序 |
| `BaiMaoApp/Sources/Session/AudioCaptureService.swift` | `AVAudioEngine`/`AVAudioSession` 采集、权限/中断/路由处理 |
| `BaiMaoApp/Sources/App/AppModel.swift` | 持有 `session: SessionStore`，`bootstrap()` 幂等连接、`updateServerBaseURL` 后重连 |
| `BaiMaoApp/Sources/App/BaiMaoApp.swift` | `scenePhase` 前后台接线 |
| `BaiMaoCore/Tests/BaiMaoCoreTests/Session/` | PCM/状态/事件/动作/命令顺序/REST 的 XCTest（全部使用 fake） |

## 2. 采集管线

```text
AVAudioEngine.inputNode (硬件格式，通常 48kHz Float32)
  │  installTap(bufferSize: 2048, format: inputFormat)
  ▼
AVAudioConverter (inputFormat → 16kHz 单声道 Float32)
  ▼
PCMConversion.downsampleToInt16(samples, inputRate: 16000)
  │  clamp → 负值 × 0x8000 / 非负 × 0x7fff → Int16（向零截断）
  ▼
PCMConversion.pcm16Data(...)   // 小端连续字节
  ▼
AudioCaptureControlling.onPCM → SocketTransport.sendBinary(Data)  // 裸 PCM16，无头
```

与 `app/web/js/audio_capture.js` 的对应关系：

- 采集缓冲 2048 帧，单声道；`MicStreamer` 的 `ScriptProcessor(2048, 1, 1)` 对齐 `installTap(bufferSize: 2048)`。
- 电平节流约 90ms：`onLevel` 由采集线程按 `ProcessInfo.systemUptime` 间隔 `>= 0.09s` 触发；停止时固定输出一次 `0`。
- 下采样：`inputRate == targetRate` 时逐样本缩放；否则 `ratio = inputRate / 16000`，输出长度 `floor(count / ratio)`，每个输出样本为 `[offsetBuffer, round((i+1)*ratio))` 窗口内输入样本平均值（越界截断）。
- 缩放/截断：先 clamp 到 `[-1, 1]`，负值乘 `0x8000`、非负乘 `0x7fff`，再向零截断为 Int16（`-1.0 → -32768`，`1.0 → 32767`）。
- RMS 电平：`for (i = 0; i < len; i += 4)` 累加平方，`rms = sqrt(sumSq / (len / 4))`，`boosted = max(0, (rms - 0.0022) * 20.0)`，`min(1, pow(boosted, 0.60))`；静音返回 `0`。
- 权限拒绝、无输入设备、会话/引擎启动失败均抛出带中文 `LocalizedError` 的错误，由 `SessionStore` toast 显式提示，禁止静默失败。

### 权限 / 中断 / 路由 / 生命周期

- 启动前通过 `AVAudioApplication.shared.recordPermission` 检查并按需调用 `AVAudioApplication.requestRecordPermission`；拒绝抛“麦克风权限未授权，请到系统设置开启白猫的麦克风权限”。
- `AVAudioSession` 类别 `.playAndRecord`、`mode: .default`、选项 `[.defaultToSpeaker, .allowBluetoothA2DP]`，启动前 `setActive(true)`。
- `AVAudioSession.interruptionNotification`：
  - `.began`：停止采集并回调 `onInterruptionBegan`；`SessionStore` 停流（`audio.stop` → `stream_mode_stop`）并 `conversationActive = false`。
  - `.ended`：回调 `onInterruptionEnded`；`SessionStore` 在 `handsFreeWake && !后台` 时恢复 stream。
- `AVAudioSession.routeChangeNotification`：新设备/旧设备移除/配置变化/类别或覆盖变化时，若正在采集且未被新的 `start` 覆盖（按 `_sessionId` 校验）则停止后以原模式重启采集。
- 模拟器无输入设备（`isInputAvailable == false` 或输入格式 `sampleRate/channelCount == 0`）抛“当前设备无法使用麦克风”。
- 并发安全：`_sessionId` 会话号 + 锁；`start` 等待权限或配置期间调用 `stop` 会使旧启动自行中止并抛 `cancelled`；重复 `start` 先停旧会话；`stop` 幂等。

## 3. WebSocket 协议

地址由 `ServerConfig.webSocketURL(for: baseURL)` 推导（`http→ws`、`https→wss`，路径 `/ws/client`）。所有二进制帧均为**裸 16kHz 单声道 PCM16 小端**，无任何头部；客户端在 `wake_detected`、播报与回声过滤期间持续推帧，不因事件停流或清空采集。

### 3.1 上行命令（`SocketCommand`，对齐 `app/api/ws_audio.py`）

| 命令 JSON | 触发时机 |
| --- | --- |
| `{"type":"stream_mode_start"}` | 免提启动/自动恢复、连续对话续听、PTT 松手后回到免提、底座进入、重连时音频已在 stream |
| `{"type":"stream_mode_stop"}` | 停 stream（切后台、断线停续听、连续对话结束、进入 PTT 前停旧 stream、中断） |
| `{"type":"ptt_start"}` | `orbPressBegan` 停旧 stream 之后 |
| `{"type":"ptt_stop"}` | `orbPressEnded` 停采集之后 |
| `{"type":"text_command","text":"..."}` | 文本指令（本票只复用协议，由后续页面触发） |
| `{"type":"interrupt"}` | 语音/会话打断（顶部胶囊等使用 REST，`SessionAPI.interruptPlayback` 另行对齐） |
| `{"type":"ping"}` | 心跳 |

### 3.2 下行事件（`WSMessage`）与处理结果

| 事件 | 处理结果 |
| --- | --- |
| `init` | 解码 `InitPayload`：写入 `interactionState/playback/settings/animalGame/workingMemory/conversationActive`；若 `conversationActive && !handsFreeWake && !pttHolding` 触发 `ensureFollowupStream()` |
| `state_changed` | `data.state` → `interactionState`；未知值/畸形保留原值 |
| `playback_state` | 按字段局部合并到 `playback`；`current_track: null` 清空为 `nil`，缺失字段保留原值 |
| `working_memory` | 替换 `workingMemory`；畸形忽略 |
| `task_queued` | toast `听到了，前面说完再回答你（排队 N）`（`pending` 缺省 1，2.2s） |
| `media_suspended` | 写入 `workingMemory.suspended_media`；toast `《title》已暂停，可说“继续播放刚才的音乐”`（无标题用“音乐”，3.2s） |
| `task_notification` | toast `data.text`（缺省“后台任务完成”，4.2s） |
| `background_task` | 若 `data.id` 存在，更新 `workingMemory.background_tasks[id]` |
| `settings_updated` | 按字段合并 `data.settings` 到 `settings` 并合并 `raw` |
| `conversation_state` | 更新 `conversationActive`；`true` 时按 `ensureFollowupStream()`；`false` 时 `timeout` toast“对话已休眠，可再次唤醒”，`dismissed` 本地关闭连续对话 + toast“已关闭连续对话，等待唤醒“wakeWord”” + 异步 `fetchSettingsSnapshot()` 同步；若 `!handsFreeWake && audio.currentMode == .stream && !pttHolding` 停流 |
| `wake_detected` | toast `✨ 已唤醒「keyword」，请说话...`；`wakeAnimationToken += 1`；**不停流、不清空音频** |
| `asr_transcript` | `lastTranscript = text`（畸形忽略） |
| `baimao_reply` | `lastReply = text`，清空 `lastError` |
| `system_error` | `lastError = message`（缺省中文兜底），toast 6s |
| `moment_captured` | toast `已留存宝宝原声：track_title \|\| transcript \|\| 成长片段` |
| `listen_recorded` | toast `磨耳朵 +1：《title》` |
| `stream_mode` | 更新 `streamModeActive = data.active` |
| `animal_game_state` | 解码替换 `animalGame` |
| `media_ducked` | 更新 `playback.duck` |
| `command_result` / `pong` / `queue_cleared` / `echo_filtered` / `stream_stopped` / `reminders_delivered` | 安全接受；仍转发订阅者 |
| 未知事件 / 畸形载荷 | 不崩溃、不清空全局状态；原始消息继续转发订阅者 |

业务页通过 `addEventHandler(_:) -> UUID` / `removeEventHandler(_:)` 订阅原始 `(WSMessage, SessionState)`，回调发生在全局状态更新之后。

## 4. 状态模型

- `InteractionState`：`IDLE`（待唤醒）、`LISTENING`（聆听中）、`THINKING`（正在思考）、`SPEAKING`（播报中）、`PLAYING_MEDIA`（播放中）、`RECORDING_CLIP`（录制宝宝中）。
- `SessionState.effectiveState`（对齐 `app.js getEffectiveState`）：
  1. `playback.status == "playing"` 且 `interactionState ∉ {LISTENING, SPEAKING, RECORDING_CLIP}` → `PLAYING_MEDIA`；
  2. `pendingListening > 0 && interactionState == IDLE && playback.status != "playing"` → `THINKING`；
  3. 否则 `interactionState`。
- `isStoppable`：`effectiveState ∈ {SPEAKING, PLAYING_MEDIA, THINKING}`。
- 控制位：`handsFreeWake`（默认 `true`，打开即免提）、`pttHolding`、`conversationActive`（仅前台连续对话）、`streamStarting`、`streamModeActive`、`isDockActive`、`pendingListening`、`audioLevel`、`lastTranscript/lastReply/lastError`、`wakeAnimationToken`。

### 命令顺序

- 启动 stream：`stream_mode_start` → `audio.start(.stream)` → 开始推帧；命令仅在传输已连接时发送，若发送时未连接或启动期间发生重连，则在 `audio.start(.stream)` 成功后补发一次，避免命令丢失。
- 停止 stream：`audio.stop()`（先停推帧）→ `stream_mode_stop`。
- 启动 PTT：若旧 stream 活跃先按“停止 stream”；然后 `ptt_start` → `audio.start(.ptt)` → 推帧。
- 结束 PTT：`audio.stop()` → `ptt_stop` → `stream_mode_start` → `audio.start(.stream)`（松手自动回到免提）。
- `audio.start` 失败：回滚 `handsFreeWake / pttHolding / streamStarting`，toast 中文原因，不发送基于“启动成功”假设的后续 stop/start 命令。
- 按钮动作使用 `captureGeneration` 会话号守卫；异步 start 完成时若已被释放/新动作取代则不再激活状态，避免僵尸流。

## 5. 前后台 / 连接态

- `scenePhase == .background` → `appDidEnterBackground()`：停止 stream（`audio.stop` → `stream_mode_stop`）、`conversationActive = false`、`audioLevel = 0`；`handsFreeWake` 保持，供回前台恢复。若 stream 启动仍在途（`streamStarting`），递增采集代次、复位 `streamStarting` 并调用 `audio.stop()` 取消在途启动，启动完成后的回调不再激活状态。
- `scenePhase == .active` → `appDidBecomeActive()`：仅当由后台切回前台（`BaiMaoApp` 过滤冷启动 `inactive → active`）且 `wsOnline` 已连接、`handsFreeWake && !pttHolding` 且未在采集时恢复 stream；未连接时交由连接上线分支启动。
- 连接断开（`SocketTransport.onConnectionChange(false)`）：`wsOnline/connectionState` 更新；`conversationActive = false`；若 `!handsFreeWake && audio.currentMode == .stream && !pttHolding` 停流。
- 连接恢复（`onConnectionChange(true)`）：若因启动失败导致 `handsFreeWake == false` 且未处于 PTT/底座，则重新尝试默认免提（失败不会永久关闭本次进程的免提）；若 `handsFreeWake`，音频已在 stream 则补发 `stream_mode_start`（不受 `streamStarting` 阻断）；否则在 `!pttHolding && !isDockActive` 时调用 `startDefaultHandsFree()`（底座激活时由底座逻辑负责）。
- `connect()` 订阅事件流与连接回调后连接；`disconnect()` 先停采集并发送停止命令再断开传输（`disconnectTask` 可被后续 `connect/reconnect` 取消）；`reconnect()` 断开后用当前 `baseURLProvider()` 重连（服务器地址切换）。

## 6. 手动验证步骤

自动化测试只覆盖纯逻辑与模拟器编译；真实采集需真机或带麦克风的模拟器：

1. 在 Mac/Windows 启动后端服务（默认 `http://win-desk.local:8686`），确认 `/api/health` 正常。
2. 用 Xcode 自动签名构建安装真机（见 `ios/README.md`），在设置页或 `baimao.server_base_url` 配置服务器地址后启动 App。
3. 首次启动授权麦克风；若拒绝，确认弹出“麦克风权限未授权，请到系统设置开启白猫的麦克风权限”提示。
4. 默认免提：冷启动不抢跑采集，连接成功后自动发送 `stream_mode_start` 并开始推流；Web 端或日志可见 `stream_mode` 为 true；若首次启动失败，重连后应能再次尝试恢复默认免提。
5. 按住首页说话（T-014 提供入口；当前可观察会话层日志/状态）：先停 stream，再 `ptt_start`；松手后 `ptt_stop` 并自动回到 `stream_mode_start`。
6. 连续对话：唤醒后连续说话，确认 `conversation_state` 的 active/dismissed/timeout 分别触发续听、关闭设置同步与休眠提示。
7. 同句唤醒：播放/回声期间唤醒，`wake_detected` 只弹 toast 并自增 `wakeAnimationToken`，不应停流或丢帧。
8. 切后台：推流停止、连续对话关闭、电平归零；回前台自动恢复 stream（`handsFreeWake` 为 true 时）。
9. 系统电话/其他音频中断：中断开始停流并退出连续对话；中断结束且未在后台时自动恢复 stream。
10. 断网/改地址：断线时 `wsOnline=false` 且续听流停止；修改服务器地址后 `reconnect()` 用新地址重连；重连成功后按 `handsFreeWake` 恢复。
11. 异常提示：停掉 TTS 或制造 `system_error`，确认 toast 展示中文原因且 6s 后消失，不出现静默失败。
