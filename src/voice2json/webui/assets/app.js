const $ = (id) => document.getElementById(id);
const LETTERS = new Set(["A", "B", "C", "D", "E", "F"]);
const state = {
  booted: false, booting: false, bound: false,
  currentView: "live", // live | files | hotkey
  editMode: "segments", // segments | fulltext
  files: [], models: [], settings: null,
  audioDevices: { inputs: [], loopbacks: [] },
  ffmpegReady: false, running: false, completed: 0, pollBusy: false,
  statuses: new Map(), logLines: [], modalKind: null,
  pendingAction: null,
  // 实时转写与对话主体交互状态
  liveStatus: "idle",
  liveSegments: [],
  livePartial: "",
  liveDuration: 0,
  speakerState: { priority_speakers: ["A", "B", "C", "D"], clusters: [], speaker_counts: {} },
  rosterManualHidden: false,
  selectedSegIds: new Set(),
  lastCheckedSegId: null,
  composingSegId: null,
  focusedSegId: null,
  fullTextComposing: false,
  activePopupSegId: null,
  // 文件转写结果精修状态
  editingDocPath: "",
  editingDocSegments: [],
};

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function toast(msg, err) {
  const el = $("toast");
  el.textContent = msg;
  el.className = "toast" + (err ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add("hidden"), 2800);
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
function fmtStamp(sec) {
  const v = Math.max(0, Number(sec || 0));
  const m = Math.floor(v / 60), s = (v % 60).toFixed(1).padStart(4, "0");
  return `${String(m).padStart(2, "0")}:${s}`;
}
function fmtSegLine(seg) {
  const spk = String(seg.speaker || "").trim();
  const txt = String(seg.text || "").trim();
  if (!txt) return "";
  return spk ? `${spk}：${txt}` : txt;
}
async function api(name, ...args) {
  if (!window.pywebview || !window.pywebview.api) throw new Error("后端尚未就绪");
  return await window.pywebview.api[name](...args);
}

// ==================== 优先已填人名计算与弹出菜单 ====================
function computePrioritySpeakers(currentSegId = null) {
  // 1. 最优先：当前文稿前面（及全文）已经填过的具体真实人名！
  const enteredRealNames = [];
  let uptoIdx = state.liveSegments.length - 1;
  if (currentSegId !== null) {
    const found = state.liveSegments.findIndex((s) => s.id === currentSegId);
    if (found > 0) uptoIdx = found - 1;
  }
  // 先从当前段往前找最近填过的人名（完全符合“最优先填前面已经填过的人”）
  for (let i = uptoIdx; i >= 0; i--) {
    const spk = String(state.liveSegments[i]?.speaker || "").trim();
    if (spk && !LETTERS.has(spk) && !enteredRealNames.includes(spk)) {
      enteredRealNames.push(spk);
    }
  }
  // 再补充全文其余位置已填过的人名
  for (let i = state.liveSegments.length - 1; i >= 0; i--) {
    const spk = String(state.liveSegments[i]?.speaker || "").trim();
    if (spk && !LETTERS.has(spk) && !enteredRealNames.includes(spk)) {
      enteredRealNames.push(spk);
    }
  }
  // 2. 其次：后端记录的常用历史已填人名
  const backendPrio = (state.speakerState && state.speakerState.priority_speakers) || [];
  backendPrio.forEach((n) => {
    if (n && !LETTERS.has(n) && !enteredRealNames.includes(n)) enteredRealNames.push(n);
  });

  // 3. 对话主体代号 A / B / C / D
  const codes = ["A", "B", "C", "D"];
  state.liveSegments.forEach((s) => {
    const cl = String(s.speaker_cluster || s.speaker || "").trim();
    if (LETTERS.has(cl) && !codes.includes(cl)) codes.push(cl);
  });
  return { realNames: enteredRealNames, codes };
}

function closeSpeakerQuickMenu() {
  $("spkQuickMenu").classList.add("hidden");
  state.activePopupSegId = null;
}

function openSpeakerQuickMenu(anchorInput, segId) {
  const menu = $("spkQuickMenu");
  state.activePopupSegId = segId;
  const { realNames, codes } = computePrioritySpeakers(segId);

  let html = "";
  if (realNames.length) {
    html += `<div class="spk-pop-label">★ 优先推荐（前面已填过的人）</div>`;
    realNames.slice(0, 8).forEach((name, idx) => {
      html += `<button type="button" class="spk-pop-item" data-pick="${esc(name)}"><b>${esc(name)}</b><small>${idx === 0 ? "最近已填" : "点击填入"}</small></button>`;
    });
  } else {
    html += `<div class="spk-pop-label">提示：直接打字输入人名后，下段将自动优先推荐</div>`;
  }
  html += `<div class="spk-pop-label">初步对话主体代号</div>`;
  html += `<div style="display:flex;gap:5px;padding:2px 6px 4px;">` +
    codes.map((c) => `<button type="button" class="seg-btn" style="flex:1;font-weight:700;" data-pick="${esc(c)}">${esc(c)}</button>`).join("") +
    `</div>`;

  menu.innerHTML = html;
  const rect = anchorInput.getBoundingClientRect();
  menu.classList.remove("hidden");
  const top = Math.min(window.innerHeight - menu.offsetHeight - 10, rect.bottom + 4);
  const left = Math.min(window.innerWidth - menu.offsetWidth - 10, Math.max(8, rect.left));
  menu.style.top = `${top}px`;
  menu.style.left = `${left}px`;

  menu.querySelectorAll("[data-pick]").forEach((btn) => {
    btn.onmousedown = async (ev) => {
      ev.preventDefault(); // 防止触发 blur 提前关闭
      const chosen = btn.dataset.pick;
      anchorInput.value = chosen;
      closeSpeakerQuickMenu();
      await applySingleSegmentSpeaker(segId, chosen);
    };
  });
}

async function applySingleSegmentSpeaker(segId, spkName) {
  const res = await api("live_set_speaker", [segId], spkName);
  if (res && res.speaker_state) state.speakerState = res.speaker_state;
  renderRosterAndBatchBars();
}

// ==================== 对话主体名册栏（A/B/C/D 一键替换）与批量多选栏 ====================
function renderRosterAndBatchBars() {
  // 1. 渲染 A/B/C/D 主体名册栏
  const rosterBar = $("speakerRosterBar");
  const counts = new Map();
  state.liveSegments.forEach((s) => {
    const key = String(s.speaker || s.speaker_cluster || "").trim();
    if (key) counts.set(key, (counts.get(key) || 0) + 1);
  });

  if (counts.size > 0 && !state.rosterManualHidden && state.editMode === "segments") {
    rosterBar.classList.remove("hidden");
    const itemsWrap = $("rosterItems");
    itemsWrap.innerHTML = Array.from(counts.entries()).map(([spkKey, cnt]) => `
      <div class="roster-chip">
        <span class="roster-code">${esc(spkKey)} (${cnt})</span>
        <input type="text" placeholder="替换为真名…" data-oldspk="${esc(spkKey)}">
        <button type="button" class="roster-sel-btn" data-applyrename="${esc(spkKey)}" title="将所有「${esc(spkKey)}」替换为输入的人名">替换</button>
        <button type="button" class="roster-sel-btn" data-selectspk="${esc(spkKey)}" title="一键勾选所有「${esc(spkKey)}」的段落">全选此人</button>
      </div>
    `).join("");

    itemsWrap.querySelectorAll("input[data-oldspk]").forEach((inp) => {
      inp.onkeydown = async (ev) => {
        if (ev.key === "Enter") {
          ev.preventDefault();
          const newName = inp.value.trim();
          if (!newName) return;
          const oldName = inp.dataset.oldspk;
          const res = await api("live_rename_speaker_all", oldName, newName);
          toast(`已将全部「${oldName}」替换为「${newName}」（后续同声纹也将自动填入）`);
          if (res && res.speaker_state) state.speakerState = res.speaker_state;
        }
      };
    });
    itemsWrap.querySelectorAll("button[data-applyrename]").forEach((btn) => {
      btn.onclick = async () => {
        const oldName = btn.dataset.applyrename;
        const inp = itemsWrap.querySelector(`input[data-oldspk="${CSS.escape(oldName)}"]`);
        const newName = inp ? inp.value.trim() : "";
        if (!newName) { toast("请先在左侧框输入要替换的具体人名"); if (inp) inp.focus(); return; }
        const res = await api("live_rename_speaker_all", oldName, newName);
        toast(`已将全部「${oldName}」替换为「${newName}」`);
        if (res && res.speaker_state) state.speakerState = res.speaker_state;
      };
    });
    itemsWrap.querySelectorAll("button[data-selectspk]").forEach((btn) => {
      btn.onclick = () => {
        const targetSpk = btn.dataset.selectspk;
        state.selectedSegIds.clear();
        state.liveSegments.forEach((s) => {
          if (String(s.speaker || s.speaker_cluster || "").trim() === targetSpk) {
            state.selectedSegIds.add(s.id);
          }
        });
        syncSelectionCheckboxes();
        toast(`已批量勾选「${targetSpk}」共 ${state.selectedSegIds.size} 段`);
      };
    });
  } else {
    rosterBar.classList.add("hidden");
  }

  // 2. 渲染勾选后的批量指派同一个人操作条（最优先展示前面填过的人！）
  const selCount = state.selectedSegIds.size;
  const batchBar = $("batchSpeakerBar");
  if (selCount > 0 && state.editMode === "segments") {
    batchBar.classList.remove("hidden");
    $("batchCountTxt").textContent = `已选 ${selCount} 段`;
    const { realNames, codes } = computePrioritySpeakers(null);
    const prioWrap = $("batchPriorityBtns");
    const realBtns = realNames.slice(0, 8).map((n) =>
      `<button type="button" class="prio-pill real-person" data-batchspk="${esc(n)}">★ ${esc(n)}</button>`
    );
    const codeBtns = codes.slice(0, 4).map((c) =>
      `<button type="button" class="prio-pill" data-batchspk="${esc(c)}">${esc(c)}</button>`
    );
    prioWrap.innerHTML = [...realBtns, ...codeBtns].join("");
    prioWrap.querySelectorAll("[data-batchspk]").forEach((btn) => {
      btn.onclick = () => applyBatchSpeaker(btn.dataset.batchspk);
    });
  } else {
    batchBar.classList.add("hidden");
  }
}

async function applyBatchSpeaker(spkName) {
  const cleaned = String(spkName || "").trim();
  if (!cleaned) { toast("请输入或选择说话人名称"); return; }
  const ids = Array.from(state.selectedSegIds);
  if (!ids.length) return;
  const res = await api("live_set_speaker", ids, cleaned);
  if (res && res.speaker_state) state.speakerState = res.speaker_state;
  state.selectedSegIds.clear();
  $("batchCustomSpkInput").value = "";
  syncSelectionCheckboxes();
  toast(`已将选中的 ${ids.length} 段统一设为「${cleaned}」`);
}

function syncSelectionCheckboxes() {
  $("liveSegList").querySelectorAll(".seg-row").forEach((row) => {
    const id = Number(row.dataset.segId);
    const on = state.selectedSegIds.has(id);
    row.classList.toggle("selected", on);
    const chk = row.querySelector(".seg-chk");
    if (chk) chk.checked = on;
  });
  renderRosterAndBatchBars();
}

// ==================== 顶部导航与视图切换 ====================
function switchMainView(viewName) {
  state.currentView = viewName;
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === viewName));
  $("viewLive").classList.toggle("hidden", viewName !== "live");
  $("viewFiles").classList.toggle("hidden", viewName !== "files");
  $("viewHotkey").classList.toggle("hidden", viewName !== "hotkey");
  $("batchFoot").classList.toggle("hidden", viewName !== "files");
  renderDecoder();
}

