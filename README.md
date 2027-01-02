# 白猫（BaiMao）· 无屏纯本地家庭 AI 语音伴侣

为 2 岁左右宝宝与家庭日常打造的**无屏幕护眼、纯内网闭环、低延迟**家庭 AI 语音系统（Windows PC Python 一体化后端 + 移动端优先 PWA）。

> **设计理念**：“白猫”只是默认唤醒词和助手名称（不做幼稚角色扮演）。家里大人可以直接正常提问育儿/常识/百科问题，宝宝则享有温和的磨耳朵固定歌单、慢速古诗朗诵、B站儿童音频缓存与奶声奶气成长留声机。

---

## 核心特性（v1.0）

- **音频物理隔离（防蓝牙 HFP 降级）**：
  - 输出锁死 `JBL Pulse 3` 立体声（Windows WASAPI 44.1kHz A2DP），绝不调用蓝牙内置麦克风；
  - 全局单声道硬件互斥锁：任何新交互或打断都会**彻底停止**上一段播放，杜绝多声音叠加；
  - 默认**不循环、不列表循环**，除非明确语音指令（“单曲循环 / 列表循环”）或手动切换；
  - **输出可达性看门狗**：启动/切换输出设备后对目标端点做一次真实短帧探测（打开流并写入静音帧，校验流活跃且帧被消费）；配置设备未列出、仅有 HFP/虚拟驱动端点、打开/写入失败或零帧输出时标记 `output_status=unavailable` 并推送明确中文 `system_error`，不会静默回退到系统默认假装播放；播放/播报期间持续监控连续写入失败与无输出停滞，超过阈值立即中断播放、复位状态并显式上报一次故障，恢复设备/重新选择后自动重新探测可恢复播放。
- **全本地离线语音栈 + 复用已部署大模型（零云端超时）**：
  - **本地语音流水线**：`sherpa-onnx`（自定义中文唤醒词“白猫白猫”+ Silero VAD + `SenseVoice-Small` ASR，纯 CPU）+ **`Qwen3-TTS-12Hz-0.6B-CustomVoice`** 本地语音大模型（默认 `Serena` 温柔舒缓女声，原生契合古诗韵律，0ms 切换多款男女音色，彻底移除在线 Edge-TTS 与旧版 Kokoro）；对话回答采用**单次整段流式生成**（首块即播，不再逐句独立合成），保证同一回答的语调与音量一致。
  - **无语音幻觉门禁**：PTT 录音与连续对话片段在进入 ASR 前先通过 Silero VAD/能量门禁过滤静音与过短片段；对静音噪声误识别出的无浊音单字（如“我。”）直接丢弃，保持待唤醒/续听状态，不调用 ASR/LLM，也不会凭空回答。
  - **单层端点判定（说完尽快进 ASR）**：Silero VAD 静音确认默认 `350ms`（`companion.utterance_min_silence_ms`，运行时传入 `VadEngine`）；Smart Turn 语义端点就绪且判定“已说完”时 VAD 吐段后立即提交，不再叠加任何等待；判定“未完成”时只等一次续接窗口（默认 `600ms`，`utterance_semantic_incomplete_wait_ms`），窗口内续接语音合并为同一句；语义模型不可用时只等一次短间隙（默认 `400ms`，`utterance_merge_gap_ms`）合并相邻段，不再出现 VAD + 合并双层叠加。
  - **本地硬指令白名单护缓存**：仅严格整句的播放控制（暂停/停止/继续/上一首/下一首/明确重播/音量/循环模式）、待确认/取消/恢复暂停媒体与宝宝背诗识别留在零 LLM 快车道；点播、朗诵、磨耳朵、日期时间、动物音效/游戏、录音、陪聊进入/退出/退下等语义输入统一交给 LLM + 工具完成，**不冲掉 OpenCode 的 KV Cache**；
  - **大人 & 宝宝双模式问答**：直接复用 Windows PC 上通过 **Strata**（或 LM Studio）部署的 `Qwen4-35B-A3b`（关闭 `<think>` 思考链，热态 Tool Calling 约 470ms），大人正常提问给出自然清晰的口语回答，宝宝互动则温和简短。
  - **Agent 大脑与实时信息工具**：系统消息每轮注入当前本地日期/星期/时间（“今天星期几 / 现在几点”由 LLM 按注入的日期语境直接作答）；按声学说话人隔离的多轮记忆力（近 24 小时最近 3 轮，大人与宝宝互不串台）；只读信息工具 `get_weather`（Open-Meteo 免 Key）、`web_search`（DuckDuckGo → Bing 自动回退，可配 Tavily Key）、`get_local_status`（当前播放/本周歌单/今日统计），工具结果回灌模型后直接口播，失败不编造；动作类工具仍走即时执行短路以保持低延迟。
  - **可复盘问答日志**：`dialogue_logs` 记录说话人、路由、模型、是否兜底、异常、每轮工具结果与耗时、历史轮数/工具轮数，并同步写入轮转文件 `data/logs/baimao.log`，方便每次改进后核对问答质量。
  - **自适应中间态语音反馈与即时淡出**：快车道与短句闲聊零废话；对搜歌/查天气/长思考等高延迟任务，在短暂宽限期（搜歌约 `0.45s`、长问答约 `0.90s`）后异步播报自然短语（如“我马上找，等等哦”“嗯，我想想哦”），一旦正文回答或歌曲就绪立即执行约 `110ms` 平滑淡出切入，不等中间态说完（`AudioPlayer.play_filler_stream` / `InteractionStateMachine._start_thinking_filler`）。
  - **智能切歌、歌词同步与曲库自我修正**：单曲队列下说“下一首”优先切换同歌手/同分类未播本地曲目并自动扩展队列，本地无同歌手其他歌曲时自动交由大模型按当前歌手续播，避免单曲死循环；支持网易云/LRCLIB 按歌名+歌手+时长精准匹配 LRC 同步歌词并在首页两行滚动展示；支持语音自我修正（`manage_track` 换版本/改名/删误存，自动跳过已否决的 Live/错版链接）。
- **2 岁磨耳朵固定歌单与成长留声机**：
  - 预置 20 首 2 岁启蒙古诗与默认 6 首“本周主听清单”；
  - 古诗支持**真人音频优先 + 慢速语音朗读兜底**（朗诵比正常语速慢 20%，含自然句间停顿、余弦淡入淡出与轻柔起止提示音）；每次朗诵结束动态生成一句适龄收尾提示语（LLM 优先、随机短语池兜底），古诗缓存只保存静态正文；
  - 自动统计有效听学次数；宝宝主动开口念出诗句（如“鹅鹅鹅”）时自动匹配曲目、记录里程碑并顺手保存这段 WAV 原声；支持语音或按钮手录宝宝语音。
- **本地 + B站儿童向安全检索与响度标准化缓存**：
  - 点播优先本地拼音模糊匹配（容错平翘舌/鼻边音及儿童口齿）；
  - 未命中自动调用 B站检索并过滤鬼畜/电音/串烧/超长合集，按曲目相关性强加权，经 `yt-dlp` 下载与 `ffmpeg loudnorm (-16 LUFS)` 统一响度后永久落盘，二次点播纯离线秒播；
  - 播放器内置**护耳硬音量上限**（默认 70%）。
- **本地真实动物原声与“猜猜我是谁”游戏**：
  - 内置 12 种 3～5 秒真实开源动物原声（小狗、小猫、奶牛、小羊、小鸭子、大公鸡、大象、大狮子、小青蛙、小马、小猪、小鸟），经 `ffmpeg loudnorm (-16 LUFS)` 标准化保存在 `data/assets/sfx/animals/`；
  - 语音说“学大象叫 / 小狗怎么叫”或在「🐾 动物园」页点卡片零延迟直出真实原声；
  - 语音说“玩猜动物游戏 / 猜猜我是谁”或点击「开始猜动物声音」进入互动问答（支持宝宝说动物名或拟声词如“汪汪 / 喵喵 / 嘎嘎”，答错给童趣提示，答对播放欢呼提示音并计分）。
