# 开发日志

> 约定：每完成一轮开发提交一次 git commit，并用轻量标签标记轮次（`round-1`、`round-2`…）。
> 时间均为 Asia/Shanghai（UTC+8）。本文件随每轮开发更新，记录决策、坑与验证结果。

| 轮次 | 时间 | 标签 | 主题 |
|---|---|---|---|
| 0 | 2026-11-30 19:20 | — | 立项与环境勘察 |
| 1 | 2026-11-30 19:35 | `round-1` | 核心引擎 / JSON / CLI / 桌面界面 |
| 2 | 2026-11-30 19:47 | `round-2` | 打包 exe / 发布目录 |
| 3 | 2026-11-30 19:55 | `round-3` | JSON Schema / 示例 / 发布校验 |
| 4 | 2026-11-30 21:15 | `round-4` | WebView2 界面 / FFmpeg 按需下载 |
| 5 | 2026-11-30 21:45 | `round-5` | 修复只读输出目录导致整批失败 |
| 6 | 2026-11-30 21:50 | `round-6` | 回退目录可见、可打开、可持久化 |
| 7 | 2026-11-30 21:55 | `round-7` | 批量按音频时长从短到长 |
| 8 | 2026-11-30 23:00 | `round-8` | NSIS Setup.exe 安装包 |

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

**产出提交**：`build: 打包 Windows 发布版，内置 FFmpeg 与 CLI 入口`（标签 `round-2`）。

## 2026-11-30 19:55 · 第 3 轮：JSON Schema / 示例 / 发布校验

**完成内容**

- 新增 `schema/voice2json.schema.json`（JSON Schema 2020-12），外部程序可按 schema 校验输出。
- 新增 `docs/examples/transcript.json`（真实运行结果整理），方便 AI/开发者对照字段。
- 发布包内附 `docs/`（架构、迁移、开发日志、截图、示例）与 `schema/`；根目录保留使用说明。
- 发布 zip 改为 Python 生成，带 UTF-8 文件名标志，解决中文文件名在解压工具里乱码的问题。
- 新增 `docs/RELEASE.md` 记录构建信息与验收命令。

**验证**

- 12 项 pytest 全部通过（含真实音频端到端）。
- 打包 exe 分别对 wav / m4a / mp4 执行 `--selftest`，均退出 0 且生成 2 段 31 字。
- `Voice2JSON.exe doctor` 在打包态正常识别内置 FFmpeg 与模型。
- 发布 zip 约 98MB，目录 263MB；GUI 在 125% 缩放下布局正常。

**已知限制**

- 只做文件转写，不含麦克风实时录音（可作为下一轮）。
- 按需求不做说话人分离。
- 仅 CPU 推理；4GB 内存机器建议关闭其他程序。

**产出提交**：`docs: 补充 JSON Schema、示例与发布校验`（标签 `round-3`）。


## 2026-11-30 21:15 · 第 4 轮：WebView2 界面 + FFmpeg 按需下载

**目标**：继续压缩安装包体积（上一版 zip 99MB）。

**方案**

- 界面从 Qt 换成 **WebView2（pywebview + HTML/CSS/JS）**，去掉 74MB 的 PySide6。
- **不内置 FFmpeg**：首次使用时从清华/阿里云/中科大/PyPI 四个源下载 imageio-ffmpeg
  轮子（约 37MB），解出单文件 ffmpeg.exe。
- 模型仍走 hf-mirror + HuggingFace 双源。
- 默认输出改为“与源文件同目录”，更直观，也避开受控文件夹写权限问题。

**踩坑与解决**

1. pywebview 的 `js_api` 会递归序列化对象的公开属性，`self.window` 深入 .NET 对象导致
   窗口卡死。解决：内部属性改私有，并对 window/store 设置 `_serializable = False`。
2. PyInstaller 冻结后 `pythonnet` 报
   `Failed to resolve Python.Runtime.Loader.Initialize`。
   根因不是 pythonnet，而是程序位于 `Desktop\DSH` 时 .NET 将程序集判定为“远程来源”
   （0x80131515）。解决：发布包附带 `Voice2JSON.exe.config`，启用
   `loadFromRemoteSources`。