function switchEditMode(mode) {
  if (state.editMode === mode) return;
  if (state.editMode === "fulltext" && mode === "segments") {
    api("live_sync_fulltext", $("fullTextEditor").value).catch(() => {});
  }
  state.editMode = mode;
  document.querySelectorAll(".sub-tab").forEach((b) => b.classList.toggle("active", b.dataset.editmode === mode));
  $("segCanvas").classList.toggle("hidden", mode !== "segments");
  $("fullTextCanvas").classList.toggle("hidden", mode !== "fulltext");
  renderRosterAndBatchBars();
  if (mode === "fulltext") syncFullTextFromSegments();
}

// ==================== 音频设备与设置同步 ====================
function renderAudioDevices() {
  const s = state.settings || {};
  const ins = state.audioDevices.inputs || [];
  const loops = state.audioDevices.loopbacks || [];

  $("micSelect").innerHTML = `<option value="-1">默认麦克风${ins[0] ? " (" + esc(ins[0].name) + ")" : ""}</option>` +
    ins.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("");
  $("loopSelect").innerHTML = `<option value="-1">默认电脑扬声器内录${loops[0] ? " (" + esc(loops[0].name) + ")" : ""}</option>` +
    loops.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("");

  $("micSelect").value = String(s.mic_device_id ?? -1);
  if (!$("micSelect").value) $("micSelect").value = "-1";
  $("loopSelect").value = String(s.loopback_device_id ?? -1);
  if (!$("loopSelect").value) $("loopSelect").value = "-1";
  updateSourceDeviceVisibility();
}

