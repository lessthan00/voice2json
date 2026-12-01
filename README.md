# 语记 Voice2JSON 2.0

> 本地离线的中文实时语音转文字 + 全局快捷键语音输入 + 音视频文件批量转写软件。
> WebView2 现代界面，全程本地 CPU 推理（sherpa-onnx + Paraformer-large），不联云、不上传隐私数据，支持**边录边改交互精修**并导出 **AI 友好的标准 JSON / TXT / SRT / WAV**。

## 2.0 核心升级特性

1. **🎙️ 窗口内实时语音转写（麦克风 / 电脑系统内录 / 双向混录）**
   - **三种采集源自由切换**：
     - `🎤 麦克风`：直接口述速记、接待纪要、思路整理。
     - `🔊 电脑系统内录（WASAPI Loopback）`：无需安装虚拟声卡，直接抓取电脑正在播放的线上会议、网课、视频声音并实时转成中文。
     - `🎧 麦克风 + 系统内录双录`：同时录制自己说话与对方播放声音，适合线上开庭/远程会议双向纪要。
   - **流式实时显示 + 自动断句标点**：说话过程中每 ~0.35 秒实时刷新流式识别草稿，自然停顿自动由 Silero VAD 切句并经 CT-Transformer 补全中文标点，也可随时点「↵ 立即断句」。
2. **✏️ 实时可修改交互（边录边改不丢焦点）**
   - 录音仍在继续时，已落定的任意句子均可**直接点击原地修改文字、按光标位置拆分段落、向上合并段落、插入备注段或删除口误**，增量 DOM 机制确保中文输入法拼音候选与光标绝不被新识别出的句子打断。
   - 支持**「分段交互校对」⇄「全文自由编辑」**双视图切换，内置**全文查找替换**与**个人专属术语/同音字自动纠错词表**（如 `建工合同=建设工程施工合同`）。
   - 一键复制全文，或一键保存原始 16kHz `.wav` 录音 + 标准 `.json` / `.txt` / `.srt`。
3. **⌨️ 全局快捷键随处语音输入（悬浮预览可改后上屏）**
   - 默认热键 `Alt+Q`（支持自定义录制或切换 `F8`、`Alt+Space`、`Ctrl+Shift+Space` 等）。
   - 在 Word、WPS、微信、浏览器等任意窗口按下热键即刻开始录音并弹出置顶悬浮窗：
     - **预览可改后上屏模式（默认）**：实时看到转写文字，再按热键停止录音后可直接在悬浮框修改错别字（或点「继续补录」），按 `Enter` 立即精准输入到原窗口光标处（`Esc` 取消）。
     - **极速直输模式**：说完再按热键直接上屏输入。
4. **📁 音视频文件批量转写（完整保留 + 结果可视化精修）**
   - 支持拖拽 mp3、m4a、wav、flac、mp4、mov 等文件或文件夹，自动按时长从短到长排队转写，只读目录自动回退保护；转写完成后点击 `↗` 可直接在界面精修段落并同步回写 JSON/TXT/SRT。

## 快速开始

1. 双击运行 `D:\自动化\Voice2JSON\Voice2JSON.exe`（请保留同目录 `Voice2JSON.exe.config`）。
2. 首次使用若尚未下载离线模型（约 540MB，含 Paraformer-large + 中文标点 + VAD），点击提示框「开始下载」（国内 `hf-mirror` 多线程高速下载，下载一次后永久离线可用）。
3. 顶部切换「🎙️ 实时语音转写」、「📁 文件批量转写」或「⌨️ 全局热键与词库」即可使用。

## 可选识别模型（全部 ONNX，离线 CPU）

在「引擎与输出设置 → 中文识别模型」里切换，缺什么点「下载/校验模型」按需下载（hf-mirror）。

| 模型 | 体积 | 说明 |
|---|---|---|
| `paraformer-zh`（默认） | 243MB | Paraformer-large 中文，精度与标点最稳 |
| `paraformer-zh-2025` | 238MB | 2025-10 新版权重，同架构升级 |
| `paraformer-zh-small` | 82MB | 轻量版，实时首字更快 |
| `paraformer-trilingual` | 245MB | 中 / 粤 / 英三语 |
| `paraformer-streaming` | 237MB | 流式 Paraformer，延迟更低 |
| `sense-voice-small` | 237MB | SenseVoice，中英日韩粤，速度约 2-3 倍 |
| `funasr-nano` | 1010MB | Fun-ASR-Nano-2512（LLM 后端），长音频上下文强，CPU 上慢且短音频偶有幻觉，实验性 |

模型以 `ModelSpec` 清单形式声明在 `src/voice2json/models.py`，新增任何 sherpa-onnx 支持的 ONNX 模型只需加一条清单 +（换架构时）在 `engine.py` 加一个构造分支；`python tools/model_matrix.py` 可逐个下载并自检。

<mark>paraformer-zh：中文离线批量转写的成熟基线，通用普通话场景可用，但体积和速度在组内不占优。</mark>
<mark>paraformer-zh-2025：四川话/川渝方言专用模型，只适合川渝方言音频，不要当通用普通话模型用。</mark>
<mark>paraformer-zh-small：资源受限环境下的离线中文转写首选，体积最小、速度最快。</mark>
<mark>paraformer-trilingual：中、粤、英三语混合识别场景适用；纯普通话场景功能冗余，体积也偏大。</mark>
<mark>paraformer-streaming：实时流式字幕、边说边出字场景适用；离线批量文件转写不是它的目标场景。</mark>

## 源码开发与重新打包

完整工程源码位于 `D:\自动化\Voice2JSON_src`：

```powershell
cd D:\自动化\Voice2JSON_src
.\.venv\Scripts\python.exe -m pytest
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```

## License

MIT
