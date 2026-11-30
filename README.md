# 语记 Voice2JSON

> 本地离线的中文语音转文字软件：把录音/视频转成 **结构清晰、AI 友好的 JSON**。
> 不联云、不上传、不做说话人分离；Windows 11 上双击即用，可打包成 exe 迁移到其他电脑。

![界面截图](docs/screens/home.png)

## 它解决什么问题

把一段会议录音、课程录像或访谈丢进来，得到一份机器和 AI 都好读的结果：

- **JSON 为主**：稳定的 `schema` / `segments` / `text` / `stats` 字段，带秒级时间戳，直接喂给大模型做摘要、检索、校对；
- **中文优先**：Paraformer-large 中文模型 + CT-Transformer 标点恢复，输出带标点的自然段落；
- **本地离线**：纯 CPU（onnxruntime），不需要显卡、不需要联网；模型只下载一次；
- **不做说话人分离**：按需求只输出连续文本，但用 VAD 的自然停顿切成便于阅读的段落；
- **可迁移**：PyInstaller 打包成免安装目录，复制到另一台 Win11 电脑即可运行。

## 功能

| 功能 | 说明 |
|---|---|
| 批量转写 | 拖拽文件/文件夹，队列依次处理 |
| 格式通吃 | mp3 / m4a / wav / flac / ogg / amr / mp4 / mov / mkv / webm…（FFmpeg 解码） |
| 中文标点 | 自动恢复逗号、句号、问号等 |
| 时间戳 | 每个段落给出 `start` / `end`（秒，保留两位小数） |
| 三种导出 | JSON（默认）/ TXT（带时间戳）/ SRT 字幕 |
| 图形界面 | 队列、进度、日志、JSON 预览、设置记忆 |
| 命令行 | `voice2json transcribe`，方便脚本与自动化 |
| 首次运行 | 自动下载模型（约 540MB，多镜像 + 多线程分块） |

## 快速开始（源码运行）

环境要求：Windows 10/11 x64、Python 3.10+、FFmpeg。

```bat
git clone <repo> voice2json
cd voice2json
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e .
.venv\Scripts\python.exe -m voice2json.gui.app
```

首次启动会自动提示下载模型；也可以手动：

```bat
.venv\Scripts\python.exe -m voice2json models download paraformer-zh
```

> 国内网络默认走 `hf-mirror.com`，并自动回退 HuggingFace；支持系统代理（`HTTPS_PROXY`）。
> 可用 `VOICE2JSON_HF_ENDPOINT` 指定镜像，用 `VOICE2JSON_HOME` 指定数据目录。

## 命令行

```bat
:: 单个文件，输出到同目录
voice2json transcribe 会议.m4a

:: 批量 + 指定目录 + 同时导出 txt/srt
voice2json transcribe D:\录音 -o D:\转写结果 -f json,txt,srt

:: 换更快的 SenseVoice 小模型
voice2json transcribe 长录音.mp4 -m sense-voice-small --threads 6

:: 环境自检
voice2json doctor
```

打包后的 exe 也支持同样的子命令（会自动附加到当前控制台）：

```bat
Voice2JSON.exe doctor
Voice2JSON.exe transcribe 会议.m4a -o 结果 -f json,txt
```

退出码：`0` 成功，`1` 部分失败，`2` 模型缺失，`130` 用户取消。

## JSON 输出

文件名与输入同名，例如 `会议.m4a` → `会议.json`。