3. 中文文件名在 zip 中乱码：改用 Python `zipfile` 写 UTF-8 文件名标志。

**验证**

- 打包体积：目录 88MB、zip 35MB（较 Qt 版 263MB/99MB 显著下降）。
- 打包态 WebView2 启动、26 个 API 可调用、拖拽就绪。
- 中文样本 5.61s → 2 段 31 字，识别 0.9s。
- 移除 PATH 中的 ffmpeg 后，多源下载成功并解出 101MB 的 `ffmpeg.exe`。
- 12 项测试通过。

**产出提交**：`feat(webui): WebView2 界面与 FFmpeg 按需下载`（标签 `round-4`）。


## 2026-11-30 21:45 · 第 5 轮：只读输出目录自动回退（1.3.1）

**现象**：真实数据在 `F:\Users\sound2`，转写全部失败：

```
PermissionError: [Errno 13] Permission denied:
'F:\Users\sound2\xxx.json.tmp'
```

**原因**：默认“与源文件同目录”，但该目录只读/无写权限。错误发生在写 `.json.tmp` 时，
与识别模型无关。

**修复**

- `paths.pick_output_dir()`：对目标目录做真实写入探测（建目录 + 写探针文件）。
- 不可写时按顺序回退：目标目录 → `%LOCALAPPDATA%\Voice2JSON\outputs` → `%TEMP%\Voice2JSON\outputs`。
- 每个文件写之前都重新选择目标目录，避免整批失败。
- 界面日志 + toast 提示实际保存位置；`open_output` 打开最后一次实际目录。
- CLI 同步处理。

**验证**

- 单元测试新增可写探测与回退（14 passed）。
- 真实只读 `F:\Users\sound2`：6 个文件成功写入回退目录，0 个 PermissionError；
  其余文件因人工中止批处理而取消。

**产出提交**：`fix(output): 只读目录自动回退，避免整批失败`（标签 `round-5`）。


## 2026-11-30 21:50 · 第 6 轮：让输出路径“看得见”（1.3.2）

**反馈**：日志说已改存到 output，但界面仍显示“与源文件同目录”，找不到文件。

**修复**

- 回退发生时，把实际目录写回设置并持久化；
- 通过 `output_dir_changed` 事件立即更新界面“输出目录”输入框；
- 批处理结束日志追加“结果目录：…”，可直接看到/复制；
- 输出目录右侧新增“打开输出目录”按钮（↗）；
- `open_output` 优先打开最后一次实际写入目录。

**验证**：14 项测试通过；界面事件可更新路径（真实长音频测试被人工中止）。


## 2026-11-30 21:55 · 第 7 轮：批量按“短的先跑”（1.3.3）

**反馈**：多个文件应当短音频先跑，避免长录音占住队列。

**实现**

- 添加文件后立即按时长升序重排（未知时长排最后）；
- 开始转写前再排一次，保证界面顺序与实际处理顺序一致；
- 日志提示“已按音频时长从短到长排序”；
- CLI 同样按 `probe_duration` 升序处理；
- 新增排序单元测试（15 passed）。

**验证**：6 秒的 `zh.wav` 与 1 小时 40 分 mp3 同时加入，界面与实际队列均为 `zh.wav` 在前。


## 2026-11-30 23:00 · 第 8 轮：Windows 安装包（1.3.4）

**反馈**：zip 对普通用户不友好，希望双击安装。

**实现**

- NSIS 3.12 安装包：`Voice2JSON-1.3.4-Setup.exe`（约 24MB）。
- 按当前用户安装到 `%LOCALAPPDATA%\Programs\Voice2JSON`，`asInvoker`，不需要管理员。
- 开始菜单 + 可选桌面快捷方式；卸载程序；卸载保留 `%LOCALAPPDATA%\Voice2JSON` 的模型/设置。
- 安装目录写入探测写在 `onVerifyInstDir`（后被移除，见下）。
- 修复 `models` 为 junction 时 `Path.mkdir(exist_ok=True)` 抛 FileExistsError。