- **全双工「边说边听」（v1.1）**：
  - 白猫回答期间不把自身播报/环境杂音当作指令：播报与提示音期间 VAD/ASR 暂停收音，只有明确说出唤醒词“白猫”才**打断并重新聆听**；回答结束并重新进入聆听时先播报一声清晰的**聆听提示音**（G5→E5 轻柔双音，与唤醒提示音区分），方便纯语音交互确认“现在轮到我说了”；
  - **优先级队列**：控制类指令（停 / 退下 / 暂停 / 下一首 / 音量 / 确认或取消待执行动作 / 恢复暂停的音乐）为 P0，**立即抢断**并中断当前播报；快速动作（点播、背诗匹配、录音开关等）为 P1，排在普通对话 P2 之前，P2 内部按先来先服务；唤醒打断或点击停止会清空尚未执行的旧排队任务，避免过期语音事后回放；
  - **播放音乐时的延迟暂停**：聆听、识别、思考阶段都不打断音乐（最多 duck 到约 30%），直到**开始播报回答**才淡出暂停并记下断点；答完不自动恢复，说“继续播放刚才的音乐 / 儿歌”从断点续播而不是从头重放，显式点播新内容会覆盖旧断点；
  - **短暂记忆（默认 15 分钟，服务端保存）**：最近对话、待执行队列、后台任务、暂停媒体快照在刷新页面或 WebSocket 重连后依然可见，首页会显示“已暂停《…》/ 找到《…》说放吧 / 排队 N 句”；
  - **后台任务解耦**：在线找歌等长耗时任务与连接生命周期分离，完成后只**通知**并把结果放进待执行动作，等用户说“放吧 / 播放”才真正播放（离线期间的通知也会保留，下次可见/播报）；
  - **软件 AEC 自回声保护**：`app/audio/echo_gate.py` 新增流式软件回声消除 `AdaptiveEchoCanceller`（FFT 互相关动态延迟对齐 + 分块 NLMS 自适应滤波），基于播放参考 PCM 抵消蓝牙音箱回灌；播放/播报期间把 AEC 残余信号继续送入 KWS，正常音量说“白猫”即可唤醒打断，纯音乐自回声残余仍由能量门禁丢弃，不误触发唤醒也不进入 ASR；无播放参考时完全旁路直通；ASR 之后再拿当前 TTS 文本与播放时间窗做模糊匹配，过滤掉白猫自己的声音，避免“自己回答自己”；播报/提示音期间在输入管线层暂停 VAD 采集；`audio.echo_cancellation_enabled` 默认开启，可关闭回退旧版延迟+增益门禁；
  - **唤醒词与指令同句**：连贯说“白猫白猫，播放音乐”时，唤醒提示音仍照常播放用于确认，但提示音播放期间到达的音频块进入每客户端有界 FIFO 队列而不丢帧；提示音结束后继续把用户语音送入 VAD，仅靠播放参考信号回声门禁过滤提示音回灌，不再在回声冷却期整段屏蔽拾音；环形缓冲保留最近约 2s 音频，在后续真实语音到达时补回触发唤醒那一块的尾部采样；只喊唤醒词不说话时仍保持静默等待并在 10s 后回落 IDLE，不误触发 ASR/LLM；
  - **待机门禁不变**：IDLE 下麦克风流可以常开，但只跑唤醒词检测，不会把电视或家人聊天当成指令。
- **可听状态通道与 6–8 秒跟问窗口（FOLLOW_UP）与快速退下**：
  - 回答结束后不再默认进入 `60 / 90 / 120 秒` 或“持续（仅前台）”长会话，而是进入短跟问窗口（`follow_up_window_sec`，默认 **8 秒**，可配置 3–15 秒）：入口播放清晰的聆听提示音（G5→E5 `listen` 音）并立即开启收音；窗口内直接说话无需再次唤醒，每次有效语音都会顺延窗口；窗口到期播放明显下行收束的收尾提示音（E5→C5 新增 `close` 音）后回到待唤醒状态，必须重新说唤醒词；
  - 跟问窗口与拾音时序对齐：提示音播放期间到达的音频块不会丢弃（暂存后回放），提示音回灌交给播放参考信号回声门禁过滤；`continuous_conversation_enabled` 关闭时回答后直接回待唤醒、不进入跟问窗口也不播聆听入口音；旧 `continuous_conversation_timeout_sec` 字段仅为配置/接口兼容保留，不再决定默认跟问时长；音乐/古诗/动物游戏/录音期间不自动回听；
  - 说“退下吧 / 退一下 / 退一下吧 / 退下去 / 退下啦 / 休息吧”等口语变体走本地快速通道不调用大模型，随机无语音回应、`是！` 或 `喵呜～`，同时立即关闭跟问窗口与连续对话模式（设置开关同步关闭并持久化）、回到待唤醒状态（需再次说唤醒词），日志记录 `[ROUTE=fast] action=conversation_dismiss`；
  - 免提唤醒支持“白猫白猫”/“白猫”/“小白猫”（KWS 关键词 + VAD/SenseVoice 兜底识别），唤醒时界面即时反馈；
  - 顶部状态栏在说话时展开动态声波、识别文本与白猫回复，回复文字渐进显示（不阻塞 TTS 首音），内置离线安全 Markdown 渲染（先转义 HTML、链接仅允许 http/https/mailto）；状态胶囊实时显示待唤醒 / 在听 / 播报中 / 播放中，模型或按钮请求已被后端收到但尚未响应时显示“在听”，播报/播放中可直接点击状态胶囊停止；
- **移动端优先 PWA（免 iOS 签名过期）**：
  - 首页核心触控面板贴底方便拇指操作，砍掉卡片边框/背景/阴影，只保留超大圆形主按钮（水平居中、垂直偏下，适配 iPhone Pro 屏幕）；打开即默认免提模式（自动流式唤醒监听），同时支持按住说话、松开发送后自动回到免提监听；
  - 音量不再常驻显示：在首页任意空白区域上下滑动时，屏幕中间偏上会出现无边框浮动音量条并实时生效，松手后自动隐藏（同样受护耳上限约束，设置页仍保留原生音量滑块）；
  - 设置页按手机端重要性分组并统一间距，状态摘要提供“编辑”弹窗管理 LM Studio 地址、模型名与 TTS 引擎，所有设置自动保存；本地引擎状态按真实已加载模型判断，服务可达但模型未加载时显示“模型未加载”而非在线；开关为 iOS 风格，支持旧手机纯黑防烧屏收音底座模式；
  - 电脑端同网址直接支持拖拽批量上传 MP3。

---

## 目录结构

```text
AiBot/
├── pyproject.toml                  # Python 3.11+ 依赖与 pytest/ruff 配置
├── config.example.yaml             # 完整配置模板（复制到 config.yaml 生效）
├── ios/                            # iOS 原生 App（SwiftUI + SwiftPM BaiMaoCore，XcodeGen 唯一真源）
├── app/
│   ├── main.py                     # FastAPI 入口，支持 HTTP(8686) + HTTPS(8443) 双栈同时监听
│   ├── config.py                   # Pydantic 配置模型与环境变量覆盖
│   ├── runtime.py                  # 运行时装配、持久化设置热更新、WebSocket 广播
│   ├── db/                         # SQLite 异步仓储（tracks/playlists/play_logs/toddler_moments/dialogue_logs/reminders）
│   ├── reminders/                  # 提醒策略 Planner 与 ReminderService（创建/确认/计划/每日播报）
│   ├── audio/                      # 单声道音频播放引擎、合成提示音、统一输入管线与状态机
│   ├── ai/                         # sherpa-onnx KWS/VAD/SenseVoice、Qwen3-TTS-0.6B、严格硬指令快车道、Strata 客户端
│   ├── media/                      # 拼音与诗句模糊匹配、本地曲库扫描、B站安全检索与响度标准化缓存
│   ├── api/                        # REST 路由与 /ws/client 双向音频/事件通道
│   └── web/                        # 移动端优先 PWA（原生 ES Modules，零 Node 构建依赖）
├── scripts/
│   ├── setup_lan_https.py          # 一键生成支持 hostname.local + 局域网 IP 的自签 Root CA 与 TLS 证书
│   ├── download_models.py          # 下载本地语音模型（Silero VAD / Smart Turn / KWS / SenseVoice / Qwen3-TTS-0.6B）
│   ├── download_animal_sfx.py      # 下载并标准化 12 种 3～5 秒真实动物原声到 data/assets/sfx/animals/
│   ├── deploy_windows.sh           # 从 macOS 通过 SSH 同步代码与音效包至 Windows PC
│   ├── start_baimao_http.bat       # Windows 手动启动脚本（双栈 / HTTP）
│   └── start_baimao_https.bat      # Windows 仅 HTTPS 启动脚本
└── tests/                          # pytest 单元测试与 FastAPI/WS 集成测试
```

---

## 快速安装与启动

### 1. 创建 Python 3.11 环境并安装依赖

```bash
# macOS (开发 / 跑测试)
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ".[voice,dev]"

# Windows PC (生产，推荐使用 uv)
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[voice,dev]"
```

### 2. 配置 `config.yaml`

复制 `config.example.yaml` 为 `config.yaml`（已被 `.gitignore` 忽略，避免泄露本地 API Key），填入你的本地大模型地址（例如 Strata `http://127.0.0.1:47832/v1` 或 LM Studio `http://127.0.0.1:1234/v1`）、`api_key` 与 `model`（或填 `"auto"` 自动探测）。

### 3. 下载本地离线语音模型（首次）

```bash
python scripts/download_models.py
# 如需走代理：python scripts/download_models.py --proxy http://127.0.0.1:7897
```

下载 `silero_vad.onnx`、`smart-turn-v3.2-cpu.onnx`（语义端点判断）、`sherpa-onnx-kws-zipformer-wenetspeech-3.3M`、`SenseVoice-Small` 与 `Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice` 到 `models/`，不会重复下载或干扰你已有的大语言模型。

### 4. 生成局域网 HTTPS 证书（解锁 iPhone Safari 麦克风）

iOS Safari 仅允许在 HTTPS 下调用网页麦克风。运行一次证书脚本（默认自动包含本机 `hostname.local` 及局域网 IP，且二次执行自动复用已有 Root CA）：

```bash
python scripts/setup_lan_https.py --ip 192.168.1.10
```

### 5. 启动服务（自动双栈监听 HTTP 8686 + HTTPS 8443）

```bash
python -m app.main
```

首次配置 iPhone（仅需做一次，永久免签名离线有效）：
1. iPhone Safari 打开 `http://win-desk.local:8686/api/certs/root-ca` 下载并安装描述文件 **BaiMao Local Root CA**；
2. 到 iPhone **设置 → 通用 → 关于本机 → 证书信任设置**，开启 **BaiMao Local Root CA** 完全信任；
3. Safari 打开 **`https://win-desk.local:8443`**，点底部“分享 → **添加到主屏幕**”即可像原生 App 一样使用！