function selectedLiveSource() {
  const checked = document.querySelector('input[name="liveSrc"]:checked');
  return checked ? checked.value : "mic";
}

function updateSourceDeviceVisibility() {
  const src = selectedLiveSource();
  $("micSelect").classList.toggle("hidden", src === "loopback");
  $("loopSelect").classList.toggle("hidden", src === "mic");
}

function applyHotkeyBadge(hkStatus) {
  if (!hkStatus) return;
  const pill = $("hotkeyPill");
  const hint = $("hkStatusHint");
  if (!hkStatus.enabled) {
    pill.className = "pill";
    pill.querySelector("span").textContent = "全局热键已关";
    hint.className = "hint";
    hint.textContent = "全局语音输入快捷键当前已关闭";
  } else if (hkStatus.registered) {
    pill.className = "pill ready";
    pill.querySelector("span").textContent = `热键 ${hkStatus.hotkey}`;
    hint.className = "hint ready";
    hint.textContent = `✓ 全局快捷键 ${hkStatus.hotkey} 已生效（在 Word/微信等任意窗口按下即可说话）`;
  } else {
    pill.className = "pill missing";
    pill.querySelector("span").textContent = "热键冲突";
    hint.className = "hint missing";
    hint.textContent = hkStatus.error || "快捷键被占用，请更换组合";
  }
}

function applySettings() {
  const s = state.settings || {};
  $("modelSelect").value = s.model || "";
  const formats = s.formats || ["json", "txt"];
  $("fmtJson").checked = formats.includes("json");
  $("fmtTxt").checked = formats.includes("txt");
  $("fmtSrt").checked = formats.includes("srt");
  $("outDir").value = s.output_dir || "";
  $("threadsInput").value = s.threads || 4;
  $("punctInput").checked = s.punct !== false;
  $("openAfterInput").checked = !!s.open_after;
  $("saveWavChk").checked = s.live_save_wav !== false;

  const liveSrc = s.live_source || "mic";
  document.querySelectorAll('input[name="liveSrc"]').forEach((r) => { r.checked = (r.value === liveSrc); });
  updateSourceDeviceVisibility();

  $("hkEnableChk").checked = s.hotkey_enabled !== false;
  $("hkInput").value = s.hotkey || "Alt+Q";
  $("hkModeSelect").value = s.hotkey_mode || "edit_confirm";
  $("hkSourceSelect").value = s.hotkey_source || "mic";
  $("customTermsInput").value = s.custom_terms_text || "";
}

