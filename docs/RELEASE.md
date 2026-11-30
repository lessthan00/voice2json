# 发布说明 v1.0.0

## 构建信息

| 项 | 值 |
|---|---|
| 版本 | 1.0.0 |
| 构建时间 | 2026-11-30 19:50（Asia/Shanghai） |
| 平台 | Windows 11 x64 |
| Python | 3.12.13 |
| PySide6 | 6.12.0（Essentials） |
| sherpa-onnx | 2.0.1 |
| FFmpeg | 9.1 essentials（内置 ffmpeg.exe，105MB） |
| 打包方式 | PyInstaller 6.22.3，onedir |

## 产物

| 路径 | 大小 | 说明 |
|---|---|---|
| `dist\Voice2JSON\` | 263 MB | 免安装目录，可直接复制运行 |
| `dist\Voice2JSON-1.0.0-win64.zip` | 98 MB | 压缩包，UTF-8 文件名 |

## 验收记录

```bat
:: 1. 环境与模型
Voice2JSON.exe doctor

:: 2. 引擎自检（打包态，含内置 ffmpeg / onnxruntime）
Voice2JSON.exe --selftest 测试.wav 输出.json

:: 3. 三种容器格式
Voice2JSON.exe --selftest 测试.wav  out1.json
Voice2JSON.exe --selftest 测试.m4a  out2.json
Voice2JSON.exe --selftest 测试.mp4  out3.json
```

- 单元 + 集成测试：12 passed。
- 5.6 秒中文样本：2 段、31 字，处理 0.8–1.2 秒（RTF ≈ 0.15–0.21）。
- GUI 在 125% 缩放（1493×1072）下布局完整；exe 版本信息为 1.0.0.0。

## 校验下载

在 `dist` 目录执行：

```bat
certutil -hashfile Voice2JSON-1.0.0-win64.zip SHA256
```

哈希值同时保存在 `dist\SHA256SUMS.txt`（压缩包之外）。

## 已知限制

- 不含麦克风实时录音；只处理已有音频/视频文件。
- 不做说话人分离（按需求）。
- 仅 CPU 推理，不依赖 CUDA；长录音建议 8GB 内存以上。
