const $ = (id) => document.getElementById(id);
const state = {
  booted: false, booting: false, bound: false, files: [], models: [], settings: null,
  ffmpegReady: false, running: false, completed: 0, pollBusy: false,
  statuses: new Map(), logLines: [], modalKind: null, pendingStart: false,
};

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function toast(msg, err) {
  const el = $("toast");
  el.textContent = msg;
  el.className = "toast" + (err ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add("hidden"), 2600);
}
function logLine(message) {
  const stamp = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  state.logLines.push(`[${stamp}] ${message}`);
  if (state.logLines.length > 500) state.logLines.splice(0, state.logLines.length - 500);
  $("log").textContent = state.logLines.join("\n");
  $("log").scrollTop = $("log").scrollHeight;
}
function setStatus(text) { $("statusText").textContent = text; }
function setOverall(pct) { $("bar").style.width = `${Math.max(0, Math.min(100, pct))}%`; }
function fmtDur(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
           : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}
async function api(name, ...args) {
  if (!window.pywebview || !window.pywebview.api) throw new Error("后端尚未就绪");
  return await window.pywebview.api[name](...args);
}

function statusOf(path) {
  if (!state.statuses.has(path)) state.statuses.set(path, { pct: 0, status: "等待", output: "" });
  return state.statuses.get(path);
}
function currentModel() {
  return state.models.find((m) => m.key === $("modelSelect").value) || state.models[0] || null;
}
function setPill(kind, text) {
  $("modelPill").className = "pill " + kind;
  $("modelPill").querySelector("span").textContent = text;
}

function applySettings() {
  const s = state.settings || {};
  $("modelSelect").value = s.model || "";
  const formats = s.formats || ["json"];
  $("fmtJson").checked = formats.includes("json");
  $("fmtTxt").checked = formats.includes("txt");
  $("fmtSrt").checked = formats.includes("srt");
  $("outDir").value = s.output_dir || "";
  $("outDir").placeholder = "与源文件同目录";
  $("outDir").scrollLeft = 0;
  $("threadsInput").value = s.threads || 4;
  $("punctInput").checked = s.punct !== false;
  $("openAfterInput").checked = !!s.open_after;
}
function renderModels() {
  $("modelSelect").innerHTML = state.models.map((m) =>
    `<option value="${esc(m.key)}">${esc(m.title)}${m.recommended ? "（推荐）" : ""}</option>`).join("");
  $("modelSelect").value = (state.settings && state.settings.model) || (state.models[0] || {}).key || "";
  updateModelInfo();
}
function updateModelInfo() {
  const m = currentModel();
  if (!m) return;
  if (m.ready) {
    $("modelHint").className = "hint ready";
    $("modelHint").innerHTML = `${esc(m.description)}<br>✓ 模型已就绪`;
    setPill("ready", "模型已就绪");
  } else {
    $("modelHint").className = "hint missing";
    $("modelHint").innerHTML = `${esc(m.description)}<br>首次使用需下载约 540MB`;
    setPill("missing", "模型未下载");
  }
}
function renderDecoder() { $("decoderCard").classList.toggle("hidden", state.ffmpegReady); }

