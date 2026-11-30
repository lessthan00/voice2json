# 语记 Voice2JSON

> 本地离线的中文语音转文字软件：WebView2 界面，把录音/视频转成 **AI 友好的 JSON**。
> 不联云、不上传、不做说话人分离；Windows 11 双击即用，可打包迁移。

![界面截图](docs/screens/home.png)

## 特性

- **本地离线**：sherpa-onnx + Paraformer-large，纯 CPU，不依赖显卡/CUDA。
- **WebView2 界面**：HTML/CSS/JS，现代轻量；安装包仅 **约 88MB（zip 35MB）**。
- **AI 友好 JSON**：稳定的 `schema` / `text` / `segments` / `stats`，段落带秒级时间戳。
- **中文标点**：Silero VAD 切句 + CT-Transformer 标点恢复。
- **按需下载**：模型（约 540MB）与 FFmpeg（约 37MB）首次使用时下载，支持国内/海外多源。
- **批量/拖拽**：mp3、m4a、wav、flac、mp4、mov 等；**自动按音频时长从短到长处理**；可同时导出 JSON/TXT/SRT。
- **可迁移**：PyInstaller 免安装目录，复制到另一台 Win11 即可运行。

## 快速开始

### 安装包（推荐）

双击 `Voice2JSON-1.3.4-Setup.exe`：

- 按当前用户安装，**不需要管理员权限**，默认目录 `%LOCALAPPDATA%\Programs\Voice2JSON`
- 自动创建开始菜单/桌面快捷方式，带卸载程序
- 卸载时保留模型、设置和下载缓存（`%LOCALAPPDATA%\Voice2JSON`）
- 若双击无反应，先把 Setup.exe 复制到桌面或下载目录再运行（避免受管/沙箱目录限制）

### 绿色 zip 包

1. 解压 `Voice2JSON-1.3.4-win64.zip`，双击 `Voice2JSON.exe`。
2. 首次使用会提示下载模型（约 540MB）和 FFmpeg（约 37MB），点“开始下载”等待完成。
3. 把音视频拖进窗口 → 选输出格式 → 开始转写。
   若源目录不可写，程序会自动改存到 `%LOCALAPPDATA%\Voice2JSON\outputs` 并提示。
4. 完成后点文件右侧的 ↗ 查看 JSON，或直接打开输出目录。

系统要求：Windows 10/11 x64、Microsoft Edge WebView2 Runtime（Win11 自带）。
程序首次运行会写 `%LOCALAPPDATA%\Voice2JSON`（模型、设置、下载缓存）。

### 源码运行

```bat
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e .
.venv\Scripts\python.exe -m voice2json.webui.app
```

## 命令行

```bat
voice2json transcribe 会议.m4a
voice2json transcribe D:\录音 -o D:\结果 -f json,txt,srt
voice2json doctor
```

打包后的 exe 同样支持（自动附加控制台）：

```bat
Voice2JSON.exe doctor
Voice2JSON.exe transcribe 会议.m4a -o 结果
```

退出码：`0` 成功，`1` 部分失败，`2` 模型缺失，`130` 取消。

## JSON 输出

默认与源文件同目录（可在界面里改）；文件名与输入同名。

```json
{
  "schema": "voice2json.transcript",
  "schema_version": "1.0",
  "created_at": "2026-11-30T21:14:19+08:00",
  "language": "zh",
  "text": "对我做了介绍啊，那么我想说的是呢。\n大家如果对我的研究感兴趣呢。",
  "segments": [
    { "id": 1, "start": 0.3, "end": 2.91, "text": "对我做了介绍啊，那么我想说的是呢。" },
    { "id": 2, "start": 3.27, "end": 4.99, "text": "大家如果对我的研究感兴趣呢。" }
  ],
  "source": { "file_name": "zh.wav", "duration_sec": 5.61, "...": "..." },
  "generator": { "engine": "sherpa-onnx 2.0.1", "model": "paraformer-zh", "...": "..." },
  "stats": { "segment_count": 2, "character_count": 31, "duration_sec": 5.61,
             "processing_sec": 0.9, "realtime_factor": 0.16 }
}
```

- 时间单位统一为秒（float），`segments` 按 VAD 自然停顿切分。
- `text` 是按段拼接的全文，适合直接喂给大模型。
- 顶层字段只增不改；机读 Schema：[schema/voice2json.schema.json](schema/voice2json.schema.json)，
  完整示例：[docs/examples/transcript.json](docs/examples/transcript.json)。

## 下载源（国内 + 海外）

| 内容 | 顺序 |
|---|---|
| FFmpeg | 清华 PyPI → 阿里云 PyPI → 中科大 PyPI → PyPI 官方 → 固定 URL 兜底 |
| 模型 | hf-mirror.com（国内） → huggingface.co（海外） |

FFmpeg 通过 `imageio-ffmpeg` 轮子获取（单文件 exe），不依赖 GitHub。
下载支持 8 线程分块、失败自动切换下一个源。也可设置系统代理（`HTTPS_PROXY`）。

## 模型

| 模型 | 体积 | 特点 |
|---|---|---|
| `paraformer-zh`（默认） | 243MB | 中文精度高、速度快 |
| `sense-voice-small` | 234MB | 中英日韩粤，速度更快 |

配套 Silero VAD + 中英标点模型（约 294MB），合计首次下载约 540MB。

## 打包

```bat
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```

产物：`dist\Voice2JSON\`（约 88MB）、`dist\Voice2JSON-1.3.4-win64.zip`（约 35MB）、
`dist\Voice2JSON-1.3.4-Setup.exe`（约 24MB）。

安装包用 NSIS 生成：`scripts\build_installer.bat`（需先运行 `build_exe`）。
发布包内**不含** FFmpeg 和模型，首次使用按需下载；也可离线复制（见迁移文档）。

`packaging\Voice2JSON.exe.config` 会随包发布，用于允许 .NET 从云端/受保护路径加载
`Python.Runtime.dll`（WebView2 桥接依赖），请勿删除。

## 目录结构

```
voice2json/
├─ src/voice2json/
│  ├─ engine.py          # VAD + ASR + 标点
│  ├─ document.py        # JSON / SRT / TXT
│  ├─ models.py          # 模型清单与下载
│  ├─ ffmpeg_setup.py    # FFmpeg 多源按需下载
│  ├─ download.py        # 分块下载
│  ├─ cli.py
│  └─ webui/             # WebView2 界面（pywebview + HTML/CSS/JS）
├─ packaging/            # entry / spec / exe.config / 版本信息
├─ scripts/build_exe.ps1
├─ tests/
├─ docs/                 # 开发日志、架构、迁移、发布说明
└─ models/               # 本地模型（不入库）
```

## 开发

```bat
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m pytest -m integration
```

开发过程见 [docs/DEVLOG.md](docs/DEVLOG.md)，架构见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 输出目录说明

默认写回源文件所在目录。若该目录只读（例如只读共享盘、受控目录），程序会先探测，
自动回退到 `%LOCALAPPDATA%\Voice2JSON\outputs` 或临时目录，并在日志/提示中显示实际路径，
不会让整批转写失败。也可以在界面里手动选择一个可写目录。

## 已知限制

- 只做文件转写，不含麦克风实时录音。
- 按需求不做说话人分离。
- 仅 CPU 推理；长录音建议 8GB 内存以上。
- 需要 WebView2 Runtime（Win11 自带；Win10 可安装 Evergreen Runtime）。

## License

MIT