### 为什么刷新会弹出麦克风授权？为什么状态栏有麦克风指示？
- 首页默认开启**免提唤醒监听**：页面加载后会自动调用浏览器麦克风持续听“白猫白猫”，所以 iOS/浏览器会显示橙点/绿点麦克风使用指示，刷新时也会重新发起麦克风访问。这是系统提示网页正在使用麦克风，**不是后端在偷偷录音/保存**；只有“留声机”里手动开始录制，或宝宝背诗触发自动保存原声时才会落盘 WAV，页面切到后台也会自动停止麦克风流。
- 授权是否记住由浏览器决定，网页无法强制“永久授权”。通常同一来源 `https://win-desk.local:8443` 点一次“允许”后会记住；如果每次刷新都弹，常见原因：
  1. 无痕/隐私浏览模式（每次都重新询问）；
  2. Safari 网站麦克风权限仍是“每次询问”：点地址栏 **aA → 网站设置 → 麦克风 → 允许**，或在系统设置中允许 Safari 使用麦克风；
  3. 访问入口变了：`win-desk.local:8443`、`192.168.1.10:8443`、`http://...:8686`、Safari 标签页和“添加到主屏幕”的 PWA 都被浏览器视为不同站点，需要各自授权一次；
  4. 清除了网站数据，或重新生成/未完全信任根证书（证书重新生成后按上面步骤重新安装并信任即可）。
- 项目代码更新本身不会清除浏览器的麦克风授权；只有清理站点数据、换入口、无痕模式或证书信任变化才会让授权重新弹出。

---

## Windows PC 运维与防踩坑指南

### 1. 锁死 JBL Pulse 3 高音质 A2DP 立体声
- 打开 Windows **声音设置 → 更多声音设置 → 录制**；
- 右键禁用 `JBL Pulse 3 Hands-Free AG Audio`；
- 在白猫「设置」页将输出设备选为 `扬声器 (2- JBL Pulse 3)`（`Windows WASAPI` 立体声，后端已自动过滤 Hands-Free 并重采样适配 44.1kHz）。

### 2. RDP 远程调试音频设置
使用 Mac Microsoft Remote Desktop / Windows App 连接 `winpc` 时，请在连接配置中将 **Audio（音频）** 设为 **“在远程电脑上播放（Play on the remote PC）”**，防止 RDP 劫持声卡为 `Remote Audio`。

### 3. Windows 防火墙与交互式后台常驻任务
```powershell
# 放行局域网端口
New-NetFirewallRule -DisplayName "BaiMao Companion" -Direction Inbound -Protocol TCP -LocalPort 8686,8443 -Action Allow

# 通过交互式计划任务在桌面会话常驻启动（确保 WASAPI/蓝牙音箱可用且 SSH 断开不退出）
schtasks /Run /TN "BaiMaoCompanion"

# 查看实时日志（后台轮转日志，含工具调用与 LLM 轮次）
Get-Content C:\Users\Mozihen\AiBot\data\logs\baimao.log -Tail 50 -Wait
# 进程标准输出/异常栈日志
Get-Content C:\Users\Mozihen\AiBot\baimao.log -Tail 50 -Wait
```

---

## iOS 原生 App（BaiMao iOS）

白猫前端已原生化为 iOS App（`ios/` 目录），与现有 PWA 并存、互不影响；本系列不修改 `app/**` 与 PWA 代码。

### 技术选型结论

- **语言/UI**：Swift 5 语言模式、SwiftUI、iOS 17.0+ 部署目标（仅 iPhone、仅竖屏）。
- **依赖**：零第三方依赖，仅使用系统框架（SwiftUI / UIKit / Foundation / URLSession / URLSessionWebSocketTask / AVFoundation）。
- **工程生成**：XcodeGen 管理，`ios/project.yml` 为唯一真源；生成的 `ios/BaiMao.xcodeproj` 不入库。
- **测试**：纯逻辑收敛到 SwiftPM 包 `ios/BaiMaoCore`（iOS 17 + macOS 14，macOS 上 `xcrun swift test` 跑 XCTest），UI 与平台能力在 `ios/BaiMaoApp` 由 `xcodebuild` 编译校验。
- **连接方式**：默认连接后端 HTTP `8686` 端口 `http://win-desk.local:8686`；`Info.plist` 仅开启 `NSAppTransportSecurity.NSAllowsLocalNetworking`，不使用 `NSAllowsArbitraryLoads`，无需在 iPhone 安装自签根证书即可使用麦克风。

### 目录结构

```text
ios/
├── project.yml                      # XcodeGen 工程定义（唯一真源）
├── Config/Signing.xcconfig          # 自动签名设置
├── scripts/{test,build,verify_signing}.sh
├── README.md                        # iOS 总说明与命令速查
├── docs/                            # architecture.md 与 T-013~T-019 功能文档
├── BaiMaoCore/                      # 纯逻辑 SwiftPM 包（ServerConfig/APIClient/BaiMaoSocket/DTO）
└── BaiMaoApp/Sources/               # App 入口、五 Tab 外壳、UI 主题与占位 Feature 视图
```

### 自动签名

- `CODE_SIGN_STYLE = Automatic` + `DEVELOPMENT_TEAM = 9C9K388S8H`（本机 Apple Development 身份所属个人团队），Bundle ID `com.yonghongshi.baimao`。
- 真机构建统一带 `-allowProvisioningUpdates -allowProvisioningDeviceRegistration`，Xcode 自动生成/续期 provisioning profile，无需手工创建 profile。
- 校验命令：`bash ios/scripts/verify_signing.sh`（断言 `CODE_SIGN_STYLE` / `DEVELOPMENT_TEAM` / `PRODUCT_BUNDLE_IDENTIFIER` / `CODE_SIGN_IDENTITY`）；`bash ios/scripts/verify_signing.sh --device-build` 额外执行真机构建并校验 `codesign -dv --verbose=4` 含 `TeamIdentifier=9C9K388S8H` 与 `Authority=Apple Development`。

### 构建、测试与真机安装

```bash
# 完整本地测试：xcodegen + xcrun swift test + iOS Simulator Debug 构建 + Info.plist 断言
bash ios/scripts/test.sh

# 模拟器 / 真机构建
bash ios/scripts/build.sh sim Debug
bash ios/scripts/build.sh device Debug

# 自动签名校验（含真机构建与 codesign 断言）
bash ios/scripts/verify_signing.sh --device-build
```

真机安装步骤：
1. 用数据线连接 iPhone 并在手机上信任此电脑，确保 Xcode 已登录 Apple ID（团队 `9C9K388S8H`）；
2. 执行 `bash ios/scripts/build.sh device Debug`（首次会自动注册设备并生成 profile），或 `xcodegen generate --spec ios/project.yml --project ios && open ios/BaiMao.xcodeproj` 后在 Xcode 选择真机 Run；
3. 推翻后的 App 若使用自定义服务器地址，可在后续「设置」页编辑（T-019），默认 `http://win-desk.local:8686`。

### 服务器连接与本地网络权限

- 默认服务器：`http://win-desk.local:8686`（可在设置页修改并持久化到 `UserDefaults` 键 `baimao.server_base_url`）；
- `Info.plist` 仅允许本地网络明文访问（`NSAllowsLocalNetworking = true`），不开启全局任意加载；已声明中文麦克风与本地网络权限说明；
- 语音采集、实时会话与各功能页由后续票 T-013 ~ T-019 实现，当前为五 Tab 外壳（遥控台 / 磨耳朵 / 动物园 / 留声机 / 设置）与占位页。

### 文档索引

- iOS 原生 App 总说明与命令：[ios/README.md](ios/README.md)
- 架构、目录/类型契约与网络/签名决策：[ios/docs/architecture.md](ios/docs/architecture.md)

---

## 开发调试与测试

```bash
# 代码规范检查与全套自动化测试
.venv/bin/ruff check app tests scripts
.venv/bin/pytest -v

# 从 macOS 一键同步源码至 Windows PC
bash scripts/deploy_windows.sh winpc C:/Users/Mozihen/AiBot
```

### 常用排查接口
- `GET /api/health`：查看音频输出设备与可达性（`output_device` / `output_status` / `output_available` / `output_error` / `output_device_listed` / `audio_output` 区分“设备已列出”与“当前输出可达”）、CPU 语音引擎与 Strata 大模型连通状态（区分服务未连接 / 服务可达但模型未加载 / 模型已加载就绪）
- `GET /api/dialogues?limit=30&speaker=adult&route=llm&q=天气`：查看最近问答记录，支持按说话人（`adult` / `toddler` / `unknown`）、路由（`llm` / `fast:datetime` 等）和关键词筛选；每条包含模型、兜底标记、工具结果与耗时
- `GET /api/audio/devices`：列出全部音频输入/输出设备（含 `is_hfp_warning` / `is_driver_only` / `is_valid` / `is_current` 标记）及当前输出可达状态（`current_output_status` / `current_output_available` / `current_output_listed` / `current_output_error`）
- `POST /api/audio/test_output`：手动输出测试，在当前（或请求体 `device_name` 指定的）输出端点播放约 0.4 秒双音提示并返回真实结果（`ok` / `status` / `device` / `reason` / `duration_sec`；`duration_ms` 支持 100–2000 毫秒，非法输入返回 4xx）；不可达设备返回明确失败结构而不影响其他健康端点状态
- `data/logs/baimao.log`：连续对话会话生命周期查看 `[CONV]` 日志（开始/续期/超时/退下/媒体结束）；全双工排队与抢占查看 `[TURN]` 日志（排队序号、优先级、P0 抢占、后台任务完成）