function renderFiles() {
  const count = state.files.length;
  const total = state.files.reduce((s, f) => s + (f.duration || 0), 0);
  $("queueMeta").textContent = count ? `${count} 个文件 · ${fmtDur(total)}` : "0 个文件";
  $("dropzone").classList.toggle("hidden", count > 0);
  $("filesWrap").classList.toggle("hidden", count === 0);
  $("files").innerHTML = state.files.map((f, i) => {
    const st = statusOf(f.path);
    return `<div class="file" data-index="${i}">
      <div class="file-main"><div class="file-icon">♪</div>
        <div><div class="file-name" title="${esc(f.path)}">${esc(f.name)}</div>
        <div class="file-sub" id="sub-${i}">${esc(f.duration_text || "—")} · ${esc(st.status)}</div></div></div>
      <div class="file-bar" id="barwrap-${i}"><div class="bar"><i id="filebar-${i}"></i></div><span id="pct-${i}">0%</span></div>
      <div class="file-actions">
        <button class="mini file-open" title="查看 JSON" ${st.output ? "" : "disabled"}>↗</button>
        <button class="mini file-remove" title="移除">×</button>
      </div></div>`;
  }).join("");
  state.files.forEach((_, i) => updateRow(i));
  setRunning(state.running);
}
function updateRow(i) {
  const f = state.files[i];
  if (!f) return;
  const st = statusOf(f.path);
  const sub = $(`sub-${i}`);
  if (sub) {
    sub.textContent = `${f.duration_text || "—"} · ${st.status}`;
    sub.className = "file-sub" + (st.status === "完成" ? " ok" : st.status === "失败" ? " err" : "");
  }
  const bar = $(`filebar-${i}`);
  if (bar) bar.style.width = `${Math.max(0, Math.min(100, st.pct || 0))}%`;
  const pct = $(`pct-${i}`);
  if (pct) pct.textContent = `${Math.round(st.pct || 0)}%`;
  const wrap = $(`barwrap-${i}`);
  if (wrap) {
    wrap.classList.toggle("done", st.status === "完成");
    wrap.classList.toggle("err", st.status === "失败");
  }
  const row = document.querySelector(`.file[data-index="${i}"]`);
  if (row) {
    row.querySelector(".file-open").disabled = !st.output;
    row.querySelector(".file-remove").disabled = state.running;
  }
}
function resetStatuses() {
  state.statuses.clear(); state.completed = 0;
  state.files.forEach((f) => statusOf(f.path));
  state.files.forEach((_, i) => updateRow(i));
}
function setRunning(running) {
  state.running = running;
  $("startBtn").disabled = running || state.files.length === 0;
  $("cancelBtn").classList.toggle("hidden", !running);
  ["addFilesBtn", "addFolderBtn", "clearBtn", "modelSelect", "modelDownloadBtn", "fmtJson",
   "fmtTxt", "fmtSrt", "browseBtn", "threadsInput", "punctInput", "openAfterInput", "decoderBtn"]
    .forEach((id) => { const el = $(id); if (el) el.disabled = running; });
  state.files.forEach((_, i) => updateRow(i));
}

function collectSettings() {
  const formats = [];
  if ($("fmtJson").checked) formats.push("json");
  if ($("fmtTxt").checked) formats.push("txt");
  if ($("fmtSrt").checked) formats.push("srt");
  if (!formats.length) { formats.push("json"); $("fmtJson").checked = true; }
  return {
    model: $("modelSelect").value, formats, output_dir: $("outDir").value,
    threads: Number($("threadsInput").value) || 4,
    punct: $("punctInput").checked, open_after: $("openAfterInput").checked,
  };
}
let saveTimer = null;
function scheduleSave() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    try { state.settings = await api("save_settings", collectSettings()); }
    catch (err) { logLine("保存设置失败：" + err.message); }
  }, 180);
  updateModelInfo();
}

async function startFlow() {
  if (state.running) return;
  if (!state.files.length) { toast("请先添加文件"); return; }
  await api("save_settings", collectSettings());
  setStatus("准备中…");
  let res;
  try { res = await api("start"); }
  catch (err) { toast(err.message || "启动失败", true); return; }
  if (res.status === "started") {
    if (res.output_dir && res.output_dir !== "与源文件同目录") {
      $("outDir").value = res.output_dir; $("outDir").scrollLeft = 0;
      state.settings.output_dir = res.output_dir;
    }
    state.running = true; setRunning(true); setOverall(0); resetStatuses();
    logLine(`开始转写 ${state.files.length} 个文件 → ${res.output_dir}`);
  } else if (res.status === "need_ffmpeg") {
    state.pendingStart = true; showDownloadModal("ffmpeg");
  } else if (res.status === "need_model") {
    state.pendingStart = true; showDownloadModal("model");
  } else if (res.status === "empty") { toast("请先添加文件"); }
  else if (res.status === "running") { toast("已有任务在运行"); }
  else if (res.status === "downloading") { toast("正在下载，请稍候"); }
  else { toast(res.message || "无法开始", true); }
}

