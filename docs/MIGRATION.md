# 迁移到其他 Windows 11 电脑

发布包是免安装目录，不写注册表、不依赖系统 Python 和 FFmpeg。

## 发布包内容

```
Voice2JSON\
├─ Voice2JSON.exe
├─ Voice2JSON.exe.config   # 必须保留（.NET 加载 Python.Runtime 用）
├─ _internal\              # Python / WebView2 桥 / sherpa-onnx 运行时
├─ docs\  schema\
├─ README.md  USER_GUIDE.txt
```

## 安装包（推荐）

运行 `Voice2JSON-1.3.4-Setup.exe`，按当前用户安装到
`%LOCALAPPDATA%\Programs\Voice2JSON`，不需要管理员权限。卸载时保留
`%LOCALAPPDATA%\Voice2JSON` 下的模型与设置。

## 迁移步骤

1. 把整个 `Voice2JSON` 文件夹复制到目标电脑。
2. 双击 `Voice2JSON.exe`。
3. 首次使用会提示下载：
   - 模型约 540MB（hf-mirror → HuggingFace）
   - FFmpeg 约 37MB（清华 / 阿里云 / 中科大 / PyPI）
4. 下载完成后即可完全离线使用。

### 完全离线迁移

在已下载过的电脑上复制：

```
%LOCALAPPDATA%\Voice2JSON\models      → 目标电脑同一位置
%LOCALAPPDATA%\Voice2JSON\bin\ffmpeg.exe → 目标电脑同一位置
```

也可以把 `models` 与 `bin` 放到任意目录，用环境变量指定：

```bat
set VOICE2JSON_HOME=D:\Voice2JSONData
Voice2JSON.exe
```

此时应存在 `D:\Voice2JSONData\models` 和 `D:\Voice2JSONData\bin\ffmpeg.exe`。
若系统 PATH 里已有 FFmpeg，则无需复制 `bin`。

## 系统要求

- Windows 10/11 x64（推荐 Win11）
- Microsoft Edge WebView2 Runtime（Win11 自带；缺失时程序会提示下载链接）
- 内存 4GB+（8GB 更稳）
- 磁盘：程序约 88MB + 模型约 540MB + FFmpeg 约 100MB（下载包 37MB）

## 数据位置

| 内容 | 路径 |
|---|---|
| 程序 | 解压目录 |
| 模型 | `%LOCALAPPDATA%\Voice2JSON\models` |
| FFmpeg | `%LOCALAPPDATA%\Voice2JSON\bin\ffmpeg.exe` |
| 设置 | `%LOCALAPPDATA%\Voice2JSON\settings.json` |
| 默认输出 | 与源文件同目录（不可写时自动回退到 `%LOCALAPPDATA%\Voice2JSON\outputs`） |

卸载：删除程序目录与 `%LOCALAPPDATA%\Voice2JSON` 即可。

## 常见问题

**双击没反应 / 提示 WebView2 启动失败？**
确认已安装 WebView2 Runtime：
https://go.microsoft.com/fwlink/p/?LinkId=2124703
同时确认 `Voice2JSON.exe.config` 与 exe 在同一目录。

**下载模型/FFmpeg 很慢？**
程序会多源自动重试；也可设置系统代理（`HTTPS_PROXY`），或在一台网络好的电脑上下载后
按“完全离线迁移”复制。

**输出目录写不进去？**
默认输出到源文件所在目录，一般可写；如在只读目录，请在界面里改到其他目录。

**杀毒误报？**
PyInstaller 程序偶发误报；本程序不联网上传，仅首次下载模型/FFmpeg 时访问上述镜像。

## 重新打包

```bat
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[build]"
scripts\build_exe.bat
```
