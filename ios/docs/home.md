# 遥控台（T-014）

本页是 iOS 原生版的首页遥控台，逐项对齐 PWA 的 `app/web/js/views/home.js` + `app/web/js/app.js` 顶部区域 + `app/web/js/markdown.js` + `styles/main.css`，并复用 T-013 的 `SessionStore` 完成语音采集、连接与全局状态。

## 1. 文件与职责

| 路径 | 职责 |
| --- | --- |
| `BaiMaoCore/Sources/BaiMaoCore/Home/LyricsParser.swift` | LRC 解析（多时间标签/排序/去空行）、`+0.25s` 偏移高亮、当前句+下一句、纯文本 72 字回退 |
| `BaiMaoCore/Sources/BaiMaoCore/Home/MarkdownLite.swift` | 离线安全 Markdown 块/行内解析、scheme 白名单、原文 HTML 当文本、纯文本与渐进截断 |
| `BaiMaoCore/Sources/BaiMaoCore/Home/HomePresentation.swift` | `orbContent`、`listeningFlag`、`isThinkingForLayout`、`memoryStripText`、`statePill`、`statusText`、`volumePercent`/`clampVolumePercent`/`volumeRatio`、`outputSubtitle`、`roleTitle`、底座文案、`SpeechReveal` |
| `BaiMaoCore/Sources/BaiMaoCore/Home/VolumeGestureModel.swift` | 纵向滑动调音量公式与 clamp、`VolumeCommitThrottle`（≥80ms 节流） |
| `BaiMaoCore/Sources/BaiMaoCore/Home/HomeAPI.swift` | `APIClient.setPlaybackVolume`：`POST /api/playback/control {action:"volume", value}` |
| `BaiMaoCore/Tests/BaiMaoCoreTests/Home/*` | 上述纯逻辑与音量接口的 XCTest |
| `BaiMaoApp/Sources/Features/Home/HomeView.swift` | 遥控台布局、事件订阅生命周期、背景音量手势、`fullScreenCover` 底座 |
| `BaiMaoApp/Sources/Features/Home/HomeTopBar.swift` | 品牌标题/输出设备/连接点/状态胶囊/刷新按钮 |
| `BaiMaoApp/Sources/Features/Home/SpeechDockController.swift` | 播报条状态机、计时器、渐进显示任务、初始同步 |
| `BaiMaoApp/Sources/Features/Home/SpeechDockView.swift` | 播报条 UI（标签、音柱、状态、关闭、听到行、Markdown 正文） |
| `BaiMaoApp/Sources/Features/Home/MarkdownBlocksView.swift` | `MarkdownBlock` → SwiftUI `Text(AttributedString)`；仅 http/https/mailto 链接可点 |
| `BaiMaoApp/Sources/Features/Home/VoiceOrb.swift` | 贴底主按钮、三层声波环、按住/松手手势、`wakeAnimationToken` 唤醒扩散动画 |
| `BaiMaoApp/Sources/Features/Home/HomeVolumeController.swift` | 音量手势判定/节流/串行提交泵/失败回滚/HUD 显隐 |
| `BaiMaoApp/Sources/Features/Home/VolumeHUDView.swift` | 浮动音量条（图标、进度条、当前百分比、护耳上限提示） |
| `BaiMaoApp/Sources/Features/Home/LyricsStrip.swift` / `MemoryStrip.swift` | 歌词条与短期记忆条 |
| `BaiMaoApp/Sources/Features/Home/DockOverlay.swift` | 纯黑底座模式：脉冲、标题、提示、最近一句、双击退出、屏幕常亮 |

## 2. 组件级对齐表（iOS ↔ PWA）