function closeModal() { $("modal").classList.add("hidden"); state.modalKind = null; }
function openModal(title, body, actions) {
  $("modalTitle").textContent = title;
  $("modalBody").innerHTML = body;
  $("modalActions").innerHTML = "";
  actions.forEach((a) => {
    const btn = document.createElement("button");
    btn.className = "btn " + (a.kind || "ghost");
    btn.textContent = a.label;
    btn.addEventListener("click", a.onClick);
    $("modalActions").appendChild(btn);
  });
  $("modal").classList.remove("hidden");
}
function showDownloadModal(kind) {
  state.modalKind = kind;
  if (kind === "ffmpeg") {
    openModal("需要下载解码器", `
      <p>mp3 / m4a / mp4 需要 FFmpeg 解码，下载包约 37MB。</p>
      <p>下载源：清华 PyPI → 阿里云 PyPI → 中科大 PyPI → PyPI 官方，自动重试。</p>
      <div id="dlBar" class="modal-bar hidden"><i></i></div><div id="dlText" class="modal-progress-text"></div>`, [
      { label: "取消", kind: "ghost", onClick: closeModal },
      { label: "开始下载", kind: "primary", onClick: () => beginDownload("ffmpeg") },
    ]);
  } else {
    const m = currentModel();
    openModal("需要下载模型", `
      <p>“${esc(m ? m.title : "")}”尚未下载，含识别模型、标点和 VAD，共约 540MB。</p>
      <p class="mono">源：hf-mirror.com（国内）→ huggingface.co（海外）</p>
      <div id="dlBar" class="modal-bar hidden"><i></i></div><div id="dlText" class="modal-progress-text"></div>`, [
      { label: "取消", kind: "ghost", onClick: closeModal },
      { label: "开始下载", kind: "primary", onClick: () => beginDownload("model") },
    ]);
  }
}
async function beginDownload(kind) {
  const bar = $("dlBar"), text = $("dlText");
  if (bar) bar.classList.remove("hidden");
  if (text) text.textContent = "正在连接下载源…";
  $("modalActions").innerHTML = "";
  const cancel = document.createElement("button");
  cancel.className = "btn ghost";
  cancel.textContent = "取消下载";
  cancel.addEventListener("click", async () => {
    cancel.disabled = true;
    await api("cancel_download");
    if (text) text.textContent = "正在取消…";
  });
  $("modalActions").appendChild(cancel);
  try {
    const res = kind === "model" ? await api("download_model") : await api("download_ffmpeg");
    if (res.status === "busy") toast("已有下载任务");
  } catch (err) { toast(err.message || "下载启动失败", true); }
}
function onDownloadProgress(e) {
  if (e.kind !== state.modalKind) return;
  const pct = e.total ? Math.min(100, (e.done / e.total) * 100) : 0;
  const bar = $("dlBar");
  if (bar) { bar.classList.remove("hidden"); bar.querySelector("i").style.width = pct + "%"; }
  const text = $("dlText");
  if (text) {
    const mb = (n) => (n / 1048576).toFixed(1);
    text.textContent = e.total ? `${e.name || ""}  ${mb(e.done)} / ${mb(e.total)} MB (${pct.toFixed(1)}%)`
                               : `${e.name || ""}  ${mb(e.done)} MB`;
  }
}
async function onDownloadDone(kind) {
  closeModal();
  toast(kind === "model" ? "模型下载完成" : "解码器安装完成");
  try {
    const data = await api("bootstrap");
    state.models = data.models; state.ffmpegReady = data.ffmpeg_ready;
    state.settings = data.settings; applySettings(); renderModels(); renderDecoder();
  } catch (err) { /* ignore */ }
  if (state.pendingStart) { state.pendingStart = false; setTimeout(startFlow, 350); }
}
function onDownloadFailed(kind, error) {
  if (kind !== state.modalKind) return;
  const text = $("dlText");
  if (text) text.textContent = "下载失败：" + error;
  $("modalActions").innerHTML = "";
  const close = document.createElement("button");
  close.className = "btn ghost"; close.textContent = "关闭";
  close.addEventListener("click", closeModal);
  $("modalActions").appendChild(close);
  const retry = document.createElement("button");
  retry.className = "btn primary"; retry.textContent = "重试";
  retry.addEventListener("click", () => beginDownload(kind));
  $("modalActions").appendChild(retry);
}