**验证**

- 从桌面运行 Setup `/S`：退出 0，文件与快捷方式正确。
- 安装后 `Voice2JSON.exe` 版本 1.3.4，`--selftest` 通过（junction 修复后）。
- 卸载：程序目录删除，`%LOCALAPPDATA%\Voice2JSON\models` 保留。
- 注意：在 `Desktop\DSH\_voice2json` 项目目录内直接运行 Setup 会被当前开发沙箱拦截（exit 2）；
  复制到桌面/下载目录运行正常，普通用户场景不受影响。


## 2026-12-01 00:15 · 第 8-9 轮：实时本地语音转写、全局热键输入与声学对话分人（2.1.0）

**完成内容**

- `live_audio.py`：基于 `PyAudioWPatch` 实现 Windows 麦克风、系统内录（WASAPI Loopback，含静音间隙零样本补偿防卡滞）及双向混录采集，统一输出 16kHz 单声道流。
- `live_session.py`：双轨流式草稿实时预览（每 ~0.35s 刷新）+ Silero VAD 自然停顿断句 + CT-Transformer 中文标点精修；支持录音过程中无感原地改字、拆分、向上合并、全文查找替换及一键导出 WAV + JSON/TXT/SRT。
- `win32_input.py` + `overlay.html`：原生 Win32 `RegisterHotKey` 全局快捷键（默认 `Alt+Q`），记忆原焦点窗口句柄，支持置顶悬浮框实时预览修改后按 `Enter` 直接 Unicode 注入上屏。
- `speaker.py`：纯 NumPy 提取有声帧基频 $F_0$（自相关）、频谱质心、梅尔倒谱共振峰与语速节律，结合停顿轮换规律自动初筛 `A/B/C/D` 对话主体；前端支持段前优先推荐已填人名、`Shift` 连续多选批量指派同一人及 `A/B/C/D` 全局替换为真实人名（后续同声纹自动套用）。


## 2026-12-01 16:10 · 第 10 轮：多 ONNX 模型切换（2.2.0）

**完成内容**

- `models.py`：模型清单扩到 7 个 —— 在役 `paraformer-zh` 之外新增 `paraformer-zh-2025`、`paraformer-zh-small`（82MB）、`paraformer-trilingual`（中/粤/英）、`paraformer-streaming`（流式）、`funasr-nano`（Fun-ASR-Nano-2512，Qwen3-0.6B LLM 后端，实验性）；`ModelSpec` 增加 `language` 字段。
- `engine.py`：`kind` 分派支持 `OnlineRecognizer`（流式 paraformer，解码时尾部补静音）与 `from_funasr_nano`；LLM 后端按 ≤30s 合并成块、块首尾补 0.5s 静音、`max_new_tokens=128`，修掉短音频复读幻觉；nano 不再叠加 CT-Transformer 标点（自带标点，否则出现「，，」「，。」）。
- 修复 `sense-voice-small` 长期不可用：原清单仓库名 `...-int8-2024-07-17` 在 HF 上不存在（401），改用 `...-int8-2025-09-09` 并写死真实字节数。
- `tools/model_matrix.py`：逐模型「下载 → 加载 → 转写 → 报告耗时/RTF/文本」自检脚本。
- 版本号收敛到 `pyproject.toml` 单一来源：`build_exe.ps1` 自动生成 `version_info.txt`、命名 zip，`build_installer.ps1` 通过 `/DAPP_VERSION` 传参，安装包与 exe 文件属性不再手写漂移。

**自检结果（5.61s 中文样本，4 线程）**

- Paraformer 五款 + SenseVoice：全部识别正确，RTF 0.05–0.18，加载 2.7–4.8s。
- Fun-ASR-Nano：RTF 0.57（5.6s 音频 3.2s），短句偶有漏字，长音频更稳；已在界面标注「实验」。
