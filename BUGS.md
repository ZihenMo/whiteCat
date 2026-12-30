# 白猫（BaiMao）Bug 修复记录单

> 每次修复 Bug 均在此登记**日期、现象、简要原由、修复方案与提交**，便于追踪与防止回归。

| 日期 | 现象 | 简要原由 | 修复方案 | 提交 |
| --- | --- | --- | --- | --- |
| 2026-12-30 | 说“播放五月天的温柔”仍直接放成本地误存的《五月天》，且要求重搜/换版本时重复播同一首 Live 版 | `match_track_by_query` 子串匹配被仅含歌手名的本地曲目截胡；`search_and_cache` 永远取 `candidates[0]` 且无已否决 URL 排除与纠错工具 | 修复 `<歌手>的<歌名>` 匹配防歌手名截胡；搜歌默认对 Live/翻唱降权并支持 `exclude_urls` 跳过旧链接；新增 `manage_track`（`switch_version`/`rename`/`delete`）与当前曲目上下文，支持语音换版本与自我修正（`pinyin_utils.py`、`fetcher.py`、`llm.py`、`state_machine.py`） | 见本次提交 |
| 2026-12-30 | 跨平台迁移后全部曲库出现带 8 位哈希后缀的同名重复歌曲（如 `小燕子_062f4bf1`） | `scan_local_assets()` 用 Mac 绝对路径去查库里从 Windows 迁来的 `C:\...` 路径未命中，把同一缓存文件按文件名 stem 重复入库 | `scan_local_assets()` 改为按规范解析路径与文件名 basename 双重去重，命中跨平台旧路径时就地更新路径且剥离 `_xxxxxxxx` 哈希后缀，并清理现有重复条目（`app/media/library.py`） | 见本次提交 |
| 2026-12-30 | 方案 B 下首次点播未缓存古诗时无声音，点第二次才正常 | `play_single()` 先触发 `interrupt()` 调用 `Qwen3APITTSEngine.cancel_pending()`，原实现用后台线程异步发 `/v1/tts/cancel`，与紧接着发出的 `/v1/tts/synthesize` 同毫秒到达 `winpc` 产生竞态，把新合成请求误杀返回空 WAV | `Qwen3APITTSEngine` 追踪 `_in_flight` 计数：无在途请求时不发 `/v1/tts/cancel`，有在途请求时同步短超时完成取消后再发新请求，彻底消除竞态（`app/ai/tts/qwen3_api.py`） | 见本次提交 |
| 2026-12-30 | TTS 服务离线或音频设备开流异常时前端无任何提示，只看到“有输出却没声音” | `speak()`、`recite_track_via_tts()` 与 `AudioPlayer._run_queue_loop()` 未捕获并向前端上报运行时异常，后台协程静默抛错 | 统一捕获 TTS/音频输出异常并推送 `system_error`（Toast + 顶部浮窗显示中文原因并复位 `IDLE`）；远程 TTS 离线时额外尝试本机系统语音播报提示（`state_machine.py`、`player.py`、`app.js`） | 见本次提交 |
| 2026-12-30 | Mac 长时间待机或蓝牙音箱重连后“有输出没声音”，报 `PortAudioError -9986` (`!obj`) | `sounddevice`/PortAudio 启动时缓存了 Core Audio 设备句柄，蓝牙音箱休眠重连后底层 AudioObjectID 变化导致开流失败 | 打开 `OutputStream` 遇 `PortAudioError` 时自动 `sd._terminate() + sd._initialize()` 刷新音频后端并回退到当前默认输出重试一次（`app/audio/player.py`） | 见本次提交 |
| 2026-12-30 | 不同古诗语速差异大（《春晓》平缓约 1.86 字/秒，《咏鹅》偏快约 2.43 字/秒） | Qwen3-TTS-0.6B 采样语速受文本节奏影响，旧逻辑对所有古诗固定乘 `0.92`，快的诗依然偏快 | 新增仅限 `poetic=True` 古诗的自适应语速对齐 `compute_poetic_atempo_ratio`（目标 1.90 字/秒，`atempo` 安全限幅 `0.76~1.0`），自然对话完全不启用（`app/ai/tts/qwen3_tts.py`） | 见下一次提交 |
| 2026-12-30 | 古诗朗诵前两句慢、后两句突然变快 | `_split_poem_couplets` 将四句古诗拆成两次独立 Qwen3-TTS 请求，自回归模型缺少上下文衔接导致后半段重新采样语速 | 80 字以内古诗改为单次连续合成，保持整首统一慢读节奏，缓存版本升至 `v5_qwen3`（`app/audio/state_machine.py`） | `6e5b096` |
| 2026-12-30 | 《咏鹅》的“鹅，鹅，鹅”被念成“呃，呃，呃”且出现串音 | 单字被逗号隔开时 Qwen3-TTS 容易丢掉二声声调上下文，且坏音频被缓存到 `tts_poems/` 反复复用 | `sanitize_tts_text` 自动将三连单字逗号叠词合并为连续叠词（如 `鹅，鹅，鹅` → `鹅鹅鹅`），界面仍保留原文，并清理旧缓存（`app/ai/tts/qwen3_tts.py`） | `bc4c565` |
| 2026-12-29 | 搜背景音乐（如“温馨钢琴曲”）报 B 站 `412 Precondition Failed` 失败 | 无访客指纹 Cookie 与浏览器 `Origin/Referer` 触发 B 站搜索反爬，且旧兜底仍走 B 站 | 搜索前请求 `api.bilibili.com/x/frontend/finger/spi` 获取免登录 `buvid3/buvid4` 并补齐浏览器头；B 站失败后自动切 `yt-dlp ytsearch`（YouTube）兜底（`app/media/fetcher.py`） | `989a70b` |
| 2026-12-29 | 播放工具失败后界面卡在「正在思考」，下一轮还不记得该任务 | `play_background_music` 失败且模型无回复文本时，未命中状态机恢复分支，既无播报也未重置为 `IDLE`，且空回复被历史记录跳过 | 工具返回 `ok=False` 时随机播报预置短句并写入对话历史，无播报路径强制将 `THINKING` 复位为 `IDLE`（`app/audio/state_machine.py`） | `cf4fcf2` |
| 2026-12-29 | 手机端免提唤醒时圆形按钮声波动画明显卡顿 | 音频采集每 45ms 同步修改 `--mic-level` CSS 变量导致手机 Safari 主线程高频重排 | 电平回调降频至 90ms，使用 `requestAnimationFrame` 合并重绘、忽略 `< 0.018` 微小抖动并缓存 DOM 节点（`app/web/js/audio_capture.js`、`home.js`） | `cf4fcf2` |
| 2026-12-29 | Windows 设置页音频输出下拉框列出 20+ 混乱选项 | PortAudio 同时枚举 MME（31 字截断）、DirectSound、WASAPI 与 WDM-KS（含已断开蓝牙设备）4 层驱动 | Windows 下存在 WASAPI 设备时仅展示非 HFP 的 WASAPI 端点并过滤虚拟映射器，与系统声音面板保持一致（`app/web/js/views/settings.js`） | `0d68ae6` |
| 2026-12-29 | 开启深度思考时偶尔念出思考过程，或长时间思考耗尽长度不回答 | `reasoning_content` / 未闭合 `<think>` 泄露至正文，或思考耗尽 `max_tokens` 导致 `content` 为空 | 严格隔离并剥离推理通道与 `<think>` 标签；向 Strata 传 `thinking_budget` 并为 `max_tokens` 预留思考预算，耗尽或泄露时自动关闭思考直出重试；前端统一显示「正在思考」（`app/ai/llm.py`、`state_machine.py`、`app.js`、`home.js`、`settings.js`） | `4054748` |