function startPolling() {
  if (startPolling._timer) return;
  startPolling._timer = setInterval(async () => {
    if (state.pollBusy || !state.booted) return;
    state.pollBusy = true;
    try { (await api("poll")).forEach(handleEvent); }
    catch (err) { /* closing */ }
    finally { state.pollBusy = false; }
  }, 180);
}
function handleEvent(e) {
  switch (e.type) {
    case "log": logLine(e.message); break;
    case "files_updated":
      state.files = e.files || []; state.statuses.clear();
      state.files.forEach((f) => statusOf(f.path)); renderFiles(); break;
    case "batch_started":
      state.running = true; state.completed = 0; resetStatuses(); setRunning(true);
      setOverall(0); setStatus(`共 ${e.total} 个文件`); break;
    case "file_started": {
      const f = state.files[e.index];
      if (f) { const st = statusOf(f.path); st.status = "识别中"; st.pct = 0; }
      updateRow(e.index); setStatus(`正在识别：${e.name}`); break;
    }
    case "progress": {
      const f = state.files[e.index];
      if (!f) break;
      const st = statusOf(f.path); st.pct = e.pct; st.status = e.stage || "识别中";
      updateRow(e.index);
      setOverall(((state.completed + e.pct / 100) / Math.max(1, state.files.length)) * 100);
      setStatus(e.stage || "识别中"); break;
    }
    case "file_done": {
      const f = state.files[e.index];
      if (!f) break;
      const st = statusOf(f.path);
      st.pct = 100; st.status = "完成"; st.output = e.json_path;
      state.completed += 1; updateRow(e.index);
      setOverall((state.completed / Math.max(1, state.files.length)) * 100);
      setStatus(`已完成 ${state.completed}/${state.files.length}`); break;
    }
    case "file_failed": {
      const f = state.files[e.index];
      if (!f) break;
      const st = statusOf(f.path);
      st.status = e.error === "已取消" ? "已取消" : "失败";
      state.completed += 1; updateRow(e.index);
      setOverall((state.completed / Math.max(1, state.files.length)) * 100);
      setStatus(`${st.status}：${e.error}`); break;
    }
    case "batch_done":
      state.running = false; setRunning(false); setOverall(100);
      setStatus(`完成：成功 ${e.ok} 个 · 失败 ${e.failed} 个 · 用时 ${e.seconds}s`);
      logLine(`批处理结束：成功 ${e.ok} 个，失败 ${e.failed} 个，用时 ${e.seconds}s。`);
      if (e.output_dir) logLine(`结果目录：${e.output_dir}`);
      if (state.settings && state.settings.open_after && e.ok > 0) api("open_output").catch(() => {});
      break;
    case "download_progress": onDownloadProgress(e); break;
    case "download_done": onDownloadDone(e.kind); break;
    case "download_failed": onDownloadFailed(e.kind, e.error); break;
    case "output_fallback": toast(e.message, true); break;
    case "output_dir_changed":
      $("outDir").value = e.path; $("outDir").scrollLeft = 0;
      if (state.settings) state.settings.output_dir = e.path;
      break;
  }
}

function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  $("log").classList.toggle("hidden", name !== "log");
  $("preview").classList.toggle("hidden", name !== "preview");
}
async function openPreview(i) {
  const f = state.files[i];
  if (!f) return;
  const st = statusOf(f.path);
  if (!st.output) { toast("还没有生成 JSON"); return; }
  $("preview").textContent = await api("read_preview", st.output);
  switchTab("preview");
}