function collectSettings() {
  const formats = [];
  if ($("fmtJson").checked) formats.push("json");
  if ($("fmtTxt").checked) formats.push("txt");
  if ($("fmtSrt").checked) formats.push("srt");
  if (!formats.length) { formats.push("json"); $("fmtJson").checked = true; }
  return {
    model: $("modelSelect").value,
    formats,
    output_dir: $("outDir").value,
    threads: Number($("threadsInput").value) || 4,
    punct: $("punctInput").checked,
    open_after: $("openAfterInput").checked,
    live_source: selectedLiveSource(),
    mic_device_id: Number($("micSelect").value ?? -1),
    loopback_device_id: Number($("loopSelect").value ?? -1),
    live_save_wav: $("saveWavChk").checked,
    hotkey_enabled: $("hkEnableChk").checked,
    hotkey: $("hkInput").value,
    hotkey_mode: $("hkModeSelect").value,
    hotkey_source: $("hkSourceSelect").value,
    custom_terms_text: $("customTermsInput").value,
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

function currentModel() {
  return state.models.find((m) => m.key === $("modelSelect").value) || state.models[0] || null;
}
function setPill(kind, text) {
  $("modelPill").className = "pill " + kind;
  $("modelPill").querySelector("span").textContent = text;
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
    $("modelHint").innerHTML = `${esc(m.description)}<br>✓ 模型已就绪（含声学频率对话分人）`;
    setPill("ready", "模型已就绪");
  } else {
    $("modelHint").className = "hint missing";
    $("modelHint").innerHTML = `${esc(m.description)}<br>首次使用需下载约 540MB`;
    setPill("missing", "模型未下载");
  }
}
function renderDecoder() {
  $("decoderCard").classList.toggle("hidden", state.ffmpegReady || state.currentView !== "files");
}

// ==================== 实时语音转写与增量无感交互编辑 ====================
function autoResizeTextarea(ta) {
  if (!ta) return;
  ta.style.height = "auto";
  ta.style.height = Math.max(26, ta.scrollHeight) + "px";
}

function updateLiveMetaCounts() {
  const segCount = state.liveSegments.length;
  const charCount = state.liveSegments.reduce((acc, s) => acc + (s.text ? s.text.length : 0), 0);
  $("liveStatsMeta").textContent = `${segCount} 段 · ${charCount} 字`;
  $("liveEmptyHint").classList.toggle("hidden", segCount > 0 || !!state.livePartial || state.liveStatus === "recording");
}

function updateLiveControlsUI() {
  const st = state.liveStatus;
  const active = st === "recording" || st === "paused" || st === "starting";
  $("liveStartBtn").classList.toggle("hidden", active);
  $("livePauseBtn").classList.toggle("hidden", !active || st === "starting");
  $("liveCommitBtn").classList.toggle("hidden", st !== "recording");
  $("liveStopBtn").classList.toggle("hidden", !active);

  $("livePauseBtn").textContent = st === "paused" ? "▶ 继续录音" : "⏸ 暂停";
  const badge = $("liveStateBadge");
  if (st === "recording") { badge.className = "state-badge recording"; badge.textContent = "● 正在聆听"; }
  else if (st === "paused") { badge.className = "state-badge paused"; badge.textContent = "⏸ 已暂停"; }
  else if (st === "starting") { badge.className = "state-badge paused"; badge.textContent = "启动中…"; }
  else { badge.className = "state-badge idle"; badge.textContent = "待机"; $("liveVuBar").style.width = "0%"; }

  document.querySelectorAll('input[name="liveSrc"]').forEach((r) => { r.disabled = active; });
  $("micSelect").disabled = active;
  $("loopSelect").disabled = active;
  updateLiveMetaCounts();
}

function buildSegmentRowDOM(seg) {
  const isChecked = state.selectedSegIds.has(seg.id);
  const clAttr = seg.speaker_cluster || (LETTERS.has(seg.speaker) ? seg.speaker : "A");
  const row = document.createElement("div");
  row.className = "seg-row" + (isChecked ? " selected" : "");
  row.dataset.segId = String(seg.id);
  row.innerHTML = `
    <div class="seg-chk-wrap" title="勾选段落（按住 Shift 点击可连续多选）">
      <input type="checkbox" class="seg-chk" ${isChecked ? "checked" : ""}>
    </div>
    <div class="seg-spk-wrap">
      <input type="text" class="seg-spk-input" data-cl="${esc(clAttr)}" value="${esc(seg.speaker || clAttr)}" placeholder="填说话人" title="点击优先选择前面填过的人，或直接输入人名">
    </div>
    <div class="seg-meta">
      <span>${fmtStamp(seg.start)}-${fmtStamp(seg.end)}</span>
      <span class="edited-tag ${seg.edited ? "" : "hidden"}">已校对</span>
    </div>
    <textarea class="seg-input" rows="1" spellcheck="false"></textarea>
    <div class="seg-actions">
      <button class="seg-btn act-merge" title="合并到上一段">↑合并</button>
      <button class="seg-btn act-split" title="在当前光标位置拆分为两段">✂拆分</button>
      <button class="seg-btn act-copy" title="复制本段">复制</button>
      <button class="seg-btn del act-del" title="删除本段">×</button>
    </div>
  `;

  // 1. 复选框 + Shift 连续批量范围多选
  const chk = row.querySelector(".seg-chk");
  chk.addEventListener("click", (ev) => {
    const want = chk.checked;
    if (ev.shiftKey && state.lastCheckedSegId !== null) {
      const i1 = state.liveSegments.findIndex((s) => s.id === state.lastCheckedSegId);
      const i2 = state.liveSegments.findIndex((s) => s.id === seg.id);
      if (i1 >= 0 && i2 >= 0) {
        const [lo, hi] = i1 < i2 ? [i1, i2] : [i2, i1];
        for (let k = lo; k <= hi; k++) {
          if (want) state.selectedSegIds.add(state.liveSegments[k].id);
          else state.selectedSegIds.delete(state.liveSegments[k].id);
        }
      }
    } else {
      if (want) state.selectedSegIds.add(seg.id);
      else state.selectedSegIds.delete(seg.id);
    }
    state.lastCheckedSegId = seg.id;
    syncSelectionCheckboxes();
  });

  // 2. 段前说话人输入框（点击弹出“最优先排已填人名”菜单 + 支持直接输入回车保存）
  const spkInp = row.querySelector(".seg-spk-input");
  let spkComposing = false;
  spkInp.addEventListener("compositionstart", () => { spkComposing = true; });
  spkInp.addEventListener("compositionend", () => { spkComposing = false; });
  spkInp.addEventListener("focus", () => {
    state.focusedSegId = seg.id;
    openSpeakerQuickMenu(spkInp, seg.id);
  });
  spkInp.addEventListener("click", () => openSpeakerQuickMenu(spkInp, seg.id));
  spkInp.addEventListener("keydown", async (ev) => {
    if (ev.key === "Enter" && !spkComposing) {
      ev.preventDefault();
      closeSpeakerQuickMenu();
      spkInp.blur();
    } else if (ev.key === "Escape") {
      closeSpeakerQuickMenu();
    }
  });
  spkInp.addEventListener("blur", async () => {
    if (state.focusedSegId === seg.id) state.focusedSegId = null;
    setTimeout(() => {
      if (state.activePopupSegId === seg.id) closeSpeakerQuickMenu();
    }, 150);
    const val = spkInp.value.trim();
    const curItem = state.liveSegments.find((x) => x.id === seg.id);
    if (curItem && curItem.speaker !== val) {
      curItem.speaker = val;
      await applySingleSegmentSpeaker(seg.id, val);
    }
  });

  // 3. 正文无感编辑（保护拼音输入法状态与光标）
  const ta = row.querySelector(".seg-input");
  ta.value = seg.text || "";
  setTimeout(() => autoResizeTextarea(ta), 0);

  let syncDebounce = null;
  ta.addEventListener("compositionstart", () => { state.composingSegId = seg.id; });
  ta.addEventListener("compositionend", () => {
    state.composingSegId = null;
    triggerSegSave(seg.id, ta.value, row);
  });
  ta.addEventListener("focus", () => { state.focusedSegId = seg.id; });
  ta.addEventListener("blur", () => {
    if (state.focusedSegId === seg.id) state.focusedSegId = null;
    triggerSegSave(seg.id, ta.value, row);
  });
  ta.addEventListener("input", () => {
    autoResizeTextarea(ta);
    const item = state.liveSegments.find((x) => x.id === seg.id);
    if (item) { item.text = ta.value; item.edited = true; }
    row.querySelector(".edited-tag").classList.remove("hidden");
    updateLiveMetaCounts();
    if (state.composingSegId === seg.id) return;
    clearTimeout(syncDebounce);
    syncDebounce = setTimeout(() => triggerSegSave(seg.id, ta.value, row), 260);
  });

  row.querySelector(".act-merge").onclick = async () => {
    await api("live_merge_up", seg.id);
  };
  row.querySelector(".act-split").onclick = async () => {
    const pos = ta.selectionStart || Math.floor(ta.value.length / 2);
    if (pos <= 0 || pos >= ta.value.length) {
      toast("请先把光标点在句子中间需要拆分的位置");
      ta.focus();
      return;
    }
    await api("live_split_segment", seg.id, pos);
  };
  row.querySelector(".act-copy").onclick = async () => {
    const item = state.liveSegments.find((x) => x.id === seg.id) || seg;
    await api("copy_text", fmtSegLine({ speaker: spkInp.value, text: ta.value }) || item.text);
    toast("已复制该段内容");
  };
  row.querySelector(".act-del").onclick = async () => {
    state.selectedSegIds.delete(seg.id);
    await api("live_delete_segment", seg.id);
  };
  return row;
}

async function triggerSegSave(segId, val, rowEl) {
  try {
    await api("live_update_segment", segId, val);
    if (rowEl) rowEl.querySelector(".edited-tag").classList.remove("hidden");
  } catch (_) {}
}

function renderAllLiveSegments(segs, spkState) {
  state.liveSegments = segs || [];
  if (spkState) state.speakerState = spkState;
  // 清理已被删除段落的勾选状态
  const validIds = new Set(state.liveSegments.map((s) => s.id));
  for (const id of Array.from(state.selectedSegIds)) {
    if (!validIds.has(id)) state.selectedSegIds.delete(id);
  }
  const list = $("liveSegList");
  list.innerHTML = "";
  state.liveSegments.forEach((seg) => {
    list.appendChild(buildSegmentRowDOM(seg));
  });
  if (state.editMode === "fulltext" && !state.fullTextComposing && document.activeElement !== $("fullTextEditor")) {
    syncFullTextFromSegments();
  }
  updateLiveMetaCounts();
  renderRosterAndBatchBars();
}

function appendLiveSegmentIncremental(seg, spkState) {
  state.liveSegments.push(seg);
  if (spkState) state.speakerState = spkState;
  const list = $("liveSegList");
  const node = buildSegmentRowDOM(seg);
  list.appendChild(node);

  if (state.editMode === "fulltext" && !state.fullTextComposing) {
    const ft = $("fullTextEditor");
    const line = fmtSegLine(seg);
    const cur = ft.value.trim();
    ft.value = cur ? (cur + "\n" + line) : line;
    if ($("autoScrollChk").checked) ft.scrollTop = ft.scrollHeight;
  }

  updateLiveMetaCounts();
  // 若用户未正在主体名册输入框里打字，同步刷新主体计数
  const activeEl = document.activeElement;
  if (!activeEl || !activeEl.closest("#speakerRosterBar")) {
    renderRosterAndBatchBars();
  }
  scrollLiveToBottomIfAllowed();
}

function renderPartialText(text) {
  state.livePartial = text || "";
  const box = $("livePartialBox");
  const inline = $("fullPartialHint");
  if (state.livePartial) {
    box.classList.remove("hidden");
    $("livePartialText").textContent = state.livePartial;
    inline.classList.remove("hidden");
    inline.textContent = "🎙️ 正在识别：" + state.livePartial;
    scrollLiveToBottomIfAllowed();
  } else if (state.liveStatus === "recording") {
    box.classList.remove("hidden");
    $("livePartialText").textContent = "正在聆听说话或系统播放声（自动按频率与停顿初筛 A/B/C/D）…";
    inline.classList.add("hidden");
  } else {
    box.classList.add("hidden");
    inline.classList.add("hidden");
  }
  updateLiveMetaCounts();
}

function scrollLiveToBottomIfAllowed() {
  if (!$("autoScrollChk").checked || state.focusedSegId !== null) return;
  const canvas = $("segCanvas");
  canvas.scrollTop = canvas.scrollHeight;
}

function syncFullTextFromSegments() {
  $("fullTextEditor").value = state.liveSegments.map((s) => fmtSegLine(s)).filter(Boolean).join("\n");
}

async function startLiveFlow() {
  await api("save_settings", collectSettings());
  let res;
  try {
    res = await api("live_start", false, selectedLiveSource());
  } catch (err) {
    toast(err.message || "启动失败", true);
    return;
  }
  if (res.status === "need_model") {
    state.pendingAction = "live";
    showDownloadModal("model");
  } else if (res.status === "downloading") {
    toast("模型正在下载中，请稍候");
  } else if (res.status === "error") {
    toast(res.message || "无法启动实时音频采集", true);
  } else {
    state.liveStatus = "recording";
    updateLiveControlsUI();
    renderPartialText("");
    setStatus("实时语音转写进行中…");
  }
}

// ==================== 文件批量转写逻辑 + 文件结果说话人精修 ====================
function statusOf(path) {
  if (!state.statuses.has(path)) state.statuses.set(path, { pct: 0, status: "等待", output: "" });
  return state.statuses.get(path);
}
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
        <button class="mini file-open" title="查看与修改说话人/段落" ${st.output ? "" : "disabled"}>↗</button>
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
  ["addFilesBtn", "addFolderBtn", "clearBtn", "modelSelect", "modelDownloadBtn", "browseBtn", "decoderBtn"]
    .forEach((id) => { const el = $(id); if (el) el.disabled = running; });
  state.files.forEach((_, i) => updateRow(i));
}

