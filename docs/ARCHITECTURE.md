# 架构说明

## 总览

```
┌────────────────────┐   js_api / poll   ┌──────────────────┐
│ WebView2 (HTML/JS) │ ◀───────────────▶ │   WebAPI         │
│  pywebview 窗口     │                   │  （后台线程）     │
└────────────────────┘                   └────────┬─────────┘
                                                  │
                                           ┌──────▼──────┐
                                           │ Transcriber │
                                           │ VAD → ASR → 标点 │
                                           └──────┬──────┘
                                                  │ 16k mono
                                           ┌──────▼──────┐
                                           │ FFmpeg（按需）│
                                           └─────────────┘
```

## 模块

| 模块 | 职责 |
|---|---|
| `audio.py` | 定位 FFmpeg（env → app_home/bin → 内置 → PATH）、解码、探测时长 |
| `ffmpeg_setup.py` | 从清华/阿里/中科大/PyPI 解析并下载 imageio-ffmpeg 轮子，解出 ffmpeg.exe |
| `engine.py` | VAD 切句、逐段识别、标点、时间戳、取消 |
| `document.py` | JSON schema、SRT/TXT |
| `models.py` | 模型清单、就绪校验、下载 |
| `download.py` | 8 线程分块、镜像回退、进度 |
| `webui/api.py` | 暴露给 JS 的方法；事件队列；转写/下载线程 |
| `webui/app.py` | pywebview 窗口、图标、错误提示 |
| `cli.py` | 命令行 |

## WebView2 桥

- `js_api=WebAPI()` 暴露 `bootstrap / pick_files / add_paths / start / cancel / poll ...`。
- 后台线程只把事件写入 `queue.Queue`；JS 每 180ms 调 `poll()` 取事件并更新 UI。
- 拖拽：pywebview DOM 的 `drop` 事件回调里从 `pywebviewFullPath` 取完整路径。
- **重要**：`WebAPI` 的 `self._window` / `self._store` 均为私有并标记 `_serializable=False`，
  防止 pywebview 递归序列化 .NET 对象导致死锁。

## .NET / pythonnet 注意事项

`Python.Runtime.dll` 通过 `pythonnet` + `clr_loader` 加载。当程序位于被 .NET 判定为
“远程来源”的路径（例如某些同步/云目录）时，会报：

```
Failed to resolve Python.Runtime.Loader.Initialize ...
```

发布包根目录的 `Voice2JSON.exe.config` 已启用：

```xml
<runtime><loadFromRemoteSources enabled="true" /></runtime>
```

这个文件必须与 exe 一起分发，不能删除。

## 数据流

1. 添加文件 → ffprobe/ffmpeg 读时长。
2. 开始 → 检查 FFmpeg 与模型，缺失则下载；输出目录为空表示“与源文件同目录”。
3. 逐文件：FFmpeg 转 16k WAV → VAD 切段 → 识别 → 标点 → 写 JSON/TXT/SRT。
4. 事件回传 UI（进度、完成、失败、批处理汇总）。

## 目录约定

| 场景 | 数据目录 |
|---|---|
| 源码运行 | 仓库根目录 |
| 打包运行 | `%LOCALAPPDATA%\Voice2JSON` |
| 覆盖 | `VOICE2JSON_HOME` |

## 取舍

- 不做说话人分离；
- 段级时间戳（VAD 边界），不做字级；
- 纯 CPU；
- 模型与 FFmpeg 不入包，首次按需下载以控制安装体积。
