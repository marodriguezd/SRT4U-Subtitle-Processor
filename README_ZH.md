<div align="center">
  <img src="assets/icon.png" alt="SRT4U 徽标" height="96" />
</div>

# SRT4U - Subtitle Processor

[![License: GPL-3.0-only](https://img.shields.io/badge/License-GPL--3.0--only-blue.svg)](LICENSE)
[![Python: 3.14+](https://img.shields.io/badge/Python-3.14+-3776AB.svg?logo=python&logoColor=white)](https://python.org)
[![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52.svg?logo=qt&logoColor=white)](https://pypi.org/project/PyQt6/)
[![Platforms](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)]

[**English**](README.md) | [**Español**](README_ES.md) | [**Deutsch**](README_DE.md) | [**Français**](README_FR.md) | [**Italiano**](README_IT.md) | **中文**

桌面应用，用于翻译、编辑、清理与转换字幕文件（`.srt`、`.vtt`、`.ass`/`.ssa`、`.txt`），带实时同步视频播放器与直接视频烧录导出。

当前版本：**[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)**（Latest）。详情见 [RELEASE_NOTES.md](RELEASE_NOTES.md)。

![SRT4U 预览](assets/preview_en.png)

![烧录对话框](assets/burn_en_light.png)

![Pipeline 页面](assets/pipeline_en_light.png)

## 运行 SRT4U 的两种方式

SRT4U 是同一个应用，提供两种受支持的运行方式。两者的区别在于
你需要安装什么，以及字幕核心（解析、清理、QA、分析）如何执行
——结果永远相同。

### 路线 A — 纯 Python

克隆仓库，全部通过 Python 运行。无需编译任何东西：`uv sync`
即可。

- **你得到什么：** 完整的应用——GUI、CLI、REST API、翻译、转录、
  流水线——字幕核心由 Python 实现计算。
- **你需要什么：** Python 3.14+ 和 `uv`。别无其他。
- **需要知道：** FFmpeg 仅在视频烧录（及视频工具）时才需要；
  其余功能无需它也能运行。可选附加组件 `api` 仅在需要
  REST API 时才安装；转写不需要任何附加组件。
- **适合：** 试用 SRT4U、参与贡献、阅读代码或从中学习，以及
  任何无法编译的环境。

### 路线 B — 编译版（“三明治”）

同样的 Python 界面，字幕核心由编译后的原生引擎执行，追求速度。
引擎的准入门槛是与 Python 实现逐字节一致；如果引擎二进制缺失，
Python 实现会计算出相同的结果——引擎是优化手段，永远不是
必需品。

- **Linux 与 macOS：** 引擎用 [Blood](https://blood-lang.org)
  编写，一条命令即可从 `engine/` 中的源码构建（见配方）。目前它
  服务于 `.srt`、`.vtt`、`.ass`、`.txt` 文件的无翻译处理；
  带翻译的处理仍走 Python 路径。
- **Windows：** 引擎是 Blood 引擎的 Rust 孪生实现，受同一契约
  与同一一致性门槛约束，一条命令即可从 `engine-rs/` 中的源码
  构建（见配方）。Windows 构建会将其打包进可执行文件，因此
  `.msi` 安装程序就是完整的三明治。
- **你需要什么：** 路线 A 的全部要求，加上引擎工具链——
  Linux 与 macOS 用 Blood，Windows 用 Rust（版本已固定；
  配方中一条安装命令即可）。
- **适合：** 今天在 Linux、macOS 与 Windows 上处理大文件和批量任务。

### 构建配方

一份配方即可在任何操作系统上构建任一路线：
**[BUILDING.md](BUILDING.md)**——每条路线的前提条件、编号步骤、
如何构建引擎，以及如何验证结果。下方的
[安装与运行](#安装与运行)一节详细介绍了路线 A。

## 功能

- 多语言界面（i18n）：
  - 启动时经 `QLocale` 自动检测系统语言。
  - 运行时实时切换语言，无需重启应用。
  - 支持 6 种语言：英语（`en`）、西班牙语（`es`）、德语（`de`）、意大利语（`it`）、法语（`fr`）与简体中文（`zh-CN`）。
  - 双入口：顶栏快速切换器与设置页持久化选择。
- 视频烧录（硬字幕导出）：
  - 将字幕永久嵌入视频文件（`.mp4`、`.mkv`、`.webm` 等）。
  - 可视化定制：字号、颜色（白、黄、青）与阅读框（半透明、实心或无——仅文字描边、无背景框）。
  - 自适应分辨率渲染：字幕按视频高度等比缩放（从 480p 到 4K 及竖屏 Reels/TikTok）。
  - 自动重叠清理：防止重叠的字幕时间码在屏幕上碰撞。
  - 实时进度弹窗，含编码速度（x）、已用时间与 ETA。
- 交互式翻译工作室：
  - 实时并排卡片编辑器，逐行审校与优化翻译。
  - 与内置视频播放器同步（点击任意字幕跳转到对应视频帧）。
  - 即时搜索过滤 cue。
- 翻译引擎：
  - Marian（本地）：opus-mt 模型在本机以 CTranslate2 推理；每个语言对的模型在首次使用时下载。无账户、无 API key，任何内容都不离开本机。
- 自动清理：去除 Telegram 频道（`t.me`）、URL、字幕组成员名单、广告与音乐标记（`♪`），同时保留有效对白与格式标签（`<i>`、`<b>`、ASS 样式）。
- 格式转换：`.srt`、`.vtt`、`.ass` 与纯文本 `.txt` 之间双向转换。
- 批量处理：多文件队列，按文件跟踪进度。
- 字幕分析与确定性 QA：分组的内容/时间/质量指标加基于规则的校验（`analyze`/`qa`，JSON/CSV）。
- 翻译基准：可复现的多提供方对比，JSON/CSV 报告与离线分析 notebook。
- 本地 SQLite 历史：每次执行记录聚合指标（历史页、`history` CLI）；不存文本、密钥或媒体。
- **本地 REST API**（可选 `[api]` extra）：`/api/v1`，含分析、QA、翻译/处理/转写/pipeline 任务、历史、基准、OpenAPI 文档；默认绑定 localhost，无鉴权。
- **本地 Cohere 转写**：音频/视频 → 字幕，feeding 分析、QA、清理、翻译、烧录。CrispASR 运行时与模型不捆绑；首次使用时下载一次，按版本与 SHA-256 固定。
- 端到端媒体流水线：`srt4u pipeline` / Pipeline 页 / `POST /api/v1/pipeline` 串联转写 → 清理 → 分析 → QA → 可选翻译 → 终检 QA → 导出 → 可选烧录，按阶段报错，并在阶段之间协作式取消。
- Headless CLI：不启动 PyQt6 即可批量处理、分析字幕指标、运行确定性 QA 并导出 JSON/CSV。
- 并行执行：多线程分块翻译，加速大字幕文件。
- 深色 / 浅色主题（Verdigris）：深浅模式即时切换。

## 安装与运行

### 要求
- Python 3.14 或更高
- [`uv`](https://docs.astral.sh/uv/)：本项目唯一的 Python 工具

### 从源码运行

```bash
# 克隆仓库
git clone https://github.com/marodriguezd/SRT4U-Subtitle-Processor.git
cd SRT4U-Subtitle-Processor

# 安装锁定依赖（从 uv.lock 创建 .venv）
uv sync

# 运行桌面应用
uv run python main.py

# 不打开 UI 直接处理
uv run python -m application.cli process input.srt --output output.srt --clean
```

### 可选 extra

```bash
uv sync --extra api            # 本地 REST API：srt4u serve（/api/v1，OpenAPI；默认 localhost，无 auth）
uv sync --extra dev            # pytest + ruff，供贡献者
```

> [!NOTE]
> 基础安装包含 GUI 与 CLI 栈（PyQt6）
> 以及分析、QA、翻译、历史与字幕输入 pipeline。
> 依赖在 `pyproject.toml` 中声明，并在 `uv.lock` 中以哈希锁定；不存在
> `requirements.txt`，也没有 pip 流程。`[api]` 与
> `[dev]` extra 增加 FastAPI 与开发工具。转写无需 extra：其 CrispASR 运行时是下载的伴随二进制。运行时
> 与模型不捆绑；首次使用时提前告知后下载，按版本与 SHA-256 固定（`SRT4U_COHERE_DIR` 可迁移缓存）。
> 烧录需要 FFmpeg；CI 构建捆绑 FFmpeg 可执行文件，源码安装需要在 `PATH` 或应用包中有
> 可用的 FFmpeg。

### 60 秒快速上手

```bash
uv run python -m application.cli analyze input.srt --json
uv run python -m application.cli qa input.srt --strict
uv run python -m application.cli process input.srt --clean --translate --target en
uv run python -m application.cli transcribe clip.mp4 --model cohere-transcribe-2-nano --language auto
uv run python -m application.cli pipeline clip.mp4 --translate --target en -o out.srt --stats-json
uv run python -m application.cli serve  # 文档见 http://127.0.0.1:8000/docs
```

架构（GUI/CLI/API → services → providers/SQLite/FFmpeg）与各领域指南：
[docs/manual.md](docs/manual.md)、[docs/cli.md](docs/cli.md)、[docs/api.md](docs/api.md)、
[docs/transcription.md](docs/transcription.md)、[docs/pipeline.md](docs/pipeline.md)、
[docs/database.md](docs/database.md)。

### 预编译二进制

当前版本为 **[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)**。GitHub Actions 为每个 `v*` 标签构建并附加以下资产：

| 资产 | 平台 | 架构 |
|---|---|---|
| [`SRT4U-Windows-x64.exe`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.exe) | Windows 10/11 | x86_64 |
| [`SRT4U-Windows-x64.msi`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.msi) | Windows 10/11 | x86_64 |
| [`SRT4U-Linux-x86_64.AppImage`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.AppImage) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.tar.gz`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.tar.gz) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.deb`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.deb) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.rpm`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.rpm) | Linux | x86_64 |
| [`SRT4U-macOS.dmg`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-macOS.dmg) | macOS（Apple Silicon） | **仅 arm64**；无法在 Intel Mac 启动 |
| [`sbom.cdx.json`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/sbom.cdx.json) | CycloneDX SBOM | — |
| [`checksums.txt`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/checksums.txt) | 上述资产的 SHA-256 校验和 | — |

CI 构建捆绑版本锁定的静态 FFmpeg 可执行文件，开箱即用支持烧录；平台运行时库要求仍然适用。
源码安装（上一节）需要在 `PATH` 有可用的 FFmpeg 方可烧录。

## Headless CLI

CLI 复用 `SubtitleService`，无需创建 Qt 应用即可清理、翻译、转换格式与批量处理目录。
`uv sync` 后运行 `uv run srt4u process`；checkout 下用 `uv run python -m application.cli process`。
支持 JSON 预设与 `--translate --source auto --target es --engine marian` 等选项。
示例、预设键与输出行为见 [docs/cli.md](docs/cli.md)。

## 分析与 QA

`analyze` 计算分组的内容、时间、质量与处理指标。`qa` 按可配置阈值报告确定性字幕问题。
两命令均支持 JSON；分析还可导出 CSV。指标定义、规则默认值与 CLI 导出示例见
[docs/analytics.md](docs/analytics.md)。

## 翻译提供方与指标

`TranslationService` 经 `ProviderRegistry` 分发到 `MarianProvider`，唯一的翻译提供方：本地 opus-mt 推理（请求的提供方保留于指标）。
错误归一化（`error_type`），重试 opt-in，回退显式、可配置、无环。
`translate_with_metrics()` 返回带 JSON 可序列化 `TranslationMetrics` 的 `TranslationResult`；
CLI 以 `--stats` 或 `--stats-json` 打印，`estimated_cost` 保持 `null`：不虚构资费。

`benchmark` 对版本化数据集跑多提供方 N 轮，导出 JSON/CSV 供离线分析
（`notebooks/benchmark_analysis.ipynb` + `analysis/benchmark_analysis.py`）。
执行记录于本地 SQLite 历史（`history` CLI、历史页、基准用 `--store`）：仅聚合指标：
从不存储文本、密钥或媒体。

深入阅读：[docs/providers.md](docs/providers.md)、[docs/benchmarking.md](docs/benchmarking.md)、
[docs/benchmark_analysis.md](docs/benchmark_analysis.md)、[docs/database.md](docs/database.md)、
[docs/api.md](docs/api.md)、[docs/transcription.md](docs/transcription.md) 与
[docs/pipeline.md](docs/pipeline.md)。

## 运行测试

测试套件覆盖解析、清理、跨格式转换、免费翻译、UI 流程、UI 布局回归
（6 语言 × 2 主题的截断文本检测）与对话框几何不变式：

```bash
uv run --extra dev pytest tests/ -m "not network"  # 无需网络、密钥或转写模型
uv run --extra dev pytest tests/ -m "not network" --cov=application --cov-report=term-missing  # 同套件带覆盖率（下限 62%，见 [tool.coverage.report]）
```

默认测试套件是确定性的：不需要网络、API 密钥、转写模型或媒体素材。可选集成套件（真实 Marian、真实 Cohere、真实媒体端到端）及其确切环境变量见 [docs/testing.md](docs/testing.md)。

## 开发者工具

### 截图画廊生成器

`tools/regenerate_screenshots.py` 重新生成 UI 评审用的离屏可视验证画廊：
主窗口页面（Home、Settings、About）× 6 种 UI 语言 × 深/浅主题，外加烧录对话框、
进度弹窗、主题化文件对话框（深/浅）与每语言消息框。

```bash
QT_QPA_PLATFORM=offscreen uv run python tools/regenerate_screenshots.py [--out DIR] [--langs en,es,...]
```

- 输出默认到 `/tmp/srt4u-shots`（6 种 UI 语言共 64 PNG）；目标目录旧 PNG 被覆盖。
- 无显示器时使用 Qt offscreen 平台，且 FFmpeg 烧录 worker 已被禁用，可 headless 安全运行。
- 打印每对话框的结果尺寸与声明最小尺寸作快速几何 sanity 检查（期望 `size == min`）。
- 该工具由 `tests/test_screenshot_tool.py` 烟雾测试防 bit-rot，每个 CI 测试任务都在子进程中运行它。

## 日志与排障

失败写入轮转日志文件（512 KB × 3）而非被吞掉：

| 平台 | 位置 |
|---|---|
| Windows | `%APPDATA%\SRT4U\srt4u.log` |
| macOS | `~/Library/Application Support/SRT4U/srt4u.log` |
| Linux | `~/.config/SRT4U/srt4u.log`（或 `$XDG_CONFIG_HOME/SRT4U/srt4u.log`） |

记录配置读写失败、按块翻译引擎错误、FFmpeg 检测/时长/尺寸问题、意外异常
（含 traceback）与最终退出码。Qt 自身消息也路由至此
（`qWarning`/`qCritical`/`qFatal`，debug 级还有 `qDebug`/`qInfo`），因此多媒体/codec
告警与平台插件诊断与应用自身条目并列。当失败用户可见时（设置未保存、翻译不完整、
设置文件不可读、未处理错误），应用显示指向该文件的对话框。

## 支持的格式

| 格式 | 扩展名 | 读 | 写 | 样式保留 |
|---|---|:---:|:---:|:---:|
| SubRip Subtitle | `.srt` | 是 | 是 | 是（HTML 标签） |
| Web Video Text Tracks | `.vtt` | 是 | 是 | 是（cue settings 与标签） |
| Advanced SubStation Alpha | `.ass` / `.ssa` | 是 | 是 | 是（样式与位置） |
| 纯文本对白 | `.txt` | 是 | 是 | 仅行 |

## 隐私

SRT4U 在本地运行：翻译与转写都在设备上运行，字幕文本从不离开本机。它们的运行时与模型在首次使用时下载。本地 SQLite 数据库中的执行历史仅保存聚合指标：不保存字幕文本、API 密钥或媒体文件。可选的 REST API 默认绑定 localhost 且无鉴权，请仅在回环地址或可信网络中使用。

## 许可证

SRT4U 是 GNU 通用公共许可证 v3.0 only 下的自由软件。全文见 [LICENSE](LICENSE)。