async function startBatchFlow() {
  if (state.running) return;
  if (!state.files.length) { toast("请先添加音视频文件"); return; }
  await api("save_settings", collectSettings());
  setStatus("准备中…");
  let res;
  try { res = await api("start"); }
  catch (err) { toast(err.message || "启动失败", true); return; }
  if (res.status === "started") {
    if (res.output_dir && res.output_dir !== "与源文件同目录") {
      $("outDir").value = res.output_dir;
      state.settings.output_dir = res.output_dir;
    }
    state.running = true; setRunning(true); setOverall(0); resetStatuses();
    logLine(`开始批量转写 ${state.files.length} 个文件 → ${res.output_dir}`);
  } else if (res.status === "need_ffmpeg") {
    state.pendingAction = "batch"; showDownloadModal("ffmpeg");
  } else if (res.status === "need_model") {
    state.pendingAction = "batch"; showDownloadModal("model");
  } else if (res.status === "empty") { toast("请先添加文件"); }
  else if (res.status === "running") { toast("已有任务在运行"); }
  else if (res.status === "downloading") { toast("正在下载，请稍候"); }
  else { toast(res.message || "无法开始", true); }
}

async function openFilePreviewAndEdit(i) {
  const f = state.files[i];
  if (!f) return;
  const st = statusOf(f.path);
  if (!st.output) { toast("还没有生成 JSON"); return; }
  $("preview").textContent = await api("read_preview", st.output);
  const res = await api("load_transcript_doc", st.output);
  if (res.status === "ok" && res.doc) {
    state.editingDocPath = res.path;
    state.editingDocSegments = (res.doc.segments || []).map((s) => ({ ...s }));
    $("docEditPath").textContent = res.path;
    $("docQuickRename").classList.remove("hidden");
    renderDocEditRows();
    switchTab("docedit");
  } else {
    switchTab("preview");
  }
}