---

## 声纹建档与说话人角色识别（口吻/音色按人切换）

- **配置**（`config.yaml` 中可选，缺省使用默认值）：
  - `voiceprint.enabled`（默认 `true`）：是否启用声纹识别；
  - `voiceprint.model_path`（默认 `models/voiceprint.onnx`）：本地 ONNX 声纹模型路径（CAM++/ECAPA 类，输入 16k 单声道 float32 原始波形；模型文件不随仓库提交，`models/` 已 gitignore）；
  - `voiceprint.match_threshold`（默认 `0.60`）：余弦相似度判定命中阈值（`>= threshold` 命中）；
  - `voiceprint.min_audio_sec`（默认 `0.6`）：最短有效音频时长，过短音频不提取声纹；
  - `voiceprint.input_name` / `voiceprint.output_name`：模型输入/输出节点名（留空自动探测）。
- **优雅降级**：模型文件缺失、ONNX 加载失败或 `onnxruntime` 不可用时服务照常启动，`VoiceprintEngine.is_ready=false`（原因见 `GET /api/health` → `engines.voiceprint`），识别自动回退到原 `classify_speaker`（F0 基频 + 语言启发式），不影响既有流程；此时声纹样本上传接口返回 `503` 并给出明确中文原因。
- **家庭成员建档 REST API**（角色枚举：`adult` / `adult_male` / `adult_female` / `elderly` / `child`）：
  - `GET /api/speakers`：列出家庭成员与声纹引擎就绪状态；
  - `POST /api/speakers`：`{"name": "妈妈", "role": "adult_female"}` 新增档案；
  - `POST /api/speakers/{id}/samples`：追加录音样本——JSON 传 `{"audio_base64": "<PCM16 或 data-URL/WAV 的 base64>", "sample_rate": 16000}`，或 `multipart/form-data` 上传 `file` 字段 WAV；服务端提取 embedding 并更新归一化平均模板（`sample_count` 累加）；
  - `POST /api/speakers/identify`：上传同格式音频，返回 `{matched, speaker, confidence, threshold, reason}` 当前匹配身份（未命中/过短回退 F0 并给低置信度）；
  - `GET /api/speakers/current`：返回最近一句话识别到的说话人身份；
  - `DELETE /api/speakers/{id}`：删除档案。
- **角色驱动口吻与日志**：每句话优先声纹匹配已建档成员（返回 `speaker_id/name/role/confidence`），未命中才回退 F0/文本分类；`app/ai/llm.py` 按角色把口吻模板注入系统提示（大人自然简洁成人回答、老人放慢/尊重/清楚、孩子 1–2 句且每句不超过 20 字、禁止长串猜测），孩子轮次仍限制 1–2 句；`dialogue_logs` 新增 `speaker_id` / `speaker_role` / `speaker_name` 字段记录身份与角色；重复输入去重缓存按声纹身份隔离，无档案时保持原有行为兼容。

---

## 按段说话人归属（多人插话不拼接成一句）

- **配置**（`config.yaml` 中 `speaker` 段，缺省使用默认值）：
  - `speaker.segment_attribution_enabled`（默认 `true`）：是否启用流式 VAD 段级说话人归属；声纹引擎未就绪（模型缺失/加载失败）时自动跳过，保持原有合并行为；
  - `speaker.discard_non_owner_segments`（默认 `true`）：当前 owner 会话期间，非 owner 的语音段默认丢弃；设为 `false` 时非 owner 段在 owner 段提交后独立成轮，但仍绝不与 owner 拼接；
  - `speaker.speaker_change_threshold`（默认 `0.70`）：待合并/聚类 embedding 余弦相似度低于该值视为换人（已建档成员优先按 `voiceprint.match_threshold` 命中）；
  - `speaker.overlap_low_similarity_threshold`（默认 `0.25`）：段 embedding 与 owner、已建档成员及近期聚类相似度均低于该阈值，且音频出现削波/极端能量/宽带噪声异常时标记为 overlap。
- **行为**：每个流式 VAD 语音段在进入待合并缓冲前先做说话人归属——优先声纹匹配已建档成员（`speaker:<id>`），无档案时按相邻段 embedding 差异做说话人变化检测（`cluster:<n>`）；**只合并同一说话人的相邻段**；检测到换人时立即把前一人缓冲 flush 为独立 turn 再处理新段；默认丢弃非 owner 段（或按配置令其独立成轮），绝不并入 owner 的 utterances；owner 由唤醒/进入会话后的第一位说话人确定，显式唤醒（含打断）会切换 owner；overlap 段与引擎已就绪但无法提取 embedding 的低置信度段直接丢弃，保留 owner 其余不重叠段；短于 `voiceprint.min_audio_sec` 的短段仅标记低置信度（`reason=too_short`）：存在已归属待合并缓冲时沿用当前说话人，缓冲为空或未归属时直接丢弃（`reason=unattributed_short`），不会开启无归属缓冲，也不会被后续说话人或 THINKING 期间补充合并吸收；THINKING 在途 turn 的补充合并仅在双方说话人 key 均非空且一致时才允许。
- **日志**：运行日志输出 `[SPEAKER][SEG]`（归属结果、`owner_claimed`、`speaker_change`、丢弃原因 `reason=non_owner|overlap|low_confidence|unattributed_short`、无归属缓冲边界 `unattributed_boundary`），便于排查多人插话场景。

## 软件回声消除（AEC：播放中正常音量唤醒与打断）

- **问题**：无线 DJI Mic Mini 输入 + 蓝牙音箱输出时，播报/播放音乐会回灌进麦克风；旧 `echo_gate.py` 只做单块最小二乘增益估计且延迟搜索上限 0.28s，判定为回声主导时整块丢弃，导致 KWS 收不到残余用户语音，必须大声喊“白猫”才能打断。
- **实现**（`app/audio/echo_gate.py`、`app/audio/input_manager.py`）：
  - `AdaptiveEchoCanceller`：FFT 互相关在最近 256ms 麦克风历史上搜索 0~450ms 参考延迟（覆盖蓝牙 100~300ms 及无线链路延迟）并跟踪阶跃/缓慢漂移；按延迟对齐后用 512 抽头时域分块 NLMS（`aec_filter_taps`、`aec_step_size`）自适应估计并抵消残余回声与早期反射；首个主 tap 用最小二乘增益初始化加快收敛，检测到残余接近麦克风能量（双重说话）时冻结自适应以保留用户语音；
  - `_condition_echo`：有播放参考时把 AEC 残余信号交给播放/播报期间的 KWS 打断路径；纯回声残余仍由能量门禁丢弃（避免自回声触发 KWS/ASR）；无参考信号或播放静默时 AEC 旁路直通；参考历史不足以覆盖完整延迟范围或尚未锁定延迟时回退旧 `suppress_playback_echo` 门禁；`PlaybackReference` 现有全部经 `_run_sink_exclusively` 的发声路径（提示音/整段 TTS/流式 TTS/填充音/音乐）均写入参考 PCM；
  - 置信门控与参考新鲜度：每块在锁定延迟处按**当前块**与对齐参考的归一化相关重新计算置信，低置信（< 锁定阈值）时绝不用旧增益相减而直接旁路，连续 N 块低置信后释放锁定；`PlaybackReference` 记录最近 append 时间与序号，超过 `aec_max_delay_ms + 150ms` 尾音余量或参考不再更新（播放停止/暂停/打断）时旁路并复位 AEC，避免把过期参考反向注入静音或打断后的用户语音；
  - 性能：16kHz 单声道、512 样本块，AEC 在流式音频消费协程内同步执行（毫秒级/块），不引入异步线程切换；
- **配置**（`config.yaml` 的 `audio:` 段，默认开启，可关闭回退旧行为）：
  - `echo_cancellation_enabled`（默认 `true`）：是否启用软件 AEC；`false` 时回退旧 `suppress_playback_echo` 延迟 + 增益门禁；
  - `aec_filter_taps`（默认 `512`，64~2048）：NLMS 自适应滤波器抽头数；
  - `aec_step_size`（默认 `0.35`，0.01~1.0）：NLMS 步长；
  - `aec_max_delay_ms`（默认 `450`，80~1000）：参考延迟搜索上限（毫秒，覆盖蓝牙 100~300ms）；
  - `aec_erle_db`（默认 `10.0`）：工程 ERLE 目标阈值（自动化测试以 ≥12dB 为验收下限，调试日志在低于目标时提示）；
- **验证**：`tests/test_aec.py` 覆盖 100/200/300ms 延迟 + 衰减 + 混响 + 噪声的合成回声 ERLE（≥12dB）、延迟阶跃 120→280ms 跟踪、纯音乐不触发唤醒与正常音量“白猫”+音乐触发 barge-in 的正负例（含打断后继续喂用户续说/静音块不被过期参考污染）、播报期自回声不进入 ASR/指令、配置开关回退旧门禁、无播放/参考过期旁路直通、置信门控与锁定释放、所有发声路径写入参考 PCM。

---

## 输出设备可达性看门狗与显式故障提示