| 组件 | PWA 参考 | iOS 实现 | 对齐要点 |
| --- | --- | --- | --- |
| TopBar | `index.html` `#top-bar`、`app.js` `updateHeader` | `HomeTopBar` + `HomePresentation.roleTitle/outputSubtitle/statePill` | 标题 `${role}语音助手`（空回退白猫）；副标题 `输出：${output_device \|\| 默认音箱}`；连接点 green/灰红；状态胶囊中文 label 与样式类 `listening/processing/speaking/playing/recording`；仅 `SPEAKING/PLAYING_MEDIA/THINKING` 可点击，点击 `session.toggleInterrupt()`（成功 toast `已停止`、失败 toast 错误由 SessionStore 统一弹出）；刷新按钮 toast `正在重新连接并刷新配置...` 并调用 `session.reconnect()` |
| SpeechDock | `app.js` `setSpeechDock/showHeardDock/showThinkingDock/showReplyDock`、`markdown.js` | `SpeechDockController` + `SpeechDockView` + `MarkdownBlocksView` | 见 §3 事件表；标签 heard 模式（听到/已唤醒/异常提示）绿系，thinking/reply 橙系；回复正文 Markdown 渲染 + 渐进显示；关闭 × 立即隐藏并取消计时 |
| VoiceOrb | `home.js` `updateHomeViewInPlace`、`flashWakeAnimation`、`setOrbAudioLevel`、`_handleGlobalPointerRelease` | `VoiceOrb` + `HomePresentation.orbContent/listeningFlag/isThinkingForLayout/shallAnimateOrb` | 文案/图标优先级 pttHolding → listening → thinking（播放媒体时不算）→ speaking → handsFree → idle；三层声波环只响应 `pttHolding \|\| LISTENING \|\| conversationActive` 的 `audioLevel`；空闲环境音不缩放；按住/松手调用 `session.orbPressBegan/orbPressEnded`；`wakeAnimationToken` 变化播放一次 1.4s 扩散/弹跳 |
| VolumeHUD | `home.js` `mountHomeView` 音量手势、`_paintVolumeHud`、`pumpVolumeCommits` | `HomeVolumeController` + `VolumeHUDView` + `VolumeGestureModel` + `APIClient.setPlaybackVolume` | 纵向滑动：`span = max(180, height*0.32)`，`value = startVolume + (-dy/span)*(cap-5)`，clamp 到 `5...cap`；阈值 `|dy|≥12` 且 `|dy|>|dx|*1.15`；≥80ms 节流；松手提交最终值；失败回滚上次成功值并 toast；松手后 1.2s 自动隐藏；`playback_state` 同步不打断拖动 |
| LyricsStrip | `home.js` `parseLrcLines` / `getSyncedLyricView` / `#lyrics-strip` | `LyricsStrip` + `LyricsParser` | 仅 `playing/paused` 且解析非空且当前句非空显示；`position+0.25s` 高亮；当前句 + 下一句；无歌词/纯音乐隐藏 |
| MemoryStrip | `home.js` `#memory-strip` 拼接逻辑 | `MemoryStrip` + `HomePresentation.memoryStripText` | 顺序：已暂停《标题》· 说“继续播放刚才的音乐” → 找到《标题》· 说“放吧”播放 → 排队 N 句 → 后台找歌中 N（`status=="running"`）→ 最后一条通知 `text`；` · ` 连接；空隐藏 |
| DockOverlay | `index.html` `#dock-overlay`、`app.js` `enterDockMode/exitDockMode`、双击退出、`isIdleTimerDisabled` | `DockOverlay` + `HomeView.fullScreenCover(isPresented:)` | 见 §6 |

### 状态胶囊样式映射

| effectiveState | label | styleClass | 可点击停止 | 颜色（iOS） |
| --- | --- | --- | --- | --- |
| `IDLE` | 待唤醒 | `""` | 否 | 浅底灰字 |
| `LISTENING` | 聆听中 | `listening` | 否 | 红系 |
| `THINKING`（含 pendingListening 生效） | 正在思考 | `processing` | 是 | 橙系 |
| `SPEAKING` | 播报中 | `speaking` | 是 | 橙系 |
| `PLAYING_MEDIA` | 播放中 | `playing` | 是 | 绿系 |
| `RECORDING_CLIP` | 录制宝宝中 | `recording` | 否 | 红系 |