function bind() {
  if (state.bound) return;
  state.bound = true;
  $("addFilesBtn").onclick = async () => {
    const res = await api("pick_files");
    state.files = res.files || []; state.statuses.clear();
    state.files.forEach((f) => statusOf(f.path)); renderFiles();
  };
  $("pickBtn").onclick = () => $("addFilesBtn").click();
  $("addFolderBtn").onclick = async () => {
    const res = await api("pick_folder");
    state.files = res.files || []; state.statuses.clear();
    state.files.forEach((f) => statusOf(f.path)); renderFiles();
  };
  $("clearBtn").onclick = async () => {
    if (state.running) return;
    await api("clear_files");
    state.files = []; state.statuses.clear(); renderFiles(); setRunning(false); setStatus("就绪");
  };
  $("files").onclick = async (ev) => {
    const row = ev.target.closest(".file");
    if (!row) return;
    const i = Number(row.dataset.index);
    if (ev.target.closest(".file-remove")) {
      if (state.running) return;
      const res = await api("remove_file", state.files[i].path);
      state.files = res.files || []; state.statuses.clear();
      state.files.forEach((f) => statusOf(f.path)); renderFiles(); return;
    }
    if (ev.target.closest(".file-open")) openPreview(i);
  };
  $("openOutputBtn").onclick = async () => {
    if (!$("outDir").value.trim()) { toast("当前是“与源文件同目录”，请先转写一个文件"); return; }
    await api("open_output");
  };
  $("browseBtn").onclick = async () => {
    $("outDir").value = await api("choose_output_dir");
    $("outDir").scrollLeft = 0;
    scheduleSave();
  };
  $("modelSelect").onchange = () => { updateModelInfo(); scheduleSave(); };
  ["fmtJson", "fmtTxt", "fmtSrt", "threadsInput", "punctInput", "openAfterInput"]
    .forEach((id) => { $(id).onchange = scheduleSave; });
  $("startBtn").onclick = startFlow;
  $("cancelBtn").onclick = async () => { $("cancelBtn").disabled = true; setStatus("正在取消…"); await api("cancel"); };
  $("modelDownloadBtn").onclick = () => { state.pendingStart = false; showDownloadModal("model"); };
  $("decoderBtn").onclick = () => { state.pendingStart = true; showDownloadModal("ffmpeg"); };
  $("aboutBtn").onclick = async () => {
    const info = await api("app_info");
    openModal("关于 Voice2JSON", `
      <p>版本 ${esc(info.version)} · 本地离线 · 纯 CPU</p>
      <p>数据目录：<br><span class="mono">${esc(info.home)}</span></p>
      <p>模型目录：<br><span class="mono">${esc(info.models_dir)}</span></p>
      <p>输出目录：<br><span class="mono">${esc(info.output_dir || "与源文件同目录")}</span></p>
      <p>FFmpeg 源：${esc(info.ffmpeg_sources.join(" / "))}<br>
      模型源：${esc(info.model_sources.join(" / "))}</p>`, [
      { label: "打开输出目录", kind: "ghost", onClick: () => api("open_output") },
      { label: "关闭", kind: "primary", onClick: closeModal },
    ]);
  };
  document.querySelectorAll(".tab").forEach((t) => t.onclick = () => switchTab(t.dataset.tab));
  ["dragenter", "dragover"].forEach((name) => document.addEventListener(name, (ev) => {
    ev.preventDefault(); $("dropOverlay").classList.remove("hidden");
  }));
  ["dragleave", "drop"].forEach((name) => document.addEventListener(name, (ev) => {
    ev.preventDefault();
    if (name === "dragleave" && ev.relatedTarget) return;
    $("dropOverlay").classList.add("hidden");
  }));
  document.addEventListener("drop", async (ev) => {
    const paths = Array.from((ev.dataTransfer && ev.dataTransfer.files) || [])
      .map((f) => f.pywebviewFullPath).filter(Boolean);
    if (paths.length) {
      const res = await api("add_paths", paths);
      state.files = res.files || []; state.statuses.clear();
      state.files.forEach((f) => statusOf(f.path)); renderFiles();
    }
  });
}

async function boot() {
  if (state.booted || state.booting) return;
  state.booting = true;
  try {
    const data = await api("bootstrap");
    state.settings = data.settings; state.files = data.files || [];
    state.models = data.models || []; state.ffmpegReady = !!data.ffmpeg_ready;
    state.booted = true; state.booting = false;
    applySettings(); renderModels(); renderFiles(); renderDecoder();
    setStatus("就绪");
    logLine(`Voice2JSON ${data.version} 已启动`);
    logLine(`模型目录：${data.models_dir}`);
    logLine(`FFmpeg：${data.ffmpeg_ready ? data.ffmpeg_path : "未安装（首次使用会提示下载）"}`);
    startPolling();
  } catch (err) {
    state.booting = false;
    setStatus("等待后端…");
    setTimeout(boot, 400);
  }
}
function safeInit() {
  try { bind(); boot(); }
  catch (err) { setStatus("初始化失败：" + err.message); console.error(err); }
}
window.addEventListener("pywebviewready", safeInit);
window.addEventListener("DOMContentLoaded", () => setTimeout(safeInit, 400));
const watch = setInterval(() => {
  if (state.booted) { clearInterval(watch); return; }
  if (window.pywebview && window.pywebview.api) { clearInterval(watch); safeInit(); }
}, 250);
setTimeout(() => clearInterval(watch), 15000);