- **设备解析不静默 fallback**：`resolve_output_device()` 返回 `OutputDeviceResolution`（含 `index` / `name` / `available` / `status` / `reason`，仍兼容 `idx, name = ...` 二元解包）。配置了非空 `audio.output_device_name` 时必须匹配到已列出且非蓝牙 HFP、非虚拟/映射驱动的输出端点，否则返回 `status=unavailable` 与中文原因（如“输出设备不可达：`JBL Pulse 3` 当前未连接或已断开（未找到匹配的输出设备）”），绝不悄悄切到系统默认；留空才表示使用系统默认，且同样优先选择有效端点。`list_audio_devices()` 为每个输出补充 `is_driver_only` / `is_valid`，保留既有 `is_hfp_warning`。
- **启动/切换自检**：`AudioPlayer` 启动（真实 `SoundDeviceSink` 或显式注入 sounddevice 模块）与 `set_output_device()` 切换后会调用 `probe_output_device()`：解析目标端点、打开 `sd.OutputStream` 并写入极短静音帧，校验流处于活跃状态、写入未报 `PortAudioError`（含 `-9986` 设备索引失效）且确实渲染了音频帧；任一失败先调用一次 PortAudio `_terminate()` + `_initialize()` 刷新陈旧句柄/设备列表并重新解析同一目标端点重试（覆盖蓝牙重连与 Windows WASAPI 热插拔），仍失败才置 `output_status=unavailable` / `output_available=false` / `output_error=<中文原因>` 并推送 `system_error`（`code=audio_output_error`），只重试同一目标设备，不静默降级到系统默认。
- **播放/播报期看门狗**：`_run_sink_exclusively` 对每次播放启动停滞看门狗（`output_watchdog_stall_timeout_sec` 内无音频进度即判定输出流挂死/设备消失），`SoundDeviceSink` 对连续写入失败（`output_watchdog_write_error_threshold`，阈值内对同一音频块重试不丢帧）、流非活跃、写入 0 帧/未渲染帧同样判定不可达；触发后立刻中断当前播放（设置停止事件）、返回 0 并复位状态机/队列到可交互状态，通过 `system_error` 推送一次明确中文原因（相同故障按错误消息去重，不刷屏；`_output_failure_latched` 标记后再次播放不再进入“正在播放/正在播报”假象）。设备恢复后下一次播放会静默重新探测（含一次 PortAudio 重初始化），或用 `set_output_device()` / 重新选择设备成功探测后自动解除锁定、恢复播放；看门狗线程在拿到 `_sink_lock` 并通过输出就绪检查后才启动，避免把等待锁的正常播放误判为停滞。
- **健康检查与手动测试 API**：`GET /api/health` 保留原字段并新增 `output_status` / `output_available` / `output_error` / `output_device_listed` / `output_probed` / `audio_output`；`GET /api/audio/devices` 区分“设备已列出”与“当前输出可达”并给出当前设备原因与 `is_current` / `reachable` 标记（按设备名而非缓存索引匹配，蓝牙断连导致索引复用不会误标其他端点）；`POST /api/audio/test_output` 播放极短可辨识双音并返回真实成功/失败结构，支持可选 `device_name` / `duration_ms`（100–2000ms）与非法输入 4xx 校验，测试其他设备不污染当前健康输出状态。
- **配置**（`config.yaml` 的 `audio:` 段，默认开启且向后兼容）：
  - `output_watchdog_enabled`（默认 `true`）：是否启用播放/播报期停滞看门狗；
  - `output_watchdog_write_error_threshold`（默认 `3`，1–20）：连续写入失败达到该次数判定设备不可达；
  - `output_watchdog_stall_timeout_sec`（默认 `4.0`，0.2–30.0）：播放期间无音频进度的判定阈值（秒）。
- **验证**：`tests/test_output_watchdog.py` 覆盖配置设备缺失/HFP/虚拟驱动过滤与不静默 fallback、`/api/health` 与 `/api/audio/devices` 已列出 vs 可达字段、启动探针写失败（`-9986`）与零帧输出触发单次中文 `system_error` 且不进入播放状态、切换设备自检、播放中设备消失/停滞看门狗在阈值内中断与去重、恢复后重播、`/api/audio/test_output` 成功/不可达/非法输入校验、PortAudio 重初始化后陈旧句柄/陈旧设备列表恢复与锁存解除、索引复用不误标当前设备。
- **已知平台限制**：真实 PortAudio `stream.write` 若卡死在底层 C 调用中，协作式 `stop_event` 无法强制其返回；停滞看门狗会在其返回后立即判定并复位状态。

## opencode 语音桥（受控语音委派开发任务）

- **配置**（`config.yaml` 的 `companion.opencode_bridge` 段，默认关闭；`enabled: false` 时工具直接拒绝并语音说明未开启）：

```yaml
companion:
  opencode_bridge:
    enabled: false                  # 默认关闭，确认安全边界后再开启
    repos:                          # 仓库白名单：语音里的仓库 key -> 本机仓库路径
      aibot: "/Users/you/Documents/Projects/AiBot"
    command: "opencode"             # 本机 opencode CLI 路径或命令名
    admin_speaker_ids: [1, 2]       # 可选声纹档案 ID 管理员白名单；配置后仅这些 ID 有效
    admin_roles: ["adult", "adult_male", "adult_female", "elderly"]
    passphrase: ""                  # 可选管理员口令（口述“口令 xxx”或工具参数 passphrase）
    timeout_sec: 300                # 子进程执行超时（5~3600 秒），超时自动清理进程组
    confirm_timeout_sec: 60         # 回读确认超时（5~600 秒），超时自动取消
    max_concurrent: 1               # 并发固定为 1，第二个请求会被拒绝
    branch_prefix: "baimao/opencode"
```

- **工具与触发边界**：新增 `delegate_to_opencode_task(repo, task, diagnosis_only?, no_commit?, passphrase?)`，仅在成年用户明确点名 opencode、要求白猫修复/重构自己的代码或明确说“报个 bug”时由 LLM 调用；普通问答、闲聊、点歌、讲故事、查天气绝不调用。系统提示词明确要求“未确认前不得声称已提交或已修好”，管理员/白名单/确认均由运行时强制拦截，模型无法绕过。
- **安全边界（缺一不可）**：
  1. **管理员门禁**：说话人声纹身份需命中 `admin_speaker_ids`（配置后仅这些 ID 有效）或 `admin_roles` 允许的成年/老人角色；孩子（`child`/`toddler`）与未知说话人一律拒绝，或提供匹配的 `passphrase`（口述口令/工具参数）；拒绝时不创建任务、不启动子进程，并语音给出中文原因。
  2. **仓库白名单**：`repo` 必须是 `repos` 中配置的 key，未命中直接拒绝；执行前在 `data/opencode_worktrees/` 下创建独立 git 分支 worktree，不影响主分支，并在提示中禁止 `git push`/部署/重启服务。
  3. **回读确认**：首次请求只生成 `pending_action(kind=opencode_task)` 与待确认记录，并语音回读“我理解你要修的是：……，对吗？”；只有明确确认（对/是的/改吧/好的）才真正提交，取消（算了/不用了）或确认超时自动取消且绝不执行；孩子确认会被拒绝。
  4. **异步执行与并发=1**：确认后后台任务运行 `opencode run <受限提示>`，带显式超时与独立进程组清理（macOS `killpg` / Windows 进程组），日志写入 `data/logs/opencode_task_<id>.log`（对 token/password/sk-* 等凭据做脱敏）；同一时间最多一个任务，忙碌时拒绝新请求；`opencode` 不存在或 worktree 创建失败返回明确中文错误。
  5. **完成通知与重启**：成功/失败/超时分别更新任务状态并语音播报摘要（修改文件列表、测试通过/未通过或中文错误），成功后询问是否需要重启；只有明确说“重启白猫”才触发重启流程（`restart_callback` 或 `scripts/restart.sh`/`restart.bat`），绝不自动重启；未找到重启脚本时显式报错。
- **审计**：新增 `opencode_tasks` 表（旧库初始化自动迁移创建），记录时间、请求人 `speaker_id/role/name`、原始命令、确认文本、仓库 key/路径、模式（`diagnosis_only`/`no_commit`）、状态（`pending_confirmation/queued/running/succeeded/failed/timeout/cancelled`）、结果摘要、错误、变更文件、测试结果与日志路径；`dialogue_logs` 保留交互记录；`Repository` 提供创建/更新/查询/列表/活跃任务接口。
- **验证**：`tests/test_opencode_bridge.py` 使用假 subprocess 与临时目录覆盖配置默认与 YAML 兼容、关闭拒绝不启动子进程、孩子/未知/口令/声纹管理员门禁、回读确认/取消/超时、成功/失败/超时异步通知与状态复位、并发=1、仓库白名单、DB 迁移与审计字段、仅显式“重启白猫”触发回调、worktree 隔离/超时杀进程/日志脱敏；`tests/test_agent_brain.py` 断言系统提示词与工具 schema 边界。

---

## 近期核心功能实现方案

1. **深度思考隐藏与长度限制**（`app/ai/llm.py`、`app/web/js/views/settings.js`）
   - 开启深度思考时向本地 Strata/OpenAI 兼容接口传入 `thinking_budget`（支持设置页 64 / 128 / 192 / 256 token 切换），并将 `max_tokens` 自动上浮 `min(1024, max_tokens + budget)` 避免思考挤占正文。
   - 严格剥离 `reasoning_content`、`<think>/<thinking>` 及异常泄露的推理前缀；思考耗尽或无有效正文时自动关闭思考直出重试一次，前端全程只展示「正在思考」。