```json
{
  "schema": "voice2json.transcript",
  "schema_version": "1.0",
  "created_at": "2026-11-30T19:33:48+08:00",
  "language": "zh",
  "text": "对我做了介绍啊，那么我想说的是呢。\n大家如果对我的研究感兴趣呢。",
  "segments": [
    { "id": 1, "start": 0.3, "end": 2.91, "text": "对我做了介绍啊，那么我想说的是呢。" },
    { "id": 2, "start": 3.27, "end": 4.99, "text": "大家如果对我的研究感兴趣呢。" }
  ],
  "source": {
    "file_name": "zh.wav",
    "path": "C:\\...\\zh.wav",
    "size_bytes": 179712,
    "modified_at": "2026-11-30T19:29:07+08:00",
    "duration_sec": 5.61
  },
  "generator": {
    "name": "Voice2JSON",
    "version": "1.0.0",
    "engine": "sherpa-onnx 2.0.1",
    "model": "paraformer-zh",
    "model_title": "Paraformer 中文大模型",
    "pipeline": { "vad": "silero_vad", "asr": "paraformer-zh", "punctuation": true, "diarization": false }
  },
  "stats": {
    "segment_count": 2,
    "character_count": 31,
    "duration_sec": 5.61,
    "processing_sec": 0.78,
    "realtime_factor": 0.139
  }
}
```

约定：

- 时间单位一律为**秒**（float），`start`/`end` 为该段语音在原始音频中的位置；
- `text` 为按段拼好的全文（`\n` 分段），适合直接给大模型；
- `segments[].id` 从 1 递增，便于引用；
- 顶层键只增不改；`schema_version` 在破坏性变更时递增。

可机读的 JSON Schema 在 [`schema/voice2json.schema.json`](schema/voice2json.schema.json)，
完整示例见 [`docs/examples/transcript.json`](docs/examples/transcript.json)。

## 模型与精度

| 模型 | 体积 | 特点 |
|---|---|---|
| `paraformer-zh`（默认） | 243MB | 阿里达摩院 Paraformer-large 中文 ONNX，中文 CER 低、速度快 |
| `sense-voice-small` | 234MB | 中英日韩粤，速度快 2-3 倍，中文略低于 Paraformer |

配套：Silero VAD（切句）+ CT-Transformer 中英标点模型（294MB）。
CPU 实测（i5-9300H / 4 线程）：5.6 秒音频约 0.8 秒转完；1 小时录音约 6-10 分钟。
不做说话人分离；如需区分说话人，可在 JSON 的 `segments` 上二次处理。

## 打包成 exe

```bat
.venv\Scripts\python.exe -m pip install pyinstaller
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```

产物在 `dist\Voice2JSON\`（约 264MB，已内置 105MB 的精简版 FFmpeg），
`Voice2JSON.exe` 同时是图形界面和 CLI 入口。整个目录可直接复制到其他 Win11 x64
电脑运行（首次运行仍需联网下载模型，或把 `models\` 一起复制过去）。

详见 [docs/MIGRATION.md](docs/MIGRATION.md)。

## 目录结构

```
voice2json/
├─ src/voice2json/         # 应用源码
│  ├─ engine.py            # VAD + ASR + 标点
│  ├─ document.py          # JSON / SRT / TXT
│  ├─ models.py            # 模型清单与下载
│  ├─ download.py          # 多线程分块下载
│  ├─ audio.py             # FFmpeg 解码
│  ├─ cli.py               # 命令行
│  └─ gui/                 # PySide6 界面
├─ scripts/build_exe.ps1   # 打包脚本
├─ tools/                  # 开发辅助脚本
├─ tests/                  # 单元 + 集成测试
├─ docs/                   # 开发日志、架构、迁移说明
└─ models/                 # 本地模型（不入库）
```

## 开发

```bat
.venv\Scripts\python.exe -m pytest            :: 单元测试
.venv\Scripts\python.exe -m pytest -m integration   :: 端到端（需模型）
```

开发过程按轮次记录在 [docs/DEVLOG.md](docs/DEVLOG.md)，每轮一个 git commit。
架构说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 隐私

音频与识别结果全部留在本机；除首次下载模型外不产生任何网络请求。
模型下载来源为 sherpa-onnx 官方发布的 HuggingFace 仓库（默认经 hf-mirror 镜像）。

## License

MIT
