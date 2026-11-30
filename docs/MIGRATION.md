# 迁移到其他 Windows 11 电脑

发布包是“免安装目录”，不写注册表、不依赖系统 Python。

## 发布包内容

```
Voice2JSON\
├─ Voice2JSON.exe          # 主程序（图形界面）
├─ ffmpeg.exe              # 内置解码器
├─ assets\                 # 图标
├─ _internal\              # Python / Qt / sherpa-onnx 运行时
├─ README.md
├─ LICENSE
└─ MIGRATION.md
```

## 迁移步骤

1. 把整个 `Voice2JSON` 文件夹复制到目标电脑（U 盘 / 局域网共享 / 压缩包均可）。
2. 双击 `Voice2JSON.exe`。
3. 首次运行会提示下载模型（约 540MB），选择“是”即可；下载完成后可完全离线使用。

### 离线迁移（不联网）

在已下载过模型的电脑上找到：

```
%LOCALAPPDATA%\Voice2JSON\models
```

把整个 `models` 文件夹复制到目标电脑的同一位置（`%LOCALAPPDATA%\Voice2JSON\models`），
再启动程序即可，不会触发下载。

也可以把模型放到任意目录，用环境变量指定：

```bat
set VOICE2JSON_HOME=D:\Voice2JSONData
Voice2JSON.exe
```

此时模型应位于 `D:\Voice2JSONData\models`。

## 系统要求

- Windows 10/11 x64（推荐 Win11）
- 内存 4GB 以上（8GB 更稳）
- 磁盘：程序约 300MB + 模型约 540MB
- 无需显卡；CPU 4 线程即可实时转写

## 数据位置

| 内容 | 路径 |
|---|---|
| 程序 | 你解压/复制的目录 |
| 模型 | `%LOCALAPPDATA%\Voice2JSON\models` |
| 默认输出 | 桌面\Voice2JSON 转写结果 |
| 设置 | 注册表 `HKCU\Software\Voice2JSON\Voice2JSON`（仅界面偏好） |

卸载：删除程序目录与 `%LOCALAPPDATA%\Voice2JSON` 即可。

## 常见问题

**杀毒软件误报？**
PyInstaller 打包的程序偶尔被误报。可把程序目录加入白名单；本程序不联网上传，
只在首次下载模型时访问 hf-mirror.com / huggingface.co。

**下载模型很慢？**
程序默认走 hf-mirror 并启用 8 线程分块。若仍慢，可设置系统代理（程序会读取
`HTTPS_PROXY`），或在一台网络好的电脑上下载后按“离线迁移”复制。

**提示缺少 ffmpeg？**
发布包已内置 `ffmpeg.exe`。若被误删，可重新复制，或安装 FFmpeg 并加入 PATH。

**换电脑后识别语言/模型不一致？**
模型选择保存在界面设置里，默认 Paraformer；可在右侧下拉框切换 SenseVoice（需另下载）。

## 从源码重新打包

```bat
:: 需要 Python 3.12 + uv
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[build]"
scripts\build_exe.bat
```

产物：`dist\Voice2JSON\` 与 `dist\Voice2JSON-1.0.0-win64.zip`。
构建脚本会自动下载精简版 FFmpeg（约 119MB 压缩包，只保留 ffmpeg.exe）。