2. **方案 B 跨平台解耦与独立 Qwen3-TTS API**（`app/ai/tts/server.py`、`app/ai/tts/qwen3_api.py`、`app/config.py`）
   - GPU 主机（Windows PC）独立运行 `python -m app.ai.tts.server --host 0.0.0.0 --port 50080`，暴露 `/health`、`/v1/tts/synthesize`、`/v1/tts/stream`（流式 PCM16）与 `/v1/tts/cancel`（毫秒打断）。
   - Mac 主服务配置 `tts_engine: "qwen3_api"` 与局域网 `llm.base_url`（全部 `trust_env=False` 绕过代理），并通过 `config.resolve_data_file(...)` 自动兼容 Windows ↔ macOS 迁移后的数据库路径。
3. **音乐搜索防 412 与跨平台兜底**（`app/media/fetcher.py`）
   - B 站检索前自动拉取 `api.bilibili.com/x/frontend/finger/spi` 访客 `buvid3/buvid4` Cookie 防 `412`；B 站与 `bilisearch` 均失败时自动切 `yt-dlp ytsearch`（YouTube）检索，统一经儿童关键词过滤与 `ffmpeg loudnorm` 缓存到本地。
4. **古诗专属自适应平缓语速**（`app/ai/tts/qwen3_tts.py`、`app/audio/state_machine.py`、`app/web/js/views/settings.js`）
   - 仅对 `poetic=True` 的古诗朗诵生效（自然对话完全不启用）：80 字以内古诗整首单次连续合成，合成后按实测字速（前端「声音与护耳 → 古诗朗诵语速」支持 `1.7 / 1.85 / 2.0 字/秒` 三档切换）在 `[0.70, 1.0]` 安全区间用保音高 `ffmpeg atempo` 对齐，已舒缓的诗保持原声不变，偏快的诗自动拉齐且不变调；不同档位独立缓存。
5. **异常显式反馈与本地语音兜底**（`app/audio/state_machine.py`、`app/audio/player.py`、`app/web/js/app.js`）
   - 当远程 TTS 服务不可达、音频输出设备开流失败或后台播放队列抛异常时，统一推送 `system_error` 事件，前端通过 Toast + 顶部浮窗显示明确中文原因并复位状态；仅远程 TTS 不可达时自动尝试本机系统语音（macOS `say` / Windows SAPI）简短口头提示。
6. **曲库分类细分、改名与模糊点歌先确认**（`app/media/library.py`、`app/media/fetcher.py`、`app/ai/llm.py`、`app/web/js/views/library.js`）
   - 曲库与「最近主听清单」均支持 **儿歌（`song`）/ 诗词（`poem`）/ 故事（`story`）/ 歌曲（`music`）** 四分类筛选，普通歌曲联网检索不再强行追加“儿歌”关键词；
   - 每条曲目支持在页面点击「改名」修改名称与分类（后端自动重算拼音索引）；
   - LLM 调 `play_track` 前主动去除口语指令词还原正式歌名；遇到只说歌手名或模糊歌词片段时先口头回复确认歌名，不直接下载缓存。
7. **LRC 实时同步歌词匹配与显示**（`app/media/lyrics.py`、`app/api/routes_library.py`、`app/audio/player.py`、`app/web/js/views/home.js`）
   - 优先查询网易云公开接口（`/api/search/get` + `/api/song/lyric`），失败自动回退 LRCLIB；综合 **歌名 + 歌手 + 时长差** 打分挑选最匹配版本（自动避开 Live/伴奏等异时长版本）并持久化缓存到 `tracks.lyrics_text`；
   - 播放音频时后台异步补齐歌词，首页按 `position_sec` 实时同步高亮当前句与下一句；曲库「改名」弹窗支持填写歌手并点击「匹配歌词」随时重配。
8. **语音曲库自我修复与换版本重搜**（`app/media/pinyin_utils.py`、`app/media/fetcher.py`、`app/ai/llm.py`、`app/audio/state_machine.py`）
   - 本地模糊匹配识别「歌手的歌名」结构（如“五月天的温柔”），拒绝仅命中歌手名的错曲截胡；
   - 在线候选默认对 Live/现场/翻唱降权、官方原唱加权，并支持 `exclude_urls` 跳过已否决版本；
   - 新增 `manage_track` 工具（`switch_version` / `rename` / `delete`），每轮对话自动注入当前/最近播放曲目上下文，支持语音直接纠正歌名、删错曲或拉黑旧链接换播下一候选版本。
9. **点歌指令强约束、打断轮次记忆兜底与 TTS 语种漂移防护**（`app/ai/llm.py`、`app/audio/state_machine.py`、`app/ai/tts/qwen3_tts.py`、`app/ai/tts/server.py`）
   - 系统提示词与 `play_track` 工具描述要求：用户同时给出歌手名和歌名（即使有同音错字）直接调用工具并按 `query=歌名, author=歌手` 分开填写，不要用相似歌曲/歌手替换，也不要过早或反复反问确认；用户纠正后按新信息直接重查；
   - LLM 轮次在 `speak()` 之前完成 `log_dialogue(...)` 与 `memory.remember_turn(...)`，fast 路径在 `speak()` 被打断抛出 `CancelledError` 时也补写对话记录与短期记忆，确保用户打断播报不会丢上下文；
   - Qwen3-TTS 按文本长度收紧 `max_new_tokens`（约 6 tokens/字 + 16）并提高 `repetition_penalty` 至 1.1，流式与整段合成均按文本长度推导合理时长上限并在失控时截断淡出，抑制模型偶发 missing-EOS / 重复跑飞导致的尾部语种漂移；HTTP TTS 服务改为按请求传入 `speaker` 参数，不修改全局音色也不在请求间互相取消，避免并发流串音色。
10. **策略化本地匹配、精简播放工具与长故事播报**（`app/media/pinyin_utils.py`、`app/media/resolver.py`、`app/media/library.py`、`app/audio/media_playback.py`、`app/ai/llm.py`、`app/ai/tts/qwen3_tts.py`）
   - 新增 `TrackQuery` / `MatchOutcome` / `resolve_tracks()` 与 `MediaResolver`：`category`、`author` 作为硬约束先过滤，匹配策略区分点歌、歌词片段、幼儿背诵、背景音乐；歌词匹配只允许完整分句或高相似度片段，禁止跨词子串命中（如“狼来了”不再从“大灰狼来了”中截出），并返回 `category_mismatch` / `author_mismatch` 等结构化原因；
   - 拆分 `play_track`：工具本身只保留 `query / author / category / prefer_mode`，本地解析、联网搜索/缓存、播放副作用分别由 `MediaResolver`、`MediaSearch`、`MediaPlaybackService` 承担；版本纠错/重搜统一归 `manage_track(switch_version)`，播放前二次校验类别，story 请求绝不跨类播成儿歌；
   - 讲故事支持两条合法路径：LLM 直接生成 300～600 字故事（放宽故事回复长度与 token 预算）或调用 `play_track(category='story')` 找故事音频；Qwen3-TTS 长文本按句子分段流式合成，保留打断与时长熔断。

11. **聆听提示音与播报期回声门禁、卡顿队列自愈**（`app/audio/chimes.py`、`app/audio/input_manager.py`、`app/audio/state_machine.py`、`app/audio/work_queue.py`、`app/ai/tts/qwen3_api.py`、`app/api/routes_playback.py`）
   - 新增 `listen` 提示音：每次回答完毕恢复连续聆听前通过扬声器播放柔和双音（G5→E5），并短暂屏蔽该提示音回声后再启用 VAD，让用户仅凭声音就能判断“白猫开始听了 / 说完了”；
   - 连续对话中当白猫正在播报、播放媒体或回声冷却时，输入管线不再向 VAD 喂音频，仅保留唤醒词 KWS 用于显式打断；唤醒打断后同时取消优先级队列中的待执行旧任务并清空 `queued_turns`，避免旧语音在几分钟后突然被回复；修复顶部状态胶囊点击停止调用不存在的 `interrupt_all()` 导致 500 无法停止的问题；
   - Qwen3-TTS HTTP 流式首块超时缩短为 20s 并记录 `last_stream_error`：流式超时/断连时直接上报明确中文 `system_error` 并触发本机语音兜底，不再静默回退整段合成再卡住一分钟；空异常消息（如 `ReadTimeout`）也能正确归类为超时提示。

12. **同句唤醒词+指令不丢帧**（`app/audio/input_manager.py`、`tests/test_wake_flow.py`、`tests/test_conversation.py`）
    - `submit_stream_bytes` 将“ingest 忙时直接 return”改为每客户端有界 FIFO 队列（默认 64 块），按到达顺序逐块调用 `feed_continuous_chunk`，队列满时丢弃最旧块并输出含累计丢弃数的 warning 日志；
    - 唤醒后的 woken 分支不再用回声冷却期整段丢弃输入，改为仅在实际播报/媒体发声时暂停 VAD，提示音回灌交给播放参考信号回声门禁过滤；环形缓冲保留约 2s 音频，唤醒时记录触发块尾部重叠，在后续真实语音到达时补入 VAD，只喊唤醒词时不会回放触发词本身，保持 10s 静默等待与超时回 IDLE；
    - 自动化测试覆盖提示音窗口内到达的指令块完整进入 `handle_audio_utterance`（`via=wake`）、队列 FIFO 与溢出丢最旧及日志、唤醒回声过滤不回归、仅唤醒静默不触发 ASR/LLM 与后续补指令可识别。