## 3. 事件 → 界面状态转换表

`HomeView` 在 `onAppear` 通过 `session.addEventHandler` 订阅（已注册时不重复注册），`onDisappear` 调用 `removeEventHandler` 并取消播报条/音量计时器。回调发生时 `SessionStore` 已更新全局状态。

| 事件 | 播报条（SpeechDock） | 其他组件 |
| --- | --- | --- |
| `wake_detected` | 显示已唤醒模式：tag `已唤醒`，正文 `请说“${keyword或wakeWord}”，我在听...`，6s 自动隐藏 | `wakeAnimationToken += 1` 驱动 VoiceOrb 播放一次唤醒扩散动画（不依赖事件订阅时机） |
| `asr_transcript` | 文本 trim 非空才显示：tag `听到`，正文 `“<text>”`；`effectiveState == THINKING` 时状态 `正在思考...` 且不自动隐藏，否则 9s 隐藏 | VoiceOrb `lastTranscript` 同步；底座最近一句更新 |
| `state_changed: THINKING` | 已处于 heard 模式（听到/已唤醒/异常）→ 仅把状态改为 `正在思考...` 并取消隐藏计时；否则切换为思考模式：tag `${role}`，正文 `正在思考...`，不自动隐藏，显示最近 `lastTranscript` | 状态胶囊/主按钮按 effectiveState 刷新 |
| `state_changed: SPEAKING` | 回复模式 → 状态 `正在说...`，音柱动画开启 | 主按钮 🔊 |
| `state_changed: IDLE` | 回复模式 → 状态 `已说完` 并 9s 隐藏；思考模式 → 立即隐藏；听到模式 → 清空状态文字并 4s 隐藏 | 主按钮回免提/待唤醒 |
| 其他 `state_changed` | 停止“正在说”样式（回复模式状态同步为 `已说完`） | — |
| `baimao_reply` | 非空才显示：tag `${role}`，Markdown 正文渐进显示（`duration = min(2400, max(520, 字数*28))ms`，easeOutQuad）；状态 `正在说...`（`interactionState == SPEAKING`）或 `已说完`；说话中不自动隐藏，否则 9s | 底座最近一句显示 `lastReply` |
| `system_error` | 显示异常提示模式：tag `异常提示`，正文 `message`（缺省 `系统处理遇到异常，请检查服务状态`），9s 隐藏；不重复 toast（会话层已 toast 6s） | 状态恢复由 SessionStore 事件决定 |
| `working_memory` | — | MemoryStrip 立即按 `memoryStripText` 刷新 |
| `playback_state` | — | LyricsStrip 按新 `current_track/position_sec` 同步；VolumeHUD 在非拖动/非提交中同步 `volume/max_volume_cap`；TopBar 副标题与状态胶囊刷新 |
| 关闭按钮 × | 立即隐藏、取消隐藏计时与渐进任务 | — |

## 4. 播报条计时与渐进显示

- 计时器：`wake` 6s、`heard` 9s（思考中 0 = 不隐藏）、`reply` 说话中 0 / 已说完 9s、`error` 9s、`IDLE` 后 `heard` 4s。每次 `show`/`hide` 都会先取消上一计时任务。
- 渐进显示：`SpeechDockController.startReveal` 以 16ms 步进更新 `revealLimit`（`SpeechReveal.visibleCharacterCount`），`MarkdownBlocksView` 通过 `MarkdownLite.truncate` 只渲染前 N 个可见字符，保留已显示部分的粗体/斜体/链接格式；新回复或隐藏时立即取消旧任务，旧任务不会覆盖新文本。
- 页面消失时取消计时与渐进任务，内容保留；再次出现时若播报条为空则按 `session.state`（speaking+reply / thinking / lastReply / lastTranscript）做初始同步。

