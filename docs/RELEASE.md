# 发布说明 v1.3.4

## 构建信息

| 项 | 值 |
|---|---|
| 版本 | 1.3.4 |
| 构建时间 | 2026-11-30 23:00（Asia/Shanghai） |
| 平台 | Windows 11 x64 |
| 界面 | WebView2（pywebview 6 / pythonnet） |
| 引擎 | sherpa-onnx 2.0.1 + Paraformer-large |
| 打包 | PyInstaller 6.22.3，onedir |
| FFmpeg | 不内置，首次按需多源下载（约 37MB） |

## 安装包

- `Voice2JSON-1.3.4-Setup.exe`（NSIS，约 24MB）
- 按用户安装到 `%LOCALAPPDATA%\Programs\Voice2JSON`，无需管理员
- 创建开始菜单/桌面快捷方式，附卸载程序，卸载保留模型与设置

## 体积

| 路径 | 大小 |
|---|---|
| `dist\Voice2JSON\` | 约 88 MB |
| `dist\Voice2JSON-1.3.4-win64.zip` | 约 35 MB |
| 首次运行额外下载 | 模型约 540MB + FFmpeg 约 37MB |

## 1.3.4 修复

- 输出目录不可写（真实 `F:\Users\sound2` 只读目录）时，自动回退到可写目录，
  不再整批 `PermissionError`。
- 实测 6 个文件成功写入回退目录，其余因人工中止而取消。

## 验收记录

```bat
Voice2JSON.exe doctor
Voice2JSON.exe --selftest 测试.wav out.json
```

- 打包态 WebView2 窗口可启动，26 个 JS API 方法可用。
- 中文样本（5.61s）：2 段 31 字，识别 0.9s，批处理 5.3s（含模型加载）。
- 默认输出到源文件目录；JSON 写入成功。
- FFmpeg 多源下载在移除 PATH 后验证通过（101MB ffmpeg.exe 解出并 `-version` 正常）。
- 单元 + 集成测试：12 passed。

## 关键修复

`pythonnet` 在打包态需要 `Voice2JSON.exe.config`：

```xml
<runtime><loadFromRemoteSources enabled="true" /></runtime>
```

否则在“远程/云路径”下会报 `Failed to resolve Python.Runtime.Loader.Initialize`。
发布 zip 已包含该文件，必须与 exe 同目录。

## 校验

在 `dist` 目录执行：

```bat
certutil -hashfile Voice2JSON-1.3.4-win64.zip SHA256
```

哈希同时写入 `dist\SHA256SUMS.txt`（压缩包之外）。

## 已知限制

- 不含麦克风实时录音。
- 不做说话人分离（按需求）。
- 仅 CPU 推理；长录音建议 8GB 内存。
- 需要 Edge WebView2 Runtime（Win11 自带）。