13. **单层端点判定：缩短说完到开始 ASR 的等待**（`app/config.py`、`app/runtime.py`、`app/ai/wake_vad.py`、`app/audio/input_manager.py`、`config.example.yaml`、`tests/test_utterance_merge.py`、`tests/test_wake_flow.py`）
    - `companion` 新增 `utterance_min_silence_ms`（默认 `350`），`VadEngine` 未显式传参时读取该配置，`AppRuntime` 构造 VAD 时显式传入配置值；Silero `min_silence_duration` 与能量 fallback 使用同一阈值；
    - `utterance_merge_gap_ms` 默认由 `800` 降为 `400`、`utterance_semantic_incomplete_wait_ms` 默认由 `1200` 降为 `600`，旧 `config.yaml` 不写这些字段时自动采用新默认值；
    - 语义端点就绪且判定完成时 VAD 吐段后立即提交（不等待 gap/续接窗口）；判定未完成时仅等待一次 `600ms` 续接窗口，窗口内续接语音继续合并；语义不可用时只保留一次 `400ms` 短间隙合并相邻段，不再叠加第二层长等待；
    - 自动化测试覆盖：语义完成即时提交、默认 400ms 单层间隙合并与超时成轮、默认 600ms 续接窗口合并与超时提交、VAD 静音默认值与配置生效（含 `runtime` 装配透传）。

14. **备忘录与提醒：语音记录、智能提醒策略、每日首次成年对话播报与 Web 管理列表**（`app/reminders/**`、`app/db/database.py`、`app/db/models.py`、`app/ai/llm.py`、`app/audio/state_machine.py`、`app/audio/work_queue.py`、`app/api/routes_reminders.py`、`app/config.py`、`app/main.py`、`app/web/**`）
    - **数据层**：新增 `reminders` 与 `reminder_events` 表（`CREATE TABLE IF NOT EXISTS`，旧库初始化不破坏已有表），`Repository` 提供创建/更新/完成/取消/列表/事件标记与成年用户活跃度查询；状态含 `pending_confirmation / active / completed / cancelled`。
    - **语音用法**：对白猫说“15号提醒我洗车”“明天下午三点提醒我开会”等即可触发提醒意图；LLM 按系统注入的当前本地日期解析相对日期，缺事项或日期只追问缺少的关键信息（地点/备注可选不阻塞），信息完整时创建待确认记录并回读一次（如“好的，1月15日洗车，对吗？”），用户确认后转 `active` 并自动生成计划事件；说“做完了 / 不用提醒了 / 改成… / 晚点再提醒 / 我有哪些提醒”走 `manage_reminder`（`confirm/update/cancel/complete/snooze/list`）。不会反问“那我14号提醒你吗”这类内部计划问题。
    - **提醒策略阈值**（`app/reminders/planner.py`，固定 `now` 可注入）：`rare_user = 最近7天成年对话自然日数 <= 2 或 距上次成年对话 >= 3 天`（可通过 `config.yaml` 的 `reminders.rare_active_days_7d`、`reminders.rare_days_since_last` 调整，默认启用）。到期日距创建日 ≥ 4 天：low 前1天；normal 正常前2/1天、rare 前5/1天；high 正常前3/1天、rare 前5/1天。间隔 1～3 天：low/normal 前1天，high 前2/1天（仅保留未来点）。间隔 ≤ 24 小时的时间型任务：high 前2小时+前30分钟、normal 前45分钟、low 前15分钟；全天日期型不生成小时级计划。到期日当天若此前没有任何已送达事件，首次成年对话补一条 `due_fallback`；若此前已送达过至少一次则不再加当天第3次提醒；逾期后每次成年对话都会以“已逾期”继续提示，同一提醒同一天最多一次，直到完成/取消。
    - **每日首次成年对话播报**：仅在成年用户轮次（`speaker.is_adult`）触发，宝宝说话不触发也不消耗当天提醒；多个待提醒合并为一次确定性中文播报（“提醒一下：明天要洗车。” / “提醒一下：今天要洗车。” / “提醒一下，1月15日的洗车已经过了哦。”），在正常回复前插入、不打断本轮指令；播报被取消/异常时撤回 `sent` 标记以便重试。
    - **Web API 与页面**：新增 `GET/POST /api/reminders`、`PATCH/DELETE /api/reminders/{id}`、`POST /api/reminders/{id}/complete`、`POST /api/reminders/{id}/snooze`，返回 `events`、`next_remind_at` 与分组；底部导航新增「提醒」页，按已逾期 / 今天 / 即将到来 / 已完成 / 已取消分组，支持手动新建、编辑（事项/日期/时间/地点/备注/重要程度）、确认、完成、暂停/启用、删除；修改日期或重要程度会重算 pending 事件并保留已发送历史。iOS 系统「提醒事项/日历」无法被普通 PWA 写入，本功能只维护白猫自己的提醒数据。

15. **可听状态通道与短跟问窗口（FOLLOW_UP）**（`app/config.py`、`app/audio/chimes.py`、`app/audio/input_manager.py`、`app/audio/state_machine.py`、`tests/test_conversation.py`、`tests/test_wake_flow.py`）
    - 新增 `CompanionConfig.follow_up_window_sec`（默认 8 秒，约束 3–15 秒）；`_arm_conversation` 与 `_conversation_timeout` 只负责 FOLLOW_UP 窗口生命周期：回答结束后播一次 `listen` 入口提示音并立即开启收音，窗口内每次有效语音自动顺延 deadline（计时任务按 generation 取消、不重复播放提示音），到期时播放一次新增的下行收尾音 `close`（E5→C5）后回到 `IDLE` 待唤醒，超时路径保持幂等且不重复播放；
    - 提示音播放期间到达的音频块进入暂存缓冲（上限 64 块）并在提示音结束后回放，窗口收音改用真实播报状态门控而不再因提示音回声冷却丢弃用户第一句话；`continuous_conversation_enabled` 关闭时回答后直接回待唤醒、不进入跟问窗口也不播入口音；“退下吧”仍立即关闭窗口与连续模式；状态机新增 `follow_up_active` 暴露当前是否处于跟问窗口；
    - 自动化测试覆盖默认/可配置窗口时长与范围校验、回答后 `listen` 入口提示音与免唤醒收音、提示音期间音频暂存、窗口内有效语音顺延 deadline、到期仅播一次 `close` 且需重新唤醒、关闭开关跳过窗口，以及 `close` 音高下行且与 `wake`/`listen` 明显区分。

16. **陪聊模式（CHAT）与无意义输入门禁**（`app/ai/fast_router.py`、`app/ai/llm.py`、`app/audio/chimes.py`、`app/audio/input_manager.py`、`app/audio/state_machine.py`、`app/config.py`、`app/db/models.py`、`tests/test_conversation.py`、`tests/test_fast_router_and_state.py`、`tests/test_agent_brain.py`）
    - **显式陪聊入口/退出（零 LLM 快速路径）**：`fast_router` 新增 `conversation_enter_chat`（整句严格匹配“开启陪聊模式 / 进入陪聊 / 打开聊天模式 / 聊会儿天 / 聊一会 / 陪我聊聊天 / 陪我说说话 / 我问你一些问题 / 问你几个问题 / 陪我玩会儿”，可带“白猫”前缀，普通提问“聊天机器人是什么”不会误触发）与 `conversation_exit_chat`（“不聊了 / 结束陪聊 / 结束聊天 / 别聊了 / 睡觉吧”，并兼容既有“退下吧 / 退一下 / 休息吧” dismiss），均为 P0 控制类快速动作；
    - **CHAT 会话生命周期**：`CompanionConfig.chat_mode_timeout_sec` 默认 90 秒（约束 30–300），进入后免唤醒持续聆听、每次有效语音顺延超时，进入播一次专属三连上行提示音 `chat_enter` 并只播一次极短确认语“好，我在听。”，后续每轮不再重复提示音/确认语；退出或超时播放专属三连下行收尾音 `chat_exit` 并回到 `IDLE` 待唤醒；显式陪聊不受 `continuous_conversation_enabled` 开关影响，普通跟问窗口仍使用 `listen`/`close`；
    - **ASR 后、LLM 前规则门禁**：仅重复唤醒词（“白猫白猫白猫”）→ 只播一声轻应答音 `ack`、不调 LLM 不播 TTS 并顺延窗口；同一来源约 8 秒内连续相同/高度相似转写（相似度 ≥0.85）→ 静默丢弃防复读；纯语气词/拟声词/无实义单字且未命中快速路径 → 直接丢弃不猜意图；所有丢弃写入 `dialogue_logs`（新增可迁移的 `status` / `reason` 列，`status=dropped`、`reason=wake_only/noise_repeat/meaningless/llm_drop`，支持按状态/原因查询，丢弃记录不进入短期对话记忆）；
    - **大模型 `[DROP]` 契约与宝宝约束**：系统提示词明确要求无意义输入只回复固定标记 `[DROP]`、禁止猜测性长回复和工具调用；状态机拦截 `[DROP]`（含首尾空白/标点）不合成不播放并回落到可继续聆听状态；宝宝轮次回复自动限制为 1–2 句，每轮最多一次极短澄清（如“你在说什么呀？”），重复澄清仍不明确则按 `llm_drop` 丢弃。