## 5. 手势与音量提交

- **主按钮按住**：`VoiceOrb` 使用 `DragGesture(minimumDistance: 0)`，`onChanged` 触发一次 `session.orbPressBegan()`，`onEnded` 触发 `session.orbPressEnded()`；同时用 `@GestureState` 监听手势结束/取消，在 `onEnded` 未到达（系统取消）时补发 `orbPressEnded()`，视图消失时若仍按住也会释放。不使用 `Button` 点击，不注册 `contextMenu`。
- **空白区音量滑动**：`HomeView` 最底层 `Color.clear` 绑定纵向 `DragGesture(minimumDistance: 6, coordinateSpace: .global)`；装饰性文字/卡片背景均 `allowsHitTesting(false)`，主按钮使用自身手势且面积优先，按钮控件（状态胶囊、刷新、关闭）保留交互，因此不与主按钮冲突。
- **公式**：`span = max(180, screenHeight * 0.32)`；`raw = startVolumePercent + (-dy / span) * (capPercent - 5)`；`clamp` 到 `5 ... capPercent` 的整数百分比。
- **提交泵**（`HomeVolumeController.pump`）：节流 `>= 80ms`；`pendingPercent` 只保留最新值，请求串行发送并合并拖动期间的最新值；成功记录 `lastCommittedPercent` 并按响应 `playback` 回填（拖动中只回填 `capPercent`，不覆盖乐观显示）；失败清空待发值、把显示回滚到 `lastCommittedPercent` 并 toast 错误（中文 `errorDescription`，缺省 `音量调节失败`）；松手再提交一次最终值并 1.2s 后隐藏 HUD（拖动中不隐藏）。
- **乐观更新**：`SessionState.playback` 为只读，本页不修改 `Session/**`；拖动期间由 `HomeVolumeController.percent` 作为乐观显示值，`playback_state`/提交响应到达后同步真实 `volume`（拖动或提交中不打断）。

## 6. 纯黑底座模式

- 进入：由设置页（T-019 调用 `session.enterDockMode()`）或首页入口设置 `state.isDockActive = true`；`enterDockMode` 已确保常驻免提流启动。
- 覆盖方式：`HomeView` 使用 `.fullScreenCover(isPresented: Binding(get: { session.state.isDockActive }, set: ...))` 弹出 `DockOverlay`。`fullScreenCover` 覆盖整个窗口（含 Tab 栏），因此即使触发入口来自其他 Tab，只要 Home Tab 视图仍在 RootView 的 `TabView` 层级中即可全屏显示；`RootView` 无需改动。系统尝试把绑定置为 `false` 时调用 `session.exitDockMode()`，保证状态复位。
- 内容：纯黑背景（`.ignoresSafeArea()`）、24pt `#2F5B46` 脉冲圆（`pttHolding || LISTENING || conversationActive` 时随 `audioLevel` 缩放 `0.95+0.9*level`、透明度 `min(1,0.3+0.7*level)`，否则 3s 呼吸动画）、标题 `${role} · ${effectiveState label}`、提示 `喊“${wakeWord}”唤醒 · 双击屏幕退出纯黑底座模式`、最近一句 `lastReply || lastTranscript`。
- 双击退出：任意位置两个 tap 间隔 `< 400ms` 调用 `session.exitDockMode()`（退出 toast 由 SessionStore 弹出，不重复）。
- 常亮：`DockOverlay` 出现设 `UIApplication.shared.isIdleTimerDisabled = true`，消失恢复 `false`；`HomeView` 在 `onChange(of: isDockActive)` 与 `onAppear` 同步该标志，`onDisappear` 复位，避免耗电与状态残留。

## 7. 手动验证步骤

自动化测试只覆盖纯逻辑与模拟器编译；以下需真机/带麦克风模拟器配合后端：

