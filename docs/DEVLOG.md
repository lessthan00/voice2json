# 开发日志

> 约定：每完成一轮开发提交一次 git commit，并用轻量标签标记轮次（`round-1`、`round-2`…）。
> 时间均为 Asia/Shanghai（UTC+8）。本文件随每轮开发更新，记录决策、坑与验证结果。

## 2026-11-30 19:20 · 第 0 轮：立项与环境勘察

**目标**：本地中文语音转文字 → AI 友好 JSON，GUI 软件，可打包 exe，可迁移 Win11。

**环境实测**

| 项 | 结果 |
|---|---|
| CPU / GPU | GTX 1650 4GB（本方案不用 GPU） |
| Python | 3.14 全局；用 uv 建了 3.12.13 虚拟环境 |
| 依赖 | sherpa-onnx 2.0.1、PySide6 6.12、soundfile、numpy |
| FFmpeg | 8.1.1，已在 PATH |
| 网络 | HuggingFace 直连超时；hf-mirror 可用；GitHub 慢；系统代理 127.0.0.1:7897 |

**关键决策**

1. **不用 Whisper / GPU**：4GB 显存跑 large-v3 勉强，且 CUDA 依赖会让 exe 膨胀到数 GB、
   换机器容易崩。选 sherpa-onnx + Paraformer-large（ONNX/CPU），精度高、体积可控。
2. **不做说话人分离**：需求明确不需要；省掉 diarization 模型与不稳定因素。
3. **段落 = VAD 段**：用 Silero VAD 的自然停顿切段，时间戳直接取 VAD 段边界。
4. **模型不入库**：仓库只存清单，首次运行/安装时下载到 `models/`（开发态）或
   `%LOCALAPPDATA%\Voice2JSON`（打包态）。
5. **JSON 稳定 schema**：`voice2json.transcript` + `schema_version`，顶层键只增不改。

## 2026-11-30 19:35 · 第 1 轮：核心引擎 / JSON / CLI / 桌面界面

**完成内容**

- `download.py`：8 线程分块下载、镜像回退、`.part` 原子落盘、进度回调；只依赖标准库。
- `models.py`：Paraformer / SenseVoice / CT-Transformer 标点 / Silero VAD 清单与安装器；
  `hf-mirror.com` 优先，HuggingFace 回退，VAD 走 GitHub（可经 `gh-proxy`）。
- `audio.py`：FFmpeg 解码为 16k 单声道 WAV、ffprobe 时长、soundfile 读取、线性重采样兜底。
- `engine.py`：VAD 流式切句 → 逐段识别 → 逐段标点 → 秒级时间戳；支持取消、进度、CPU 线程数。
- `document.py`：生成稳定 JSON，导出 SRT / TXT，统计字数、耗时、实时率。
- `cli.py`：`transcribe` / `models list|download` / `doctor`。
- `gui/`：PySide6 界面（拖拽/文件夹添加、队列、进度、日志、JSON 预览、设置记忆、
  首次运行模型下载弹窗、完成后打开目录），主题与自绘复选图标。
- `tests/`：11 个单元测试 + 1 个端到端集成测试（真实 5.6s 中文样本）。

**踩坑**

- sherpa-onnx 2.0.1 的 `VoiceActivityDetector.accept_waveform()` **只接受 samples**，
  不接受 `(sample_rate, samples)`；最初按旧示例写导致 TypeError，已按 2.0.1 签名修正。
- 标点模型必须用 `OfflinePunctuationConfig().model.ct_transformer` 赋值，没有构造参数。
- 模型下载单线程只有 100–300KB/s；改为 8 线程分块后聚合 1–3MB/s，540MB 约 5 分钟。

**验证**

- `pytest`：11 passed。
- 集成：`tests/fixtures/zh.wav`（5.61s）→ 2 段 31 字，含正确标点，耗时 0.78s（RTF 0.139）。
- CLI 输出 JSON/SRT/TXT 三种格式，时间戳与文本一致。
- GUI 离屏截图验证布局；缺失模型时提示下载，模型就绪后提示变绿。

**产出提交**：`feat: 本地 ASR 引擎、AI 友好 JSON 与桌面界面`（标签 `round-1`）。

## 2026-11-30 19:47 · 第 2 轮：打包 exe 与发布目录

**完成内容**

- 精简运行时：只保留 PySide6-Essentials（卸载 Addons/WebEngine/PDF），Qt 从 657MB 降到约 160MB。
- `tools/fetch_ffmpeg.py`：并行分块下载 FFmpeg essentials（9.1，压缩包 119MB，只取 105MB 的 ffmpeg.exe），
  支持 gh-proxy / gyan 官方 / 系统代理多种来源。
- `packaging/entry_gui.py`：同一个 exe 三种入口——GUI、附加父控制台的 CLI、`--selftest` 无界面自检。
- `packaging/voice2json.spec`：单目录打包、收集 sherpa-onnx/onnxruntime/soundfile、内置 ffmpeg、图标与版本信息。
- `scripts/build_exe.ps1` / `.bat`：测试 → FFmpeg → PyInstaller → 附带文档 → 打 zip。
- 发布文档：`docs/MIGRATION.md`、`docs/USER_GUIDE.txt`（中文使用说明）。

**踩坑**

- `SPECPATH` 是 spec 文件所在目录，`ROOT` 写成 `parents[1]` 会多跳一级，导致找不到 `vendor/ffmpeg.exe`；
  改为 `.parent` 后正常。
- gh-proxy 分块下载在末尾卡死，zip 尾部全是 0（EOCD 缺失）。改用系统代理直连 GitHub Release +
  8 线程分块，速度约 5MB/s；`fetch_ffmpeg.py` 保留多源回退。
- Fusion 风格下未勾选复选框被 QSS 画成蓝色实心块；改为自绘 `check_on.png` / `check_off.png`。
- 设置卡片底部隐私提示与“开始转写”按钮重叠；去掉冗余提示（顶部已有“全程离线”徽标）。
- PowerShell 未声明 DPI 感知时 `GetWindowRect` 返回虚拟化尺寸，截图右侧被裁；加 `SetProcessDPIAware` 解决。

**验证**

- `Voice2JSON.exe --selftest 中文.m4a out.json`：退出码 0，2 段 31 字，耗时 1.16s（RTF 0.206）。
- `Voice2JSON.exe doctor`：模型、FFmpeg（内置）、sherpa 版本均正常。
- GUI exe 启动截图正常（125% 缩放下 1493×1072），队列/设置/日志齐全。
- 发布目录 264MB，其中内置 ffmpeg 105MB、Qt/onnxruntime 约 120MB。

**产出提交**：`build: 打包 Windows 发布版并内置 FFmpeg`（标签 `round-2`）。
