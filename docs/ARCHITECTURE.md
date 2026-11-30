# 架构说明

## 总览

```
┌─────────────┐   文件/文件夹    ┌──────────────────┐
│  PySide6 GUI │ ───────────────▶ │ TranscribeWorker │
│  (主线程)     │ ◀─── 进度/结果 ── │   (QThread)      │
└─────────────┘                  └────────┬─────────┘
                                          │
                                   ┌──────▼──────┐
                                   │ Transcriber │
                                   │  ┌────────┐ │
                                   │  │ VAD    │ │  Silero VAD：切句
                                   │  ├────────┤ │
                                   │  │ ASR    │ │  Paraformer / SenseVoice
                                   │  ├────────┤ │
                                   │  │ Punct  │ │  CT-Transformer
                                   │  └────────┘ │
                                   └──────┬──────┘
                                          │ 16k mono float32
                                   ┌──────▼──────┐
                                   │  FFmpeg     │  解码任意音视频
                                   └─────────────┘
```

## 模块职责

| 模块 | 职责 | 关键约束 |
|---|---|---|
| `audio.py` | 找 FFmpeg、解码 16k 单声道、时长探测、重采样 | 不依赖第三方音频库；WAV 可走 soundfile |
| `engine.py` | VAD 切句、逐段解码、标点、时间戳、取消 | CPU only；模型只加载一次，可复用 |
| `document.py` | JSON schema、SRT/TXT 渲染 | 顶层键稳定；时间单位为秒 |
| `models.py` | 模型清单、就绪校验、安装 | 模型不入库；按文件大小校验 |
| `download.py` | HTTP 多线程分块、镜像回退、进度 | 只用标准库；`.part` 原子替换 |
| `cli.py` | 命令行入口 | 退出码稳定，便于脚本调用 |
| `gui/` | 队列、设置、下载、预览 | 转写全部在 QThread，主线程不阻塞 |

## 数据流

1. 用户添加文件 → `probe_duration` 读取时长（ffprobe）。
2. 开始 → 检查模型；缺失则 `ModelStore.install()` 下载（VAD、标点、ASR）。
3. `Transcriber.load()` 构建 VAD / Recognizer / Punctuation，一次加载供整批复用。
4. 单个文件：
   - FFmpeg 转 16k 单声道临时 WAV；
   - 以 VAD `window_size`（512 样本）为步长喂入；
   - VAD 吐出语音段 → 立即识别 → 立即标点，避免长音频占用大量内存；
   - 时间戳 = 段起点 / 16000。
5. `build_document()` 汇总 JSON，`write_json()` 原子写盘；可选 TXT/SRT。
6. GUI 收到 `file_done` 更新行状态、总进度与 JSON 预览。

## 目录约定

| 场景 | 数据目录 |
|---|---|
| 源码运行 | 仓库根目录（`models/`、`outputs/`） |
| 打包运行 | `%LOCALAPPDATA%\Voice2JSON\models` |
| 覆盖 | `VOICE2JSON_HOME` 环境变量 |

只读资源（图标、ffmpeg）在打包后位于 `sys._MEIPASS`。

## 线程模型

- GUI 主线程只做界面；`TranscribeWorker(QThread)` 顺序处理队列。
- 取消通过 `threading.Event`，引擎在每段/每窗口检查；解码子进程无法中断，最多等待当前文件。
- 模型下载在 `DownloadWorker(QThread)` 中，下载器内部再开 8 个 HTTP 线程；
  进度通过 Qt 信号回到主线程。

## JSON 兼容策略

- `schema` 固定 `voice2json.transcript`；
- `schema_version` 目前 `1.0`；
- 只新增字段，不重命名/删除；确需破坏性修改时提升主版本；
- `segments` 永远存在（可能为空数组），`text` 永远为字符串。

## 已知取舍

- 不做说话人分离；
- 不做字级时间戳（Paraformer 的 token 时间对中文断句意义有限，段级更稳定）；
- 长静音会被 VAD 丢弃，因此 `text` 中不会有对应空白；
- 识别语言固定中文（SenseVoice 可选自动，但默认按中文场景优化）。
