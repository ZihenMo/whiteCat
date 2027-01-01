# 白猫（BaiMao）项目开发与部署规则

## 0. 项目总则（文档、Bug 记录与异常反馈规范）
- **新增功能必须同步文档**：每次新增功能时，必须在 [README.md](README.md) 中写入简要的功能实现方案（模块过长时可拆分到 `docs/` 并在 `README.md` 中索引）。
- **修复 Bug 必须登记 Bug 单**：每次修复 Bug 后，必须在根目录 [BUGS.md](BUGS.md) 中追加一条记录，写明**日期、现象、简要原由、修复方案与对应提交哈希**，便于后续追溯与防回归。
- **异常必须显式反馈（禁止静默失败）**：任何用户可感知的链路失败（TTS 服务不可达、LLM 离线/超时、音频输出设备异常、找歌/工具失败等），都必须向前端推送 `system_error` 显式展示中文原因并复位状态；若仅是远程 TTS 不可达且本机音箱可用，应自动用本机系统语音简短播报异常原因，绝不能静默无声。

## 1. 跨平台兼容原则（macOS + Windows 必须同时兼容）
- **禁止为单一系统来回修改代码**：所有核心代码、路径处理、音频设备枚举、进程/脚本逻辑必须同时兼容 **macOS（Apple Silicon / Core Audio）** 与 **Windows（WASAPI / CUDA）**。
- **平台差异必须在代码内显式隔离**：
  - 操作系统分支统一用 `sys.platform == "darwin"` / `sys.platform == "win32"` 或运行时能力探测，不要硬编码 Windows 盘符、反斜杠路径或 macOS 专属二进制路径。
  - 环境相关配置（LLM 地址、TTS 引擎/API 地址、音频设备名、模型目录、密钥）一律通过 gitignored 的 `config.yaml` 覆盖，不改动已提交的业务代码。
- **前端兼容**：`app/web/js/**/*.js` 必须保持 **iOS 12.4 Safari** 兼容，禁止使用 `?.`、`??`、`.replaceAll(`。

## 2. 推荐部署拓扑（方案 B：算力与主服务解耦）
- **单机全本地（Windows PC）**：主程序 + 本地 Strata LLM + 本地 `qwen3`（CUDA Graphs）。
- **跨机解耦（Mac 主程序 + Windows PC 算力节点）**：
  - **Mac 端**：运行白猫主服务（FastAPI、SQLite、`sherpa-onnx` KWS/VAD/ASR、`Smart Turn v3.2`、Core Audio 播控与 PWA），配置 `llm.base_url` 指向 Win PC 的 Strata，`voice_models.tts_engine: "qwen3_api"` + `qwen3_tts_api_url` 指向 Win PC 的独立 Qwen3-TTS API 服务。
  - **Win PC 端**：运行 Strata（LLM）与独立 TTS 服务（`python -m app.ai.tts.server --host 0.0.0.0 --port 50080`），独享 RTX 4080 Super CUDA Graphs 加速，主程序重启无需重载模型。
  - 局域网请求一律使用 `trust_env=False`，避免本机代理软件劫持内网流量。

## 3. 数据库与记忆跨平台迁移
- 迁移时只需拷贝 `data/baimao.db` 以及 `data/assets/`、`data/recordings/` 即可完整保留所有对话历史、磨耳朵记录、本周歌单、宝宝留声机与缓存音频。
- 代码读取数据库中的 `audio_path` / `audio_clip_path` 时，统一使用 `config.resolve_data_file(...)`，自动把异地/跨系统旧绝对路径（如 `C:\...\data\...` ↔ `/Users/.../data/...`）映射到当前机器的 `config.data_path`。

## 4. 产品与依赖约束
- **不做动物角色扮演**：“白猫”仅为唤醒词与助手名，禁止自称小猫咪或称呼用户/宝宝为小猫咪。
- **默认不循环**：播放模式默认 `repeat_mode = "off"`，除非用户明确指令。
- **Windows CUDA Graphs 依赖锁定**：Win PC 端 `faster-qwen3-tts==0.5.4` 依赖 `torch==2.6.0+cu124` 与 `transformers==5.15.1`，不要随意升级 `transformers` 至 `>=5.16`。
- **禁止提交敏感文件**：`config.yaml`、`certs/`、`models/`、`data/baimao.db`、`data/recordings/`、`data/assets/cache/` 保持在 `.gitignore` 中。

## 5. Git 提交规范
- 所有 Git 提交说明（标题及正文）必须使用中文；专有名词、技术标识符可保留英文，禁止仅用英文写提交说明。
- 提交说明应简明说明变更目的与影响范围，推荐使用中文动词开头。