17. **声纹建档与说话人角色识别**（`app/ai/voiceprint.py`、`app/ai/speaker_age.py`、`app/db/database.py`、`app/db/models.py`、`app/api/routes_settings.py`、`app/audio/state_machine.py`、`app/ai/llm.py`、`app/config.py`）
    - 新增 `VoiceprintEngine`（可插拔 provider，默认本地 ONNX 声纹模型；缺失/加载失败时 `is_ready=False` 自动降级到 F0/文本分类）与余弦相似度、平均模板、阈值判定纯函数；
    - 新增 `speakers` 表及 CRUD（样本累加更新归一化平均模板），`dialogue_logs` 增加 `speaker_id/speaker_role/speaker_name` 可迁移列；
    - 新增 `/api/speakers` 系列接口（列表/创建/追加样本/识别当前身份/删除，支持 base64 PCM16、data-URL 与 multipart WAV，非法输入 4xx）；
    - 状态机每句优先声纹识别并把身份/角色传入 LLM 与日志，按身份隔离重复输入去重缓存；LLM 系统提示按 adult/elderly/child 注入口吻模板（孩子限制 1–2 句、每句 ≤20 字）。

18. **按段说话人归属与 owner lock**（`app/ai/voiceprint.py`、`app/audio/input_manager.py`、`app/config.py`、`tests/test_speaker_separation.py`、`tests/test_conversation.py`）
    - `voiceprint` 新增 `SegmentSpeaker` 与 `identify_segment`：优先匹配已建档声纹，无档案时用相邻段 embedding 余弦相似度做换人检测；短段返回低置信度 unknown 不硬猜；低相似且伴随削波/能量/谱异常的段标记 overlap；同时提供 `speaker` 配置段（归属开关、非 owner 丢弃开关、换人阈值、overlap 相似度阈值）；
    - `input_manager` 在合并缓冲前逐段归属：同一说话人继续合并；换人立即 flush 前一人的 turn；owner lock 记录唤醒/入会话后的当前 owner 并随显式唤醒切换；默认丢弃非 owner 段（可配置为独立成轮）；overlap 与低置信度无 embedding 段丢弃并保留 owner 其余不重叠段；输出 `[SPEAKER][SEG]` 归属/换人/丢弃日志；
    - 测试覆盖同说话人合并、A/B 相邻不拼接、owner lock 与非 owner 丢弃/独立成轮、overlap 丢弃保留 owner 其余段、无档案 embedding 换人与阈值生效、短段低置信度，以及真实状态机流式链路中 ASR 仅收到 A 的音频。
19. **软件 AEC：播放中正常音量唤醒与打断**（`app/audio/echo_gate.py`、`app/audio/input_manager.py`、`app/config.py`、`tests/test_aec.py`）
    - `echo_gate.py` 新增流式 `AdaptiveEchoCanceller`：FFT 互相关搜索并跟踪参考延迟（0~450ms，覆盖蓝牙 100~300ms），按对齐结果做 512 抽头分块 NLMS 自适应抵消（含混响拖尾），主 tap 以最小二乘增益初始化、双重说话时冻结自适应；保留 `PlaybackReference`、`suppress_playback_echo` 与文本过滤接口兼容；
    - `input_manager._condition_echo` 在 AEC 启用且已锁定时使用自适应残余，把残余信号继续送入播放/播报期的 KWS 打断路径（正常音量“白猫”可触发 barge-in），纯回声残余由能量门禁丢弃以防误唤醒；无播放参考时直通，配置关闭或 AEC 预热未锁定时回退旧门禁；每块按当前块置信门控，低置信或参考过期（超过延迟+尾音窗口/不再 append）时旁路并释放锁定，避免播放停止后旧增益反向注入用户语音；
    - `AudioConfig` 新增 `echo_cancellation_enabled`（默认 `true`）、`aec_filter_taps`、`aec_step_size`、`aec_max_delay_ms`、`aec_erle_db`；补充合成回声 ERLE、延迟阶跃跟踪、播放中唤醒正负例（含打断后续说）、自回声隔离、旁路直通与参考过期、配置回退与发声路径参考信号覆盖测试。
20. **输出设备可达性看门狗与显式故障提示**（`app/audio/player.py`、`app/api/routes_settings.py`、`app/api/routes_playback.py`、`app/config.py`、`tests/test_output_watchdog.py`）
    - `resolve_output_device()` 改为返回 `OutputDeviceResolution`（保留二元解包兼容），配置设备未匹配/仅 HFP/虚拟驱动时明确 `unavailable` 与中文原因，不静默 fallback 系统默认；`PlaybackSnapshot` 新增 `output_status` / `output_error` / `output_available` / `output_probed`；
    - `AudioPlayer.probe_output_device()` 在启动与切换设备后打开真实输出流并写入极短静音帧校验活跃与帧消费，失败立即标记不可用并推送一次中文 `system_error`；`set_output_device()` 同步执行自检；
    - `_run_sink_exclusively` 增加无进度停滞看门狗，`SoundDeviceSink` 增加连续写入失败/流中断/零帧检测，触发后中断播放、复位状态并按消息去重推送一次 `system_error`，恢复重新探测/重选设备后可继续播放；`play_output_test()` 播放短双音并返回真实结果；
    - `/api/health` 与 `/api/audio/devices` 暴露当前输出可达性/原因及已列出标记；新增 `POST /api/audio/test_output`（可选 `device_name` / `duration_ms` 校验，合法 200、不可达结构化失败、非法输入 4xx）；`AudioConfig` 新增 `output_watchdog_enabled` / `output_watchdog_write_error_threshold` / `output_watchdog_stall_timeout_sec`。

21. **opencode 语音桥：受控语音委派开发任务**（`app/config.py`、`app/ai/agent_tools.py`、`app/ai/llm.py`、`app/audio/state_machine.py`、`app/db/database.py`、`app/db/models.py`、`tests/test_opencode_bridge.py`、`tests/test_agent_brain.py`）
    - `CompanionConfig.opencode_bridge` 默认关闭，包含仓库白名单、opencode 命令、管理员声纹 ID/角色与口令、执行/确认超时与 `max_concurrent=1`；
    - `app/ai/agent_tools.py` 新增 `run_opencode_task`：独立 git worktree 分支执行 `opencode run`、显式超时并清理进程组、采集 `git status` 变更与测试通过标记、日志脱敏与中文摘要，命令不可用时明确返回“opencode 不可用”；
    - 状态机新增 `delegate_to_opencode_task` 工具处理：关闭拒绝、管理员门禁（孩子/未知拒绝、声纹 ID/角色/口令命中）、仓库白名单校验、并发=1、回读确认 `pending_action` 与超时取消、确认后异步执行、完成通知语音汇报并询问是否重启白猫；仅明确“重启白猫”才调用重启回调/脚本；
    - 新增 `opencode_tasks` 审计表与仓储 CRUD，记录请求人、原始命令、确认文本、仓库、状态、结果摘要、日志路径等。

22. **古诗结尾动态化与 LLM 主导意图识别**（`app/audio/state_machine.py`、`app/ai/llm.py`、`app/ai/fast_router.py`、`app/audio/input_manager.py`、`tests/test_poem_closing_and_intent.py`）
    - **古诗动态收尾**：删除写死的“想再听一遍可以说再听一遍”；朗诵开始时异步调用 `LMStudioClient.generate_poem_closing_hint`（不带工具、随机风格提示、≤40 字）并在正文结束后短超时等待，LLM 缺失/失败/超时则从不少于 4 条随机短语池兜底；收尾语以 `poetic=False, speed=1.0` 单独合成播放，播放前注册回声检测，不写入古诗正文缓存；
    - **静态缓存与旧缓存迁移**：古诗缓存只保存开始提示音 + 诗句 + 结束提示音（+ 静态 `imagery_note`），签名升至 `v7_qwen3` 并改用 `cache/tts_poems_v2/`；首次使用时安全删除旧 `cache/tts_poems/` 生成 WAV；第二次朗诵正文 0ms 命中缓存但动态收尾语仍重新生成并播放；续播只针对正文缓存；
    - **严格硬指令白名单**：`fast_router` 只用 `fullmatch` 保留播放控制、待确认/取消/恢复暂停媒体与宝宝诗句反向匹配；点播/朗诵/按作者队列/磨耳朵/日期时间/动物音效与游戏/录音/陪聊进入退出退下全部返回 `None` 交由 LLM + 工具；
    - **补齐动作工具**：新增 `stop_recording_mode`、`stop_animal_game`、`conversation_control(enter_chat|exit_chat|dismiss)` 并注册到工具 schema 与动作工具集合；`_dispatch_plan` 将 `dismissed` / `conversation_exit` / `chat_mode` / `conversation_mode` 等标志合并到 LLM 结果顶层，`AudioInputManager._after_turn_result` 同时兼容嵌套 `conversation_control` 结果的会话生命周期判定；
    - **“再听一遍”双层防误触**：共享判定 `is_playback_question_or_meta` 对问号与提问/讨论线索返回 True；fast path 在硬控制匹配前拦截，LLM 工具执行层对提问/讨论语境拒绝 `playback_control`（返回 `ok:false` + 中文 hint 回灌模型），工具描述与系统提示明确禁止在提问/讨论中调用播放控制。

## 项目规范与 Bug 追踪
- 项目开发与部署总则：[AGENTS.md](AGENTS.md)
- Bug 修复记录单：[BUGS.md](BUGS.md)