function renderDocEditRows() {
  const wrap = $("docEditRows");
  wrap.innerHTML = state.editingDocSegments.map((s, idx) => `
    <div class="doc-seg-line" data-idx="${idx}">
      <span class="mono" style="font-size:11px;color:#64748b;">${fmtStamp(s.start)}-${fmtStamp(s.end)}</span>
      <input type="text" class="doc-spk-inp" placeholder="说话人" value="${esc(s.speaker || "")}" data-spkidx="${idx}" style="font-weight:600;color:#3730a3;">
      <input type="text" value="${esc(s.text)}" data-txtidx="${idx}">
      <button class="seg-btn del" data-del="${idx}" title="删除">×</button>
    </div>
  `).join("");
  wrap.querySelectorAll("input[data-spkidx]").forEach((inp) => {
    inp.oninput = () => {
      const k = Number(inp.dataset.spkidx);
      if (state.editingDocSegments[k]) state.editingDocSegments[k].speaker = inp.value;
    };
  });
  wrap.querySelectorAll("input[data-txtidx]").forEach((inp) => {
    inp.oninput = () => {
      const k = Number(inp.dataset.txtidx);
      if (state.editingDocSegments[k]) state.editingDocSegments[k].text = inp.value;
    };
  });
  wrap.querySelectorAll("button[data-del]").forEach((btn) => {
    btn.onclick = () => {
      const k = Number(btn.dataset.del);
      state.editingDocSegments.splice(k, 1);
      renderDocEditRows();
    };
  });
}