1. **启动与连接**：启动后端，打开 App 设置服务器地址后回到遥控台；确认标题 `${role}语音助手`、副标题 `输出：...`、连接点绿色、状态胶囊显示 `待唤醒`。
2. **连续对话**：说唤醒词或按住主按钮松手进入免提；确认主按钮红色声波随音量缩放，播报条出现 `听到：“...”` → `正在思考...` → 回复 Markdown 逐字渐进显示/`正在说...`；对话续听时主按钮文案 `可直接接着说 · 说“退下吧”结束`。
3. **按住说话松手回免提**：按住主按钮（文案 `正在听你说...` / `松开手指立即执行`），在按钮内外滑动再松手；确认只触发一次 `ptt_start`→`ptt_stop` 并自动回到免提流（日志/后端可见），抬起事件不丢失；快速点击也应触发一次完整按下/松开。
4. **状态胶囊停止**：让白猫播报或播放音乐（胶囊显示 `播报中` / `播放中` / `正在思考` 且带 ■），点击胶囊 → 服务端打断、toast `已停止`，状态回 `待唤醒`/`播放中`；`待唤醒`/`聆听中`/`录制宝宝中` 时胶囊不可点击。
5. **刷新按钮**：点击 ↻ → toast `正在重新连接并刷新配置...`，WebSocket 重连并在 `init` 后刷新设置/播放状态。
6. **音量手势**：在空白区纵向滑动，屏幕中间偏上出现 HUD；向上增大、向下减小，最小值 5%，最大值不超过 `护耳上限 cap%`；松手后约 1.2s 隐藏；后端音量同步，断开网络制造失败时 HUD 回滚上一次成功值并 toast 报错；在主按钮上按住/拖动不触发音量手势。
7. **歌词同步**：播放带 LRC 的歌曲，确认暂停/播放时显示 `🎵 歌名 · 歌手`、当前句高亮、下一句弱化，并随 `position_sec` 推进；纯音乐/无歌词时隐藏。
8. **短期记忆条**：触发暂停音乐、找到待播放曲目、排队、后台找歌、后台任务通知，确认记忆条按固定顺序以 ` · ` 拼接，全部清空后隐藏。
9. **异常提示**：停掉 TTS 或制造 `system_error`，确认播报条显示 `异常提示` 与中文原因、约 9s 隐藏，且只出现一次 toast。
10. **底座模式**：从设置页进入底座，确认无论当前在哪个 Tab 都全屏纯黑、脉冲随聆听电平变化、标题/提示/最近一句正确；连续点两次屏幕（间隔 < 400ms）退出；退出后屏幕恢复正常自动锁定（`isIdleTimerDisabled == false`），状态胶囊与主按钮复位。
11. **切后台停止推流**：聆听/免提时切到后台，确认推流停止、连续对话关闭、电平归零；回到前台自动恢复免提流（`handsFreeWake` 为 true 时）。

## 8. 测试命令

```bash
xcrun swift test --package-path ios/BaiMaoCore   # 纯逻辑 XCTest（含 Home/）
bash ios/scripts/test.sh                         # 上述 + 模拟器构建 + Info.plist 断言
.venv/bin/pytest -q                              # Python 后端回归
```

## 9. 备注

- 未修改 `Session/**`、`Core/**`、`App/**`、`UI/**`、`project.yml`、`scripts/**`、`app/**`、`tests/**`；`APIClient.setPlaybackVolume` 以扩展形式放在 `Home/HomeAPI.swift`。
- 状态胶囊停止（`toggleInterrupt`）、底座退出（`exitDockMode`）、唤醒/异常 toast 均由 `SessionStore` 负责，本页不重复 toast。
- `WorkingMemoryDTO` 与 `PlaybackSnapshot` 复用 T-013 现有 DTO；`state.playback` 只读时用本地 HUD 显示值做乐观更新。