// ==================== 下载弹窗 ====================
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
    openModal("需要下载音视频解码器", `
      <p>mp3 / m4a / mp4 文件需要 FFmpeg 解码，下载包约 37MB。</p>
      <p>下载源：清华 PyPI → 阿里云 PyPI → 中科大 PyPI → PyPI 官方，自动重试。</p>
      <div id="dlBar" class="modal-bar hidden"><i></i></div><div id="dlText" class="modal-progress-text"></div>`, [
      { label: "取消", kind: "ghost", onClick: closeModal },
      { label: "开始下载", kind: "primary", onClick: () => beginDownload("ffmpeg") },
    ]);
  } else {
    const m = currentModel();
    openModal("需要下载本地中文语音模型", `
      <p>“${esc(m ? m.title : "")}”尚未下载，含中文识别、标点恢复与 VAD，共约 540MB。下载一次后永久离线可用。</p>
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
  if (text) text.textContent = "正在连接镜像下载源…";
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
  toast(kind === "model" ? "模型下载完成，已可离线使用" : "解码器安装完成");
  try {
    const data = await api("bootstrap");
    state.models = data.models; state.ffmpegReady = data.ffmpeg_ready;
    state.settings = data.settings; applySettings(); renderModels(); renderDecoder();
  } catch (_) {}
  const act = state.pendingAction;
  state.pendingAction = null;
  if (act === "batch") setTimeout(startBatchFlow, 300);
  else if (act === "live") setTimeout(startLiveFlow, 300);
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

// ==================== 事件轮询 ====================
function startPolling() {
  if (startPolling._timer) return;
  startPolling._timer = setInterval(async () => {
    if (state.pollBusy || !state.booted) return;
    state.pollBusy = true;
    try { (await api("poll")).forEach(handleEvent); }
    catch (_) {}
    finally { state.pollBusy = false; }
  }, 150);
}

function handleEvent(e) {
  switch (e.type) {
    case "log": logLine(e.message); break;
    case "live_state":
      state.liveStatus = e.status || "idle";
      if (typeof e.duration_sec === "number") {
        state.liveDuration = e.duration_sec;
        $("liveTimer").textContent = fmtDur(e.duration_sec);
      }
      if (e.error) toast(e.error, true);
      updateLiveControlsUI();
      if (state.liveStatus === "idle") renderPartialText("");
      break;
    case "live_level":
      $("liveVuBar").style.width = `${Math.min(100, e.level || 0)}%`;
      if (typeof e.duration_sec === "number") {
        state.liveDuration = e.duration_sec;
        $("liveTimer").textContent = fmtDur(e.duration_sec);
      }
      break;
    case "live_partial":
      renderPartialText(e.text || "");
      break;
    case "live_segment_added":
      renderPartialText("");
      if (e.segment) appendLiveSegmentIncremental(e.segment, e.speaker_state);
      break;
    case "live_segments_changed":
      renderAllLiveSegments(e.segments || [], e.speaker_state);
      break;
    case "live_stopped":
      state.liveStatus = "idle";
      updateLiveControlsUI();
      renderPartialText("");
      setStatus(`实时转写完成：${(e.segments || []).length} 段 · ${e.character_count || 0} 字`);
      break;
    case "live_error":
      toast("音频采集异常：" + e.message, true);
      logLine("音频采集异常：" + e.message);
      break;
    case "hotkey_status":
      applyHotkeyBadge(e);
      break;
    case "hotkey_need_model":
      switchMainView("live");
      state.pendingAction = null;
      showDownloadModal("model");
      break;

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
      $("outDir").value = e.path;
      if (state.settings) state.settings.output_dir = e.path;
      break;
  }
}

function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  $("log").classList.toggle("hidden", name !== "log");
  $("preview").classList.toggle("hidden", name !== "preview");
  $("docedit").classList.toggle("hidden", name !== "docedit");
}

// ==================== 交互事件绑定 ====================
function bind() {
  if (state.bound) return;
  state.bound = true;

  document.addEventListener("mousedown", (ev) => {
    if (!ev.target.closest("#spkQuickMenu") && !ev.target.closest(".seg-spk-input")) {
      closeSpeakerQuickMenu();
    }
  });

  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.onclick = () => switchMainView(b.dataset.view);
  });
  document.querySelectorAll(".sub-tab").forEach((b) => {
    b.onclick = () => switchEditMode(b.dataset.editmode);
  });
  $("hotkeyPill").onclick = () => switchMainView("hotkey");

  // 实时音源与控制
  document.querySelectorAll('input[name="liveSrc"]').forEach((r) => {
    r.onchange = () => { updateSourceDeviceVisibility(); scheduleSave(); };
  });
  $("micSelect").onchange = scheduleSave;
  $("loopSelect").onchange = scheduleSave;
  $("refreshDevBtn").onclick = async () => {
    state.audioDevices = await api("refresh_audio_devices");
    renderAudioDevices();
    toast("已刷新本机麦克风与内录设备");
  };

  $("liveStartBtn").onclick = startLiveFlow;
  $("livePauseBtn").onclick = async () => {
    if (state.liveStatus === "paused") await api("live_resume");
    else await api("live_pause");
  };
  $("liveCommitBtn").onclick = () => api("live_force_commit");
  $("liveStopBtn").onclick = async () => {
    setStatus("正在结束并补全最后一句标点…");
    await api("live_stop");
  };

  // 全选 / 批量改人名 / 主体名册开关
  $("selectAllSegBtn").onclick = () => {
    if (!state.liveSegments.length) { toast("当前暂无段落"); return; }
    if (state.selectedSegIds.size === state.liveSegments.length) {
      state.selectedSegIds.clear();
    } else {
      state.liveSegments.forEach((s) => state.selectedSegIds.add(s.id));
    }
    syncSelectionCheckboxes();
  };
  $("toggleRosterBtn").onclick = () => {
    state.rosterManualHidden = !state.rosterManualHidden;
    renderRosterAndBatchBars();
  };
  $("batchApplyBtn").onclick = () => applyBatchSpeaker($("batchCustomSpkInput").value);
  $("batchCustomSpkInput").onkeydown = (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); applyBatchSpeaker($("batchCustomSpkInput").value); }
  };
  $("batchClearSelBtn").onclick = () => {
    state.selectedSegIds.clear();
    syncSelectionCheckboxes();
  };

  // 实时编辑辅助工具
  $("toggleReplaceBtn").onclick = () => {
    $("replaceBar").classList.toggle("hidden");
    if (!$("replaceBar").classList.contains("hidden")) $("findInput").focus();
  };
  $("doReplaceBtn").onclick = async () => {
    const f = $("findInput").value;
    const r = $("replaceInput").value;
    if (!f) { toast("请输入要查找的词"); return; }
    const res = await api("live_replace_text", f, r, $("rememberTermChk").checked);
    if ($("rememberTermChk").checked) {
      const data = await api("bootstrap");
      state.settings = data.settings;
      $("customTermsInput").value = state.settings.custom_terms_text || "";
    }
    toast(`已替换 ${res.replaced || 0} 处`);
  };
  $("insertSegBtn").onclick = async () => {
    const res = await api("live_insert_segment", state.focusedSegId || 0, "（在此输入补充内容）");
    renderAllLiveSegments(res.segments || [], res.speaker_state);
    const rows = $("liveSegList").querySelectorAll(".seg-input");
    if (rows.length) {
      const last = rows[rows.length - 1];
      last.focus();
      last.select();
    }
  };

  let ftDebounce = null;
  $("fullTextEditor").addEventListener("compositionstart", () => { state.fullTextComposing = true; });
  $("fullTextEditor").addEventListener("compositionend", () => {
    state.fullTextComposing = false;
    api("live_sync_fulltext", $("fullTextEditor").value).catch(() => {});
  });
  $("fullTextEditor").addEventListener("input", () => {
    if (state.fullTextComposing) return;
    clearTimeout(ftDebounce);
    ftDebounce = setTimeout(() => api("live_sync_fulltext", $("fullTextEditor").value).catch(() => {}), 350);
  });

  $("liveClearBtn").onclick = async () => {
    state.selectedSegIds.clear();
    await api("live_clear");
    $("fullTextEditor").value = "";
    $("liveTimer").textContent = "00:00";
    toast("已清空实时转写内容（已填人名记忆已保留）");
  };
  $("liveCopyBtn").onclick = async () => {
    const txt = state.editMode === "fulltext"
      ? $("fullTextEditor").value.trim()
      : state.liveSegments.map((s) => fmtSegLine(s)).filter(Boolean).join("\n").trim();
    if (!txt) { toast("暂无可复制的文字"); return; }
    await api("copy_text", txt);
    toast(`已复制全文（含说话人，共 ${txt.length} 字）`);
  };
  $("liveExportBtn").onclick = async () => {
    if (state.editMode === "fulltext") {
      await api("live_sync_fulltext", $("fullTextEditor").value);
    }
    if (!state.liveSegments.length && state.liveDuration <= 0) {
      toast("暂无可导出的录音或转写内容");
      return;
    }
    await api("save_settings", collectSettings());
    const res = await api("live_export", $("liveTitleInput").value, $("saveWavChk").checked);
    if (res.status === "ok") {
      toast(`已导出到 ${res.output_dir}`);
      if (res.json_path) {
        $("preview").textContent = await api("read_preview", res.json_path);
        switchTab("preview");
      }
    } else {
      toast(res.message || "导出失败", true);
    }
  };

  // 全局热键录制与设置
  $("hkInput").addEventListener("keydown", async (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    const ignore = ["Control", "Alt", "Shift", "Meta"];
    if (ignore.includes(ev.key)) return;
    const parts = [];
    if (ev.ctrlKey) parts.push("Ctrl");
    if (ev.altKey) parts.push("Alt");
    if (ev.shiftKey) parts.push("Shift");
    const k = ev.key === " " ? "Space" : ev.key.toUpperCase();
    parts.push(k);
    const combo = parts.join("+");
    const res = await api("configure_hotkey", $("hkEnableChk").checked, combo, $("hkModeSelect").value, $("hkSourceSelect").value);
    if (res.status === "error") {
      toast(res.message, true);
    } else {
      $("hkInput").value = res.hotkey || combo;
      applyHotkeyBadge(res);
      toast(`全局热键已设为 ${res.hotkey || combo}`);
    }
  });
  document.querySelectorAll(".hk-preset").forEach((btn) => {
    btn.onclick = async () => {
      const hk = btn.dataset.hk;
      $("hkInput").value = hk;
      const res = await api("configure_hotkey", $("hkEnableChk").checked, hk, $("hkModeSelect").value, $("hkSourceSelect").value);
      applyHotkeyBadge(res);
      if (res.registered) toast(`已切换热键为 ${res.hotkey}`);
      else if (res.error) toast(res.error, true);
    };
  });
  $("hkEnableChk").onchange = async () => {
    const res = await api("configure_hotkey", $("hkEnableChk").checked, $("hkInput").value, $("hkModeSelect").value, $("hkSourceSelect").value);
    applyHotkeyBadge(res);
  };
  $("hkModeSelect").onchange = scheduleSave;
  $("hkSourceSelect").onchange = scheduleSave;
  $("saveTermsBtn").onclick = async () => {
    state.settings = await api("save_settings", collectSettings());
    toast("个人术语纠错词表已保存");
  };
  $("testPopupBtn").onclick = async () => {
    await api("test_hotkey_popup");
  };

  // 文件批量转写与精修保存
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
    if (ev.target.closest(".file-open")) openFilePreviewAndEdit(i);
  };
  $("docReplaceSpkBtn").onclick = () => {
    const oldS = $("docOldSpk").value.trim();
    const newS = $("docNewSpk").value.trim();
    if (!oldS || !newS) { toast("请填写原代号(如 A)与要替换的人名"); return; }
    let n = 0;
    state.editingDocSegments.forEach((s) => {
      if (String(s.speaker || "").trim() === oldS || String(s.speaker_cluster || "").trim() === oldS) {
        s.speaker = newS;
        n += 1;
      }
    });
    renderDocEditRows();
    toast(`已替换 ${n} 段为「${newS}」，请点右侧保存修改到文件`);
  };
  $("saveDocEditBtn").onclick = async () => {
    if (!state.editingDocPath) return;
    const res = await api("save_transcript_doc", state.editingDocPath, state.editingDocSegments);
    if (res.status === "ok") {
      $("preview").textContent = res.raw;
      toast("文件转写校对与说话人修改已保存（JSON/TXT/SRT 已同步更新）");
    } else {
      toast(res.message || "保存失败", true);
    }
  };

  $("openOutputBtn").onclick = () => api("open_output");
  $("browseBtn").onclick = async () => {
    $("outDir").value = await api("choose_output_dir");
    scheduleSave();
  };
  $("modelSelect").onchange = () => { updateModelInfo(); scheduleSave(); };
  ["fmtJson", "fmtTxt", "fmtSrt", "threadsInput", "punctInput", "openAfterInput", "saveWavChk"]
    .forEach((id) => { $(id).onchange = scheduleSave; });
  $("startBtn").onclick = startBatchFlow;
  $("cancelBtn").onclick = async () => { $("cancelBtn").disabled = true; setStatus("正在取消…"); await api("cancel"); };
  $("modelDownloadBtn").onclick = () => { state.pendingAction = null; showDownloadModal("model"); };
  $("decoderBtn").onclick = () => { state.pendingAction = "batch"; showDownloadModal("ffmpeg"); };
  $("aboutBtn").onclick = async () => {
    const info = await api("app_info");
    openModal("关于 语记 Voice2JSON 2.1", `
      <p>版本 ${esc(info.version)} · 本地离线 · 实时语音转写 · 声学频率对话分人(A/B/C/D) · 批量改人名 · 全局语音输入</p>
      <p>数据目录：<br><span class="mono">${esc(info.home)}</span></p>
      <p>模型目录：<br><span class="mono">${esc(info.models_dir)}</span></p>
      <p>录音导出目录：<br><span class="mono">${esc(info.recordings_dir)}</span></p>`, [
      { label: "打开输出目录", kind: "ghost", onClick: () => api("open_output") },
      { label: "关闭", kind: "primary", onClick: closeModal },
    ]);
  };
  document.querySelectorAll(".tab").forEach((t) => { t.onclick = () => switchTab(t.dataset.tab); });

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
      switchMainView("files");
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
    state.settings = data.settings;
    state.files = data.files || [];
    state.models = data.models || [];
    state.ffmpegReady = !!data.ffmpeg_ready;
    state.audioDevices = data.audio_devices || { inputs: [], loopbacks: [] };
    state.booted = true; state.booting = false;

    applySettings();
    renderAudioDevices();
    renderModels();
    renderFiles();
    renderDecoder();
    applyHotkeyBadge(data.hotkey_status);
    if (data.live) {
      state.liveStatus = data.live.status || "idle";
      renderAllLiveSegments(data.live.segments || [], data.live.speaker_state);
      renderPartialText(data.live.partial_text || "");
      updateLiveControlsUI();
    }

    setStatus("就绪");
    logLine(`Voice2JSON ${data.version} 已启动（已开启声学频率 A/B/C/D 对话初筛与批量说话人指派）`);
    logLine(`模型目录：${data.models_dir}`);
    startPolling();
  } catch (_) {
    state.booting = false;
    setStatus("等待后端…");
    setTimeout(boot, 350);
  }
}

function safeInit() {
  try { bind(); boot(); }
  catch (err) { setStatus("初始化失败：" + err.message); console.error(err); }
}
window.addEventListener("pywebviewready", safeInit);
window.addEventListener("DOMContentLoaded", () => setTimeout(safeInit, 350));
const watch = setInterval(() => {
  if (state.booted) { clearInterval(watch); return; }
  if (window.pywebview && window.pywebview.api) { clearInterval(watch); safeInit(); }
}, 250);
setTimeout(() => clearInterval(watch), 15000);
