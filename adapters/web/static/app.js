const TOKEN = document.querySelector('meta[name="logsop-token"]').content;
const $ = (id) => document.getElementById(id);

const state = { taskId: null, rules: [], ruleOrigin: "user", dirCurrent: "", dirRoots: [], dirActiveRoot: "", dirBrowsePath: "", dirSubdirs: [], dirFiles: [], dirSelected: new Set(), dirDirsSelected: new Set(), selectedRuleId: "", exportIds: new Set(), trashSelected: new Set(), trashPreviewId: "", importing: false, formSnapshot: null, historyItems: [], historySelected: new Set(), builtinSummary: null };

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

async function request(path, opts = {}) {
  const init = {
    method: opts.method || (opts.body || opts.json !== undefined ? "POST" : "GET"),
    headers: { "X-Logsop-Token": TOKEN },
  };
  if (opts.json !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.json);
  } else if (opts.body) {
    init.body = opts.body;
  }
  const response = await fetch(path, init);
  const type = response.headers.get("content-type") || "";
  const data = type.includes("application/json")
    ? await response.json().catch(() => null)
    : await response.text();
  return { status: response.status, ok: response.ok, data };
}

function toast(message) {
  const box = $("toast");
  box.textContent = message;
  box.classList.remove("hidden");
  clearTimeout(box._timer);
  box._timer = setTimeout(() => box.classList.add("hidden"), 3200);
}

let confirmResolve = null;

function confirmDialog(message, { title = "确认操作", okText = "确定", danger = false } = {}) {
  $("confirm-title").textContent = title;
  $("confirm-message").textContent = message;
  const ok = $("confirm-ok");
  ok.textContent = okText;
  ok.classList.toggle("danger", danger);
  $("confirm-modal").classList.remove("hidden");
  ok.focus();
  return new Promise((resolve) => { confirmResolve = resolve; });
}

function closeConfirm(result) {
  $("confirm-modal").classList.add("hidden");
  const resolve = confirmResolve;
  confirmResolve = null;
  if (resolve) resolve(result);
}

function bindConfirm() {
  $("confirm-ok").addEventListener("click", () => closeConfirm(true));
  $("confirm-cancel").addEventListener("click", () => closeConfirm(false));
  $("confirm-modal").addEventListener("click", (event) => {
    if (event.target === $("confirm-modal")) closeConfirm(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("confirm-modal").classList.contains("hidden")) closeConfirm(false);
  });
}

async function guarded(fn) {
  try {
    await fn();
  } catch (error) {
    toast(error.message || String(error));
  }
}

function downloadUrl(reportId, fmt) {
  return `/api/reports/${encodeURIComponent(reportId)}/download?fmt=${fmt}&token=${encodeURIComponent(TOKEN)}`;
}

function previewUrl(reportId, fmt) {
  return `/api/reports/${encodeURIComponent(reportId)}/view?fmt=${fmt}&token=${encodeURIComponent(TOKEN)}`;
}

function openPreview(taskId, formats) {
  const available = (formats && formats.length ? formats : ["html"]).filter(Boolean);
  $("preview-title").textContent = "报告预览";
  $("preview-downloads").innerHTML = available
    .map((fmt) => `<a class="btn-like" href="${downloadUrl(taskId, fmt)}">下载 ${fmt.toUpperCase()}</a>`)
    .join("");
  $("preview-frame").src = previewUrl(taskId, "html");
  $("preview-modal").classList.remove("hidden");
}

function closePreview() {
  $("preview-modal").classList.add("hidden");
  $("preview-frame").src = "about:blank";
}

function bindPreview() {
  $("preview-close").addEventListener("click", closePreview);
  $("preview-modal").addEventListener("click", (event) => {
    if (event.target === $("preview-modal")) closePreview();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("preview-modal").classList.contains("hidden")) closePreview();
  });
}

/* ---------- 导航 ---------- */
function bindTheme() {
  const button = $("btn-theme");
  const sync = () => {
    button.textContent = document.documentElement.dataset.theme === "dark" ? "☀" : "☾";
  };
  sync();
  button.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    const root = document.documentElement;
    root.classList.add("theme-switching");
    root.dataset.theme = next;
    localStorage.setItem("logsop-theme", next);
    sync();
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove("theme-switching")));
  });
}

function bindFilePicker() {
  document.querySelectorAll(".file-picker input[type='file']").forEach((input) => {
    input.addEventListener("change", () => {
      const text = input.closest(".file-picker").querySelector(".file-pick-text");
      const files = [...input.files];
      if (!files.length) text.textContent = "未选择文件";
      else if (files.length === 1) text.textContent = files[0].name;
      else text.textContent = `已选 ${files.length} 个文件`;
    });
  });
}

function bindTabs() {
  document.querySelectorAll(".tabs button").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll(".tabs button").forEach((item) => item.classList.remove("active"));
      document.querySelectorAll(".panel").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      $(`tab-${button.dataset.tab}`).classList.add("active");
      document.body.dataset.tab = button.dataset.tab;
      if (button.dataset.tab === "trash") guarded(loadTrash);
      if (button.dataset.tab === "history") guarded(loadHistory);
    });
  });
  document.querySelectorAll(".rules-main .subtabs button").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll(".subtabs button").forEach((item) => item.classList.remove("active"));
      document.querySelectorAll(".rules-pane").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      $(`rules-${button.dataset.rulesTab}`).classList.add("active");
    });
  });
}

/* ---------- 扫描 ---------- */
const SCAN_UI = { status: "scan-status", progress: "scan-progress", result: "scan-result" };
const UPLOAD_UI = { status: "upload-status", progress: "upload-progress", result: "upload-result" };

function bindScan() {
  $("btn-scan").addEventListener("click", () => guarded(startScan));
  $("btn-upload-scan").addEventListener("click", () => guarded(uploadAndScan));
  $("btn-browse").addEventListener("click", () => guarded(() => openDir(state.dirBrowsePath || state.dirActiveRoot)));
  $("btn-save-dir").addEventListener("click", () => guarded(() => saveCommonDir()));
  $("btn-remove-dir").addEventListener("click", () => guarded(removeCommonDir));
  $("dir-root-select").addEventListener("change", () => guarded(switchCommonDir));
  $("btn-dir-up").addEventListener("click", () => guarded(dirGoUp));
  $("btn-dir-reload").addEventListener("click", () => guarded(() => loadDirView(state.dirBrowsePath)));
  $("dir-file-list").addEventListener("click", (event) => {
    const item = event.target.closest("[data-dir-enter]");
    if (item) guarded(() => loadDirView(item.dataset.dirEnter));
  });
  $("dir-file-list").addEventListener("change", (event) => {
    const fileBox = event.target.closest("input[data-dir-file]");
    if (fileBox) {
      if (fileBox.checked) state.dirSelected.add(fileBox.dataset.dirFile);
      else state.dirSelected.delete(fileBox.dataset.dirFile);
      syncDirSelection();
      return;
    }
    const dirBox = event.target.closest("input[data-dir-check]");
    if (dirBox) {
      if (dirBox.checked) state.dirDirsSelected.add(dirBox.dataset.dirCheck);
      else state.dirDirsSelected.delete(dirBox.dataset.dirCheck);
      syncDirSelection();
    }
  });
  $("dir-file-select-all").addEventListener("change", (event) => {
    state.dirSelected.clear();
    state.dirDirsSelected.clear();
    if (event.target.checked) {
      state.dirFiles.forEach((name) => state.dirSelected.add(name));
      state.dirSubdirs.forEach((name) =>
        state.dirDirsSelected.add(joinPath(state.dirBrowsePath, name))
      );
    }
    syncDirSelection();
  });
  ["scan-result", "upload-result"].forEach((id) => {
    $(id).addEventListener("click", (event) => {
      const button = event.target.closest(".preview-btn");
      if (!button) return;
      const formats = (button.dataset.formats || "").split(",").filter(Boolean);
      openPreview(button.dataset.task, formats);
    });
  });
}

function normalizePath(path) {
  return String(path || "").replace(/\//g, "\\").replace(/\\+$/, "").toLowerCase();
}

function dirIsRoot(path) {
  const key = normalizePath(path);
  return !!key && state.dirRoots.some((root) => normalizePath(root) === key);
}

function isWithinRoot(path) {
  const key = normalizePath(path);
  if (!key) return false;
  return state.dirRoots.some((root) => {
    const base = normalizePath(root);
    return !!base && (key === base || key.startsWith(base + "\\"));
  });
}

function applySettings(data) {
  state.dirRoots = Array.isArray(data.log_dirs) ? data.log_dirs : [];
  state.dirActiveRoot = data.log_dir || "";
  const select = $("dir-root-select");
  if (!state.dirRoots.length) {
    select.innerHTML = '<option value="">未配置常用目录</option>';
    select.disabled = true;
  } else {
    select.disabled = false;
    select.innerHTML = state.dirRoots
      .map((root) => `<option value="${esc(root)}">${esc(root)}</option>`)
      .join("");
    select.value = state.dirActiveRoot || state.dirRoots[0];
  }
  $("btn-remove-dir").disabled = !state.dirRoots.length;
  const maxFiles = Number(data.scan_max_files) || 0;
  const maxGb = Number(data.scan_max_total_gb) || 0;
  if (maxFiles > 0 || maxGb > 0) {
    const parts = [];
    if (maxFiles > 0) parts.push(`${maxFiles} 个文件`);
    if (maxGb > 0) parts.push(`${maxGb}GB`);
    $("scan-limits").textContent = `单次扫描上限：${parts.join(" / ")}`;
  } else {
    $("scan-limits").textContent = "";
  }
}

function renderDirFiles() {
  const list = $("dir-file-list");
  const blocks = [];
  if (state.dirSubdirs.length) {
    blocks.push(
      state.dirSubdirs
        .map((name) => {
          const full = joinPath(state.dirBrowsePath, name);
          return `<div class="dir-entry"><input type="checkbox" data-dir-check="${esc(full)}"><span data-dir-enter="${esc(full)}">📁 ${esc(name)}</span></div>`;
        })
        .join("")
    );
  }
  if (state.dirFiles.length) {
    blocks.push(
      state.dirFiles
        .map(
          (name) =>
            `<label class="dir-file"><input type="checkbox" data-dir-file="${esc(name)}"><span>${esc(name)}</span></label>`
        )
        .join("")
    );
  }
  if (!blocks.length) {
    list.innerHTML = `<p class="muted">${
      state.dirBrowsePath ? "该目录下没有子目录或可扫描的日志文件" : "请先添加常用目录"
    }</p>`;
  } else {
    list.innerHTML = blocks.join("");
  }
  syncDirSelection();
}

function syncDirSelection() {
  const files = state.dirSelected.size;
  const dirs = state.dirDirsSelected.size;
  const total = state.dirFiles.length + state.dirSubdirs.length;
  const count = files + dirs;
  $("dir-file-count").textContent = `已选 ${files} 个文件 · ${dirs} 个目录`;
  const all = $("dir-file-select-all");
  all.disabled = total === 0;
  all.checked = total > 0 && count === total;
  all.indeterminate = count > 0 && count < total;
  document.querySelectorAll("#dir-file-list input[data-dir-file]").forEach((box) => {
    box.checked = state.dirSelected.has(box.dataset.dirFile);
  });
  document.querySelectorAll("#dir-file-list input[data-dir-check]").forEach((box) => {
    box.checked = state.dirDirsSelected.has(box.dataset.dirCheck);
  });
  $("btn-dir-up").disabled = !state.dirBrowsePath || dirIsRoot(state.dirBrowsePath);
  $("dir-current").textContent = state.dirBrowsePath || "";
  $("dir-current").title = state.dirBrowsePath || "";
}

async function loadDirView(path) {
  const target = (path || "").trim();
  if (!target) {
    state.dirBrowsePath = "";
    state.dirSubdirs = [];
    state.dirFiles = [];
    state.dirSelected.clear();
    state.dirDirsSelected.clear();
    renderDirFiles();
    return true;
  }
  const result = await request(`/api/browse?path=${encodeURIComponent(target)}`);
  if (!result.ok) {
    toast(result.data.error || "目录不可访问");
    return false;
  }
  state.dirBrowsePath = result.data.path;
  state.dirSubdirs = result.data.dirs;
  state.dirFiles = result.data.files;
  state.dirSelected.clear();
  state.dirDirsSelected.clear();
  renderDirFiles();
  return true;
}

async function switchCommonDir() {
  const value = $("dir-root-select").value;
  if (!value) return;
  const result = await request("/api/settings", { json: { log_dir: value } });
  if (!result.ok) return toast(result.data.error || "切换失败");
  applySettings(result.data);
  await loadDirView(result.data.log_dir);
}

async function saveCommonDir(path) {
  const target = (path || state.dirBrowsePath || "").trim();
  if (!target) return toast("请先用「浏览…」选择目录");
  if (dirIsRoot(target)) {
    await loadDirView(target);
    return toast("该目录已在常用目录中");
  }
  const roots = [...state.dirRoots, target];
  const result = await request("/api/settings", { json: { log_dirs: roots, log_dir: target } });
  if (!result.ok) return toast(result.data.error || "保存失败");
  applySettings(result.data);
  toast("已保存为常用目录");
  await loadDirView(result.data.log_dir);
}

async function removeCommonDir() {
  const target = state.dirActiveRoot || $("dir-root-select").value;
  if (!target) return toast("当前没有可移除的常用目录");
  const key = normalizePath(target);
  const roots = state.dirRoots.filter((root) => normalizePath(root) !== key);
  const result = await request("/api/settings", {
    json: { log_dirs: roots, log_dir: roots[0] || "" },
  });
  if (!result.ok) return toast(result.data.error || "移除失败");
  applySettings(result.data);
  toast("已移除该常用目录");
  await loadDirView(result.data.log_dir || "");
}

function dirGoUp() {
  if (!state.dirBrowsePath || dirIsRoot(state.dirBrowsePath)) return;
  return loadDirView(parentPath(state.dirBrowsePath));
}

async function startScan() {
  const payload = {
    mask: $("opt-mask").checked,
    name: $("opt-name").value.trim(),
    formats: ["md", "html", "json"],
  };

  if (!state.dirBrowsePath) return toast("请先进入常用目录");
  const files = [...state.dirSelected].map((name) => joinPath(state.dirBrowsePath, name));
  const paths = [...new Set([...files, ...state.dirDirsSelected])];
  if (!paths.length) return toast("请勾选日志文件或目录");
  payload.paths = paths;

  await submitScan(payload, SCAN_UI);
}

async function uploadAndScan() {
  const files = $("upload-files").files;
  if (!files.length) return toast("请选择文件");
  $(UPLOAD_UI.status).textContent = "上传中…";
  const form = new FormData();
  for (const file of files) form.append("files", file);
  const result = await request("/api/upload", { body: form });
  if (!result.ok) {
    $(UPLOAD_UI.status).textContent = "";
    return toast(result.data.error || "上传失败");
  }
  await submitScan({ paths: result.data.paths, formats: ["md", "html", "json"] }, UPLOAD_UI);
}

async function submitScan(payload, ui) {
  $(ui.status).textContent = "提交中…";
  $(ui.result).classList.add("hidden");
  const result = await request("/api/scan", { json: payload });
  if (result.status === 409) {
    $(ui.status).textContent = "";
    return toast(result.data.error || "已有任务在运行");
  }
  if (!result.ok) {
    $(ui.status).textContent = "";
    return toast(result.data.error || "提交失败");
  }
  state.taskId = result.data.task_id;
  $(ui.progress).classList.remove("hidden");
  $(ui.progress).value = 0;
  await pollTask(result.data.task_id, ui);
}

async function pollTask(taskId, ui) {
  while (true) {
    const result = await request(`/api/tasks/${taskId}`);
    if (!result.ok) {
      $(ui.status).textContent = "任务查询失败";
      return;
    }
    const task = result.data;
    const percent = task.total ? Math.round((task.scanned / task.total) * 100) : 0;
    $(ui.progress).value = percent;
    $(ui.status).textContent = describeTask(task);
    if (task.status === "done" || task.status === "failed") {
      $(ui.progress).classList.add("hidden");
      if (task.status === "failed") {
        $(ui.status).textContent = "扫描失败：" + (task.message || "");
        return;
      }
      renderScanResult(task, ui);
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

function describeTask(task) {
  const statusText = { queued: "排队中", running: "扫描中", done: "完成", failed: "失败" }[task.status] || task.status;
  const progress = task.total ? `${task.scanned}/${task.total}` : "";
  const current = task.current ? ` · ${task.current}` : "";
  return `${statusText} ${progress}${current}`;
}

function renderScanResult(task, ui) {
  $(ui.status).textContent = `完成：${task.findings} 条问题` + (task.severity ? `（最高 ${task.severity}）` : "");
  const formats = ["md", "html", "json"].filter((fmt) => task.reports[fmt]);
  const links =
    `<span class="report-link"><button class="ghost preview-btn" data-task="${esc(task.id)}" data-formats="${formats.join(",")}">预览报告</button></span>` +
    formats
      .map(
        (fmt) =>
          `<span class="report-link"><a href="${downloadUrl(task.id, fmt)}" title="下载 ${fmt.toUpperCase()} 报告">↓ ${fmt.toUpperCase()}</a></span>`
      )
      .join("");
  $(ui.result).classList.remove("hidden");
  $(ui.result).innerHTML = `
    <div><strong>扫描范围：</strong>${esc(task.scope || "")}</div>
    <div><strong>命中问题：</strong>${task.findings} 条${task.severity ? `，最高 ${esc(task.severity)}` : ""}</div>
    <div class="links" style="margin-top:8px">${links || '<span class="muted">未生成报告</span>'}</div>`;
}

/* ---------- 目录浏览 ---------- */
function bindDirModal() {
  $("dir-close").addEventListener("click", () => $("dir-modal").classList.add("hidden"));
  $("dir-go").addEventListener("click", () => guarded(() => openDir($("dir-path").value.trim())));
  $("dir-up").addEventListener("click", () => guarded(() => openDir(parentPath(state.dirCurrent))));
  $("dir-choose").addEventListener("click", () => {
    $("dir-modal").classList.add("hidden");
    guarded(() => selectBrowseDir(state.dirCurrent));
  });
  $("dir-list").addEventListener("click", (event) => {
    const item = event.target.closest("li[data-dir]");
    if (item) guarded(() => openDir(joinPath(state.dirCurrent, item.dataset.dir)));
  });
}

async function selectBrowseDir(path) {
  if (!path) return;
  if (!state.dirRoots.length || isWithinRoot(path)) {
    await loadDirView(path);
    return;
  }
  const ok = await confirmDialog(`目录「${path}」尚未加入常用目录，是否保存并切换？`, {
    title: "保存为常用目录",
    okText: "保存并切换",
  });
  if (!ok) return;
  await saveCommonDir(path);
}

async function loadSettings() {
  const result = await request("/api/settings");
  if (!result.ok) return;
  $("set-keep-days").value = result.data.keep_days;
  applySettings(result.data);
  if (result.data.log_dir) await loadDirView(result.data.log_dir);
  else renderDirFiles();
}

async function saveRetention() {
  const value = Number($("set-keep-days").value);
  if (!Number.isInteger(value) || value < 0) return toast("保留天数必须是非负整数");
  const result = await request("/api/settings", { json: { keep_days: value } });
  if (!result.ok) return toast(result.data.error || "保存失败");
  toast("保留天数已保存");
}

function joinPath(base, name) {
  if (!base) return name;
  const sep = base.includes("\\") ? "\\" : "/";
  return base.endsWith(sep) ? base + name : base + sep + name;
}

function parentPath(path) {
  if (!path) return "";
  const sep = path.includes("\\") ? "\\" : "/";
  const parts = path.split(sep).filter(Boolean);
  parts.pop();
  return path.includes("\\") ? parts.join("\\") : "/" + parts.join("/");
}

async function openDir(path) {
  const result = await request(`/api/browse?scope=any&path=${encodeURIComponent(path || "")}`);
  if (!result.ok) return toast(result.data.error || "目录不可访问");
  state.dirCurrent = result.data.path;
  $("dir-path").value = state.dirCurrent;
  $("dir-list").innerHTML = result.data.dirs
    .map((name) => `<li data-dir="${esc(name)}">📁 ${esc(name)}</li>`)
    .join("");
  $("dir-modal").classList.remove("hidden");
}

/* ---------- 规则 ---------- */
function bindRules() {
  $("rules-tabs").addEventListener("click", (event) => {
    const button = event.target.closest("[data-rule-origin]");
    if (!button || button.dataset.ruleOrigin === state.ruleOrigin) return;
    state.ruleOrigin = button.dataset.ruleOrigin;
    const allowed = new Set(
      state.rules.filter((rule) => ruleOriginOf(rule) === state.ruleOrigin).map((rule) => rule.id)
    );
    state.exportIds = new Set([...state.exportIds].filter((id) => allowed.has(id)));
    renderRuleTable(state.rules);
  });
  $("btn-save-file").addEventListener("click", () => guarded(saveRuleFile));
  $("btn-save-rule").addEventListener("click", () => guarded(saveFormRule));
  $("btn-new-rule").addEventListener("click", () => guarded(startNewRule));
  $("btn-delete-selected").addEventListener("click", () => guarded(deleteSelectedRules));
  $("btn-delete-rule").addEventListener("click", () => guarded(deleteRule));
  $("btn-restore-all").addEventListener("click", () => guarded(restoreAllBuiltin));
  $("btn-restore-rule").addEventListener("click", () => guarded(restoreCurrentRule));
  $("btn-any-add").addEventListener("click", () => appendAnyRow("").focus());
  $("f-tag-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      addTagsFromInput();
      return;
    }
    if (event.key === "Backspace" && !$("f-tag-input").value) {
      const tags = collectTags();
      if (tags.length) renderTagChips(tags.slice(0, -1));
    }
  });
  $("f-tags").addEventListener("click", (event) => {
    const remove = event.target.closest(".tag-item button");
    if (remove) {
      const chip = remove.closest(".tag-item");
      renderTagChips(collectTags().filter((tag) => tag !== chip.dataset.tag));
      return;
    }
    $("f-tag-input").focus();
  });
  document.querySelector(".rules-main").addEventListener("input", clearRuleProblems);
  document.querySelector(".rules-main").addEventListener("change", clearRuleProblems);
  $("rules-search").addEventListener("input", () => renderRuleTable(state.rules));
  $("rules-list").addEventListener("click", async (event) => {
    const tag = event.target.closest(".tag");
    if (tag) {
      $("rules-search").value = tag.dataset.tag;
      renderRuleTable(state.rules);
      return;
    }
    if (event.target.closest("input, .switch")) return;
    const row = event.target.closest("tr[data-id]");
    if (!row) return;
    if (row.dataset.id === state.selectedRuleId) return;
    if (!(await confirmDiscardChanges())) return;
    state.selectedRuleId = row.dataset.id;
    renderRuleTable(state.rules);
    guarded(() => loadRuleIntoForm(row.dataset.id));
  });
  $("rules-list").addEventListener("change", (event) => {
    const toggle = event.target.closest(".rule-toggle");
    if (toggle) {
      guarded(() => toggleRuleEnabled(toggle));
      return;
    }
    const all = event.target.closest(".check-all");
    if (all) {
      visibleRules().forEach((rule) => {
        if (all.checked) state.exportIds.add(rule.id);
        else state.exportIds.delete(rule.id);
      });
      renderRuleTable(state.rules);
      return;
    }
    const box = event.target.closest(".export-check");
    if (!box) return;
    if (box.checked) state.exportIds.add(box.value);
    else state.exportIds.delete(box.value);
    updateExportCount();
  });
}

async function loadRuleList() {
  const result = await request("/api/rules");
  if (!result.ok) return toast(result.data.error || "规则加载失败");
  state.rules = result.data.rules;
  state.builtinSummary = result.data.builtin_summary || null;
  if (state.selectedRuleId && !state.rules.some((rule) => rule.id === state.selectedRuleId)) {
    state.selectedRuleId = "";
  }
  state.exportIds = new Set(
    [...state.exportIds].filter((id) => state.rules.some((rule) => rule.id === id))
  );
  updateRestoreButton();
  renderRuleTable(result.data.rules);
}

function ruleOriginOf(rule) {
  return rule.origin === "builtin" ? "builtin" : "user";
}

function renderRuleTabs() {
  document.querySelectorAll("#rules-tabs [data-rule-origin]").forEach((button) => {
    const origin = button.dataset.ruleOrigin;
    button.classList.toggle("active", origin === state.ruleOrigin);
    const badge = button.querySelector(".tab-count");
    if (badge) {
      badge.textContent = state.rules.filter((rule) => ruleOriginOf(rule) === origin).length;
    }
  });
  $("btn-restore-all").classList.toggle("hidden", state.ruleOrigin !== "builtin");
  renderBuiltinSync();
}

function renderBuiltinSync() {
  const box = $("builtin-sync");
  const summary = state.builtinSummary;
  const show = state.ruleOrigin === "builtin" && summary && summary.baseline > 0;
  box.classList.toggle("hidden", !show);
  if (!show) return;
  const pending = (summary.missing || 0) + (summary.modified || 0);
  box.textContent = pending
    ? `基线 ${summary.baseline} 条 · 缺失 ${summary.missing} 条 · 已修改 ${summary.modified} 条 · 点「恢复默认」同步`
    : `基线 ${summary.baseline} 条 · 已同步`;
}

function visibleRules() {
  const keyword = ($("rules-search").value || "").trim().toLowerCase();
  return state.rules.filter((rule) => {
    if (ruleOriginOf(rule) !== state.ruleOrigin) return false;
    if (!keyword) return true;
    return `${rule.id} ${rule.title} ${(rule.tags || []).join(" ")}`.toLowerCase().includes(keyword);
  });
}

function renderRuleTable(rules) {
  renderRuleTabs();
  const filtered = visibleRules();
  if (!filtered.length) {
    const keyword = ($("rules-search").value || "").trim();
    const empty = keyword
      ? "没有匹配的规则"
      : state.ruleOrigin === "builtin" ? "暂无系统内置规则" : "暂无自定义规则";
    $("rules-list").innerHTML = `<p class="muted">${empty}</p>`;
    updateExportCount();
    return;
  }
  let index = 0;
  const rows = filtered.map((rule) => {
    index += 1;
    const tags = (rule.tags || [])
      .map((tag) => `<button type="button" class="tag tag-c${tagColor(tag)}" data-tag="${esc(tag)}">${esc(tag)}</button>`)
      .join("");
    const badges = rule.modified
      ? `<span class="rule-badge rule-badge-dirty">已修改</span>`
      : "";
    return `
    <tr class="clickable${rule.id === state.selectedRuleId ? " active" : ""}" data-id="${esc(rule.id)}">
      <td><input type="checkbox" class="export-check" value="${esc(rule.id)}"${state.exportIds.has(rule.id) ? " checked" : ""}></td>
      <td class="rule-name" title="${esc(rule.id)}"><div class="rule-title"><span class="rule-index">${index}</span>${badges}${esc(rule.title)}</div>${tags ? `<div class="tag-list">${tags}</div>` : ""}</td>
      <td><span class="sev sev-${esc(rule.severity)}">${esc(rule.severity)}</span></td>
      <td><label class="switch" title="参与扫描"><input type="checkbox" class="rule-toggle" data-id="${esc(rule.id)}"${rule.enabled ? " checked" : ""}><span></span></label></td>
    </tr>`;
  }).join("");
  $("rules-list").innerHTML = `
    <table>
      <thead><tr><th><input type="checkbox" class="check-all"></th><th>规则</th><th>级别</th><th>启用</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  updateExportCount();
}

async function restoreBuiltinRule(ruleId) {
  const rule = state.rules.find((item) => item.id === ruleId);
  const label = rule ? rule.title : ruleId;
  const ok = await confirmDialog(`确定将「${label}」恢复为默认规则？当前修改将被覆盖。`, {
    title: "恢复默认规则",
    okText: "恢复默认",
  });
  if (!ok) return;
  const result = await request(`/api/rules/${encodeURIComponent(ruleId)}/restore`, { method: "POST" });
  if (!result.ok) return toast(result.data.error || "恢复失败");
  toast("已恢复默认");
  await loadRuleList();
  if ($("f-id").value.trim() === ruleId) guarded(() => loadRuleIntoForm(ruleId));
}

function updateRestoreButton() {
  const ruleId = ($("f-id").value || "").trim();
  const rule = state.rules.find((item) => item.id === ruleId);
  $("btn-restore-rule").classList.toggle("hidden", !rule || rule.origin !== "builtin");
}

async function restoreCurrentRule() {
  const ruleId = ($("f-id").value || "").trim();
  if (!ruleId) return toast("请先在左侧选择要恢复的规则");
  await restoreBuiltinRule(ruleId);
}

async function restoreAllBuiltin() {
  const summary = state.builtinSummary || { baseline: 0, missing: 0, modified: 0 };
  const missing = summary.missing || 0;
  const modified = summary.modified || 0;
  if (!missing && !modified) return toast("内置规则均已同步");
  const dirty = state.rules.filter((rule) => rule.origin === "builtin" && rule.modified);
  const names = dirty.map((rule) => `「${rule.title}」`).join("、");
  const parts = [];
  if (missing) parts.push(`补齐 ${missing} 条缺失的内置规则`);
  if (modified) {
    parts.push(`重置 ${modified} 条已修改的内置规则${names ? `：${names}` : ""}`);
  }
  const ok = await confirmDialog(
    `将${parts.join("，")}。已修改的内容将被覆盖，自定义规则不受影响。`,
    { title: "同步内置规则", okText: "同步", danger: modified > 0 }
  );
  if (!ok) return;
  const result = await request("/api/rules/restore-builtin", { method: "POST" });
  if (!result.ok) return toast(result.data.error || "恢复失败");
  const restored = new Set(result.data.restored || []);
  toast(`已同步 ${restored.size} 条内置规则`);
  await loadRuleList();
  const currentId = ($("f-id").value || "").trim();
  if (restored.has(currentId)) guarded(() => loadRuleIntoForm(currentId));
}

async function toggleRuleEnabled(toggle) {
  const ruleId = toggle.dataset.id;
  const enabled = toggle.checked;
  const result = await request(`/api/rules/${encodeURIComponent(ruleId)}/enabled`, {
    method: "PATCH",
    json: { enabled },
  });
  if (!result.ok) {
    toggle.checked = !enabled;
    return toast(result.data.error || "切换失败");
  }
  const rule = state.rules.find((item) => item.id === ruleId);
  if (rule) rule.enabled = enabled;
  toast(enabled ? "已启用" : "已停用");
}

function renderAnyRows(values) {
  const list = $("f-any-list");
  list.innerHTML = "";
  (values && values.length ? values : [""]).forEach((value) => appendAnyRow(value));
}

function tagColor(tag) {
  let hash = 0;
  for (const char of String(tag)) hash = (hash * 31 + char.codePointAt(0)) % 8;
  return hash;
}

function collectTags() {
  return [...document.querySelectorAll("#f-tags .tag-item")].map((chip) => chip.dataset.tag);
}

function renderTagChips(values) {
  const box = $("f-tags");
  box.querySelectorAll(".tag-item").forEach((chip) => chip.remove());
  const input = $("f-tag-input");
  const seen = new Set();
  (values || []).forEach((value) => {
    const tag = String(value).trim().toLowerCase();
    if (!tag || seen.has(tag)) return;
    seen.add(tag);
    const chip = document.createElement("span");
    chip.className = `tag-item tag-c${tagColor(tag)}`;
    chip.dataset.tag = tag;
    chip.innerHTML = `${esc(tag)}<button type="button" title="移除">×</button>`;
    box.insertBefore(chip, input);
  });
}

function addTagsFromInput() {
  const input = $("f-tag-input");
  if (!input.value.trim()) return;
  const values = input.value.split(/[,，]/);
  input.value = "";
  renderTagChips([...collectTags(), ...values]);
}

function appendAnyRow(value = "") {
  const row = document.createElement("div");
  row.className = "any-row";
  const input = document.createElement("input");
  input.type = "text";
  input.className = "any-input";
  input.value = value;
  input.placeholder = "如 java.lang.OutOfMemoryError";
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "ghost any-remove";
  remove.textContent = "×";
  remove.title = "删除这一行";
  remove.addEventListener("click", () => {
    row.remove();
    if (!$("f-any-list").querySelector(".any-row")) appendAnyRow("");
  });
  row.append(input, remove);
  $("f-any-list").append(row);
  return input;
}

function collectAny() {
  return Array.from(document.querySelectorAll("#f-any-list .any-input"))
    .map((element) => element.value.trim())
    .filter(Boolean);
}

async function loadRuleFile(name) {
  if (!name) return;
  const result = await request(`/api/rules/file?name=${encodeURIComponent(name)}`);
  if (!result.ok) return toast(result.data.error || "读取失败");
  $("rule-content").value = result.data.content;
}

function renderProblems(problems) {
  if (!problems || !problems.length) return '<p class="muted">校验通过，没有发现问题。</p>';
  return "<ul>" + problems.map((problem) => {
    const target = [problem.rule_id, problem.field].filter(Boolean).join(".");
    return `<li><strong>${esc(problem.level)}</strong> ${esc(target)}：${esc(problem.message)}</li>`;
  }).join("") + "</ul>";
}

function clearRuleProblems() {
  const box = $("rules-problems");
  clearTimeout(box._timer);
  box.innerHTML = "";
}

function showRuleProblems(message) {
  const box = $("rules-problems");
  clearTimeout(box._timer);
  box.innerHTML = `<div class="result">${message}</div>`;
}

function formatTime(value) {
  if (!value) return "—";
  const moment = new Date(value);
  if (Number.isNaN(moment.getTime())) return value;
  const pad = (num) => String(num).padStart(2, "0");
  return `${moment.getFullYear()}-${pad(moment.getMonth() + 1)}-${pad(moment.getDate())} ` +
    `${pad(moment.getHours())}:${pad(moment.getMinutes())}:${pad(moment.getSeconds())}`;
}

function showRuleTimes(data) {
  if (!data) {
    $("rule-times").textContent = "";
    return;
  }
  $("rule-times").textContent =
    `创建 ${formatTime(data.created_at)} · 最后修改 ${formatTime(data.updated_at)}`;
}

async function refreshRuleTimes(ruleId) {
  const result = await request(`/api/rules/${encodeURIComponent(ruleId)}`);
  if (result.ok) showRuleTimes(result.data);
}

async function saveRuleFile() {
  if (!state.selectedRuleId) return toast("请先保存规则，再编辑 YAML");
  const name = `${state.selectedRuleId}.yaml`;
  const result = await request("/api/rules/file", {
    json: { name, content: $("rule-content").value },
  });
  if (!result.ok) {
    showRuleProblems(renderProblems(result.data.problems || []));
    return toast(result.data.error || "保存失败");
  }
  clearRuleProblems();
  toast("已保存");
  await loadRuleList();
  await refreshRuleTimes(state.selectedRuleId);
  markFormClean();
}

function captureFormState() {
  return JSON.stringify({
    id: $("f-id").value,
    title: $("f-title").value,
    severity: $("f-severity").value,
    tags: collectTags(),
    any: collectAny(),
    within: $("f-within").value,
    threshold: $("f-threshold").value,
    context: $("f-context").value,
    explain: $("f-explain").value,
    action: $("f-action").value,
  });
}

function markFormClean() {
  state.formSnapshot = captureFormState();
}

function hasUnsavedChanges() {
  return state.formSnapshot !== null && state.formSnapshot !== captureFormState();
}

async function confirmDiscardChanges() {
  if (!hasUnsavedChanges()) return true;
  return confirmDialog("当前修改尚未保存，确定放弃并切换？", {
    title: "未保存的修改",
    okText: "放弃并切换",
    danger: true,
  });
}

async function loadRuleIntoForm(ruleId) {
  clearRuleProblems();
  const result = await request(`/api/rules/${encodeURIComponent(ruleId)}`);
  if (!result.ok) return toast(result.data.error || "规则不存在");
  showRuleTimes(result.data);
  const rule = result.data.rule;
  $("f-id").value = rule.id;
  $("f-title").value = rule.title;
  $("f-severity").value = rule.severity;
  renderTagChips(rule.tags || []);
  $("f-tag-input").value = "";
  renderAnyRows(rule.match.any || []);
  $("f-within").value = rule.match.within || "";
  $("f-threshold").value = rule.match.threshold || "";
  $("f-context").value = rule.match.context || "";
  $("f-explain").value = rule.explain || "";
  $("f-action").value = rule.action || "";
  await loadRuleFile(result.data.file);
  markFormClean();
  updateRestoreButton();
}

async function startNewRule() {
  if (!(await confirmDiscardChanges())) return;
  state.selectedRuleId = "";
  renderRuleTable(state.rules);
  clearRuleProblems();
  showRuleTimes(null);
  $("f-id").value = "";
  $("f-title").value = "";
  $("f-severity").value = "medium";
  renderTagChips([]);
  $("f-tag-input").value = "";
  $("rule-content").value = "";
  renderAnyRows([]);
  $("f-within").value = "";
  $("f-threshold").value = "";
  $("f-context").value = "";
  $("f-explain").value = "";
  $("f-action").value = "";
  $("f-id").focus();
  markFormClean();
  updateRestoreButton();
}

async function saveFormRule() {
  const match = { any: collectAny() };
  if ($("f-within").value.trim()) match.within = $("f-within").value.trim();
  if ($("f-threshold").value.trim()) match.threshold = Number($("f-threshold").value);
  if ($("f-context").value.trim()) match.context = Number($("f-context").value);

  const existing = state.rules.find((item) => item.id === $("f-id").value.trim());
  const tags = collectTags();
  const rule = {
    title: $("f-title").value.trim(),
    severity: $("f-severity").value,
    tags,
    match,
    explain: $("f-explain").value.trim(),
    action: $("f-action").value.trim(),
    enabled: existing ? existing.enabled : true,
  };
  const currentId = $("f-id").value.trim();
  const result = currentId
    ? await request(`/api/rules/${encodeURIComponent(currentId)}`, { method: "PUT", json: { rule } })
    : await request("/api/rules", { json: { rule } });
  if (!result.ok) {
    showRuleProblems(renderProblems(result.data.problems || []));
    return toast(result.data.error || "保存失败");
  }
  clearRuleProblems();
  toast("规则已保存");
  rule.id = result.data.id || rule.id;
  $("f-id").value = rule.id;
  state.selectedRuleId = rule.id;
  if (!currentId) state.ruleOrigin = "user";
  await loadRuleList();
  await refreshRuleTimes(rule.id);
  markFormClean();
}

/* ---------- 导入导出 ---------- */
function bindTransfer() {
  $("btn-import").addEventListener("click", () => openImportModal());
  $("import-close").addEventListener("click", closeImportModal);
  $("import-cancel").addEventListener("click", closeImportModal);
  $("btn-import-confirm").addEventListener("click", () => guarded(importRules));
  $("btn-export").addEventListener("click", () => guarded(exportRules));
}

function openImportModal() {
  $("import-file").value = "";
  $("import-result").innerHTML = "";
  $("import-modal").classList.remove("hidden");
}

function closeImportModal() {
  $("import-modal").classList.add("hidden");
}

const IMPORT_BATCH_SIZE = 20;

async function importRules() {
  const files = Array.from($("import-file").files || []);
  if (!files.length) return toast("请选择要导入的文件");
  const strategy = $("import-strategy").value;
  const totals = { added: [], skipped: [], failed: [], files: [] };
  const controls = ["btn-import", "btn-import-confirm", "import-close", "import-cancel", "btn-save-rule", "btn-delete-rule", "btn-save-file"];
  controls.forEach((id) => { $(id).disabled = true; });
  state.importing = true;
  $("import-result").innerHTML = `<div class="muted">正在导入 0/${files.length}</div>`;

  try {
    for (let start = 0; start < files.length; start += IMPORT_BATCH_SIZE) {
      const batch = files.slice(start, start + IMPORT_BATCH_SIZE);
      const form = new FormData();
      batch.forEach((file) => form.append("files", file));
      form.append("strategy", strategy);
      $("import-result").innerHTML = `<div class="muted">正在导入 ${start}/${files.length}</div>`;

      const result = await request("/api/rules/import", { body: form });
      if (result.status === 409) {
        totals.failed.push({ id: "导入", reason: result.data.error || "已有导入正在进行" });
        break;
      }
      if (!result.ok) {
        totals.failed.push({
          id: `批次 ${start + 1}-${start + batch.length}`,
          reason: result.data.error || "请求失败",
        });
        continue;
      }
      totals.added.push(...result.data.added);
      totals.skipped.push(...result.data.skipped);
      totals.failed.push(...result.data.failed);
      totals.files.push(...(result.data.files || []));
    }

    $("import-file").value = "";
    $("import-result").innerHTML = renderImportResult(totals);
    toast("导入完成");
    await loadRuleList();
    const addedIds = new Set(totals.added);
    const known = state.rules.filter((rule) => addedIds.has(rule.id));
    if (known.length && !known.some((rule) => ruleOriginOf(rule) === state.ruleOrigin)) {
      state.ruleOrigin = ruleOriginOf(known[0]);
      renderRuleTable(state.rules);
    }
    if (!totals.failed.length) closeImportModal();
  } finally {
    state.importing = false;
    controls.forEach((id) => { $(id).disabled = false; });
  }
}

function renderImportResult(data) {
  const detail = (data.files || [])
    .map((item) => `<div>${esc(item.name)}：新增 ${item.added}，跳过 ${item.skipped}，失败 ${item.failed}</div>`)
    .join("");
  return `
    <div class="result">
      <div><strong>合计</strong>：新增 ${data.added.length} 条，跳过 ${data.skipped.length} 条，失败 ${data.failed.length} 条</div>
      ${detail}
      ${data.failed.length ? "<ul>" + data.failed.map((item) => `<li>${esc(item.id)}：${esc(item.reason)}</li>`).join("") + "</ul>" : ""}
    </div>`;
}

function updateExportCount() {
  $("export-count").textContent = `已选 ${state.exportIds.size} 条`;
  $("btn-delete-selected").disabled = state.exportIds.size === 0;
  const all = document.querySelector(".check-all");
  if (!all) return;
  const visible = visibleRules();
  const selected = visible.filter((rule) => state.exportIds.has(rule.id)).length;
  all.checked = visible.length > 0 && selected === visible.length;
  all.indeterminate = selected > 0 && selected < visible.length;
}

function exportRules() {
  const ids = [...state.exportIds];
  if (!ids.length) return toast("请先勾选要导出的规则");
  const url = `/api/rules/export?ids=${encodeURIComponent(ids.join(","))}&token=${encodeURIComponent(TOKEN)}`;
  const link = document.createElement("a");
  link.href = url;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

/* ---------- 回收站 ---------- */
function bindTrash() {
  $("btn-trash-refresh").addEventListener("click", () => guarded(loadTrash));
  $("btn-trash-restore").addEventListener("click", () => guarded(restoreSelectedTrash));
  $("btn-trash-purge").addEventListener("click", () => guarded(purgeSelectedTrash));
  $("trash-list").addEventListener("change", (event) => {
    const all = event.target.closest(".trash-all");
    if (all) {
      document.querySelectorAll(".trash-check").forEach((box) => {
        box.checked = all.checked;
        if (all.checked) state.trashSelected.add(box.value);
        else state.trashSelected.delete(box.value);
      });
      updateTrashCount();
      return;
    }
    const box = event.target.closest(".trash-check");
    if (!box) return;
    if (box.checked) state.trashSelected.add(box.value);
    else state.trashSelected.delete(box.value);
    updateTrashCount();
  });
  $("trash-list").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (button) {
      const entryId = button.dataset.entry;
      if (button.dataset.action === "restore") guarded(() => restoreTrashEntry(entryId, button.dataset.rule));
      else if (button.dataset.action === "purge") guarded(() => purgeTrashEntry(entryId));
      return;
    }
    if (event.target.closest("input")) return;
    const row = event.target.closest("tr[data-entry]");
    if (!row) return;
    state.trashPreviewId = state.trashPreviewId === row.dataset.entry ? "" : row.dataset.entry;
    guarded(loadTrash);
  });
}

function updateTrashCount() {
  const boxes = [...document.querySelectorAll(".trash-check")];
  const selected = boxes.filter((box) => box.checked).length;
  $("trash-count").textContent = `已选 ${selected} 条`;
  $("btn-trash-restore").disabled = selected === 0;
  $("btn-trash-purge").disabled = selected === 0;
  const all = document.querySelector(".trash-all");
  if (all) {
    all.checked = boxes.length > 0 && selected === boxes.length;
    all.indeterminate = selected > 0 && selected < boxes.length;
  }
}

async function restoreSelectedTrash() {
  const ids = [...state.trashSelected];
  if (!ids.length) return toast("请先勾选条目");
  if (!(await confirmDialog(`将选中的 ${ids.length} 条规则还原回规则列表？`, {
    title: "批量还原",
    okText: "还原",
  }))) return;
  let restored = 0;
  let failed = 0;
  for (const entryId of ids) {
    const result = await request(`/api/trash/${encodeURIComponent(entryId)}/restore`, { method: "POST" });
    if (result.ok) restored += 1;
    else failed += 1;
    state.trashSelected.delete(entryId);
  }
  toast(failed ? `已还原 ${restored} 条，失败 ${failed} 条` : `已还原 ${restored} 条`);
  await loadTrash();
  await loadRuleList();
}

async function purgeSelectedTrash() {
  const ids = [...state.trashSelected];
  if (!ids.length) return toast("请先勾选条目");
  if (!(await confirmDialog(`将彻底删除 ${ids.length} 条记录，删除后无法恢复，确定继续？`, {
    title: "彻底删除",
    okText: "彻底删除",
    danger: true,
  }))) return;
  let purged = 0;
  let failed = 0;
  for (const entryId of ids) {
    const result = await request(`/api/trash/${encodeURIComponent(entryId)}`, { method: "DELETE" });
    if (result.ok) purged += 1;
    else failed += 1;
    state.trashSelected.delete(entryId);
  }
  toast(failed ? `已彻底删除 ${purged} 条，失败 ${failed} 条` : `已彻底删除 ${purged} 条`);
  await loadTrash();
}

async function deleteSelectedRules() {
  const ids = [...state.exportIds];
  if (!ids.length) return toast("请先勾选要删除的规则");
  if (!(await confirmDialog(`将选中的 ${ids.length} 条规则移入回收站？`, {
    title: "删除选中规则",
    okText: "移入回收站",
    danger: true,
  }))) return;
  let deleted = 0;
  let failed = 0;
  for (const ruleId of ids) {
    const result = await request(`/api/rules/${encodeURIComponent(ruleId)}`, { method: "DELETE" });
    if (result.ok) deleted += 1;
    else failed += 1;
    state.exportIds.delete(ruleId);
  }
  toast(failed ? `已删除 ${deleted} 条，失败 ${failed} 条` : `已删除 ${deleted} 条`);
  if (ids.includes(state.selectedRuleId)) {
    state.formSnapshot = null;
    await startNewRule();
  }
  await loadRuleList();
  await loadTrash();
}

async function deleteRule() {
  const ruleId = state.selectedRuleId || $("f-id").value.trim();
  if (!ruleId) return toast("请先在左侧选择要删除的规则");
  if (!(await confirmDialog(`将规则 ${ruleId} 移入回收站？`, {
    title: "删除规则",
    okText: "移入回收站",
    danger: true,
  }))) return;
  const result = await request(`/api/rules/${encodeURIComponent(ruleId)}`, { method: "DELETE" });
  if (!result.ok) return toast(result.data.error || "删除失败");
  toast("已移入回收站");
  state.selectedRuleId = "";
  state.formSnapshot = null;
  await loadRuleList();
  await startNewRule();
  await loadTrash();
}

async function loadTrash() {
  const result = await request("/api/trash");
  if (!result.ok) return toast(result.data.error || "回收站加载失败");
  const items = result.data.items || [];
  state.trashSelected = new Set(
    [...state.trashSelected].filter((entryId) => items.some((item) => item.entry_id === entryId))
  );
  if (!items.length) {
    $("trash-list").innerHTML = '<p class="muted">回收站为空</p>';
    updateTrashCount();
    return;
  }
  const rows = items.map((item) => `
    <tr class="trash-row" data-entry="${esc(item.entry_id)}">
      <td><input type="checkbox" class="trash-check" value="${esc(item.entry_id)}"${state.trashSelected.has(item.entry_id) ? " checked" : ""}></td>
      <td><code>${esc(item.rule_id)}</code></td>
      <td>${esc(item.title)}</td>
      <td><span class="sev sev-${esc(item.severity)}">${esc(item.severity)}</span></td>
      <td>${esc(item.files.join(", "))}</td>
      <td>${esc(item.deleted_at)}</td>
      <td><div class="actions">
        <button class="ghost" data-action="restore" data-entry="${esc(item.entry_id)}" data-rule="${esc(item.rule_id)}">还原</button>
        <button class="ghost danger" data-action="purge" data-entry="${esc(item.entry_id)}">彻底删除</button>
      </div></td>
    </tr>
    ${state.trashPreviewId === item.entry_id ? renderTrashPreviewRow(item) : ""}`).join("");
  $("trash-list").innerHTML = `
    <table>
      <thead><tr><th><input type="checkbox" class="trash-all"></th><th>规则 ID</th><th>标题</th><th>级别</th><th>原文件</th><th>删除时间</th><th>操作</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  updateTrashCount();
}

function renderTrashPreviewRow(item) {
  const rule = item.rule || {};
  const match = rule.match || {};
  const conditions = [];
  if (match.any && match.any.length) conditions.push(`any: ${match.any.join("  |  ")}`);
  if (match.all && match.all.length) conditions.push(`all: ${match.all.join("  &  ")}`);
  if (match.within) conditions.push(`within: ${match.within}（threshold: ${match.threshold || 1}）`);
  if (match.context) conditions.push(`context: 前后各 ${match.context} 行`);
  const tags = (rule.tags || [])
    .map((tag) => `<span class="tag tag-c${tagColor(tag)}">${esc(tag)}</span>`)
    .join("");
  return `
    <tr class="trash-preview-row">
      <td colspan="7">
        <div class="trash-preview">
          ${tags ? `<div class="tag-list preview-tags">${tags}</div>` : ""}
          <div><strong>匹配条件</strong><div class="preview-text">${esc(conditions.join("\n") || "—")}</div></div>
          <div><strong>问题说明</strong><div class="preview-text">${esc(rule.explain || "—")}</div></div>
          <div><strong>处理建议</strong><div class="preview-text">${esc(rule.action || "—")}</div></div>
        </div>
      </td>
    </tr>`;
}

async function restoreTrashEntry(entryId, ruleId) {
  if (!(await confirmDialog(`将规则 ${ruleId || entryId} 还原回规则列表？`, {
    title: "还原规则",
    okText: "还原",
  }))) return;
  const result = await request(`/api/trash/${encodeURIComponent(entryId)}/restore`, { method: "POST" });
  if (!result.ok) return toast(result.data.error || "还原失败");
  toast("已还原");
  await loadTrash();
  await loadRuleList();
}

async function purgeTrashEntry(entryId) {
  if (!(await confirmDialog("彻底删除后无法恢复，确定继续？", {
    title: "彻底删除",
    okText: "彻底删除",
    danger: true,
  }))) return;
  const result = await request(`/api/trash/${encodeURIComponent(entryId)}`, { method: "DELETE" });
  if (!result.ok) return toast(result.data.error || "删除失败");
  toast("已彻底删除");
  await loadTrash();
}

/* ---------- 历史报告 ---------- */
function historyFileUrl(id, fmt, inline) {
  return `/api/reports/history/file?name=${encodeURIComponent(`${id}.${fmt}`)}&inline=${inline ? 1 : 0}&token=${encodeURIComponent(TOKEN)}`;
}

function historyZipUrl(ids, fmt) {
  return `/api/reports/history/zip?names=${encodeURIComponent(ids.join(","))}&fmt=${encodeURIComponent(fmt)}&token=${encodeURIComponent(TOKEN)}`;
}

async function loadHistory() {
  const result = await request("/api/reports/history");
  if (!result.ok) return toast(result.data.error || "读取历史报告失败");
  state.historyItems = result.data.items || [];
  renderHistory();
}

function renderHistory() {
  const items = state.historyItems;
  const existing = new Set(items.map((item) => item.id));
  [...state.historySelected].forEach((id) => {
    if (!existing.has(id)) state.historySelected.delete(id);
  });
  if (!items.length) {
    $("history-list").innerHTML = '<p class="muted">暂无历史报告</p>';
    syncHistorySelection();
    return;
  }
  $("history-list").innerHTML = items
    .map((item) => {
      const formats = item.formats.length ? item.formats : ["html"];
      const downloads = formats
        .map((fmt) => `<a class="btn-like" href="${historyFileUrl(item.id, fmt, false)}">${fmt.toUpperCase()}</a>`)
        .join(" ");
      return `<div class="history-row">
        <label class="history-check"><input type="checkbox" data-history-check="${esc(item.id)}"></label>
        <div class="history-main">
          <div class="history-title">${esc(item.scope || item.id)}</div>
          <div class="muted">${esc(item.generated_at || "")} · 命中 ${item.findings} 条</div>
        </div>
        <div class="history-actions">
          <button class="ghost" data-history-act="preview" data-history-id="${esc(item.id)}">预览</button>
          ${downloads}
          <button class="ghost danger" data-history-act="delete" data-history-id="${esc(item.id)}">删除</button>
        </div>
      </div>`;
    })
    .join("");
  syncHistorySelection();
}

function syncHistorySelection() {
  const total = state.historyItems.length;
  const count = state.historySelected.size;
  $("history-count").textContent = `已选 ${count} 条`;
  $("btn-history-download").disabled = count === 0;
  $("btn-history-delete").disabled = count === 0;
  const all = $("history-select-all");
  all.checked = total > 0 && count === total;
  all.indeterminate = count > 0 && count < total;
  document.querySelectorAll("#history-list input[data-history-check]").forEach((box) => {
    box.checked = state.historySelected.has(box.dataset.historyCheck);
  });
}

function findHistory(id) {
  return state.historyItems.find((item) => item.id === id);
}

function openHistoryPreview(id) {
  const item = findHistory(id);
  if (!item) return;
  const formats = item.formats.length ? item.formats : ["html"];
  $("preview-title").textContent = `报告预览 · ${item.scope || item.id}`;
  $("preview-downloads").innerHTML = formats
    .map((fmt) => `<a class="btn-like" href="${historyFileUrl(item.id, fmt, false)}">下载 ${fmt.toUpperCase()}</a>`)
    .join("");
  $("preview-frame").src = formats.includes("html") ? historyFileUrl(item.id, "html", true) : "about:blank";
  $("preview-modal").classList.remove("hidden");
}

async function deleteHistory(id) {
  const item = findHistory(id);
  const ok = await confirmDialog(
    `将删除「${item ? item.scope || item.id : id}」的全部报告文件，确定继续？`,
    { title: "删除历史报告", okText: "删除", danger: true }
  );
  if (!ok) return;
  const result = await request(`/api/reports/history?name=${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!result.ok) return toast(result.data.error || "删除失败");
  toast("已删除");
  await loadHistory();
}

async function deleteHistorySelected() {
  const ids = [...state.historySelected];
  if (!ids.length) return toast("请先勾选报告");
  const ok = await confirmDialog(
    `将删除选中 ${ids.length} 份报告的全部文件，且不可恢复，确定继续？`,
    { title: "批量删除历史报告", okText: "删除", danger: true }
  );
  if (!ok) return;
  const result = await request(
    `/api/reports/history?names=${encodeURIComponent(ids.join(","))}`,
    { method: "DELETE" }
  );
  if (!result.ok) return toast(result.data.error || "删除失败");
  toast(`已删除 ${result.data.removed} 个文件`);
  state.historySelected.clear();
  await loadHistory();
}

function openHistoryDownload() {
  const count = state.historySelected.size;
  if (!count) return toast("请先勾选报告");
  $("history-download-message").textContent = `已选 ${count} 份报告，选择要打包下载的格式：`;
  $("history-download-modal").classList.remove("hidden");
}

function closeHistoryDownload() {
  $("history-download-modal").classList.add("hidden");
}

async function downloadHistorySelected(fmt) {
  const ids = [...state.historySelected];
  if (!ids.length) return toast("请先勾选报告");
  const response = await fetch(historyZipUrl(ids, fmt), {
    headers: { "X-Logsop-Token": TOKEN },
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    return toast((data && data.error) || "所选报告没有该格式的文件");
  }
  const disposition = response.headers.get("content-disposition") || "";
  const matched = disposition.match(/filename="?([^";]+)"?/);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = matched ? matched[1] : "logsop-reports.zip";
  anchor.click();
  URL.revokeObjectURL(url);
  toast(`已打包 ${ids.length} 份报告的 ${fmt.toUpperCase()} 文件`);
}

function bindHistory() {
  $("btn-save-retention").addEventListener("click", () => guarded(saveRetention));
  $("btn-history-download").addEventListener("click", openHistoryDownload);
  $("history-download-cancel").addEventListener("click", closeHistoryDownload);
  $("history-download-modal").addEventListener("click", (event) => {
    if (event.target === $("history-download-modal")) return closeHistoryDownload();
    const button = event.target.closest("button[data-history-fmt]");
    if (!button) return;
    closeHistoryDownload();
    guarded(() => downloadHistorySelected(button.dataset.historyFmt));
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("history-download-modal").classList.contains("hidden")) closeHistoryDownload();
  });
  $("btn-history-delete").addEventListener("click", () => guarded(deleteHistorySelected));
  $("history-select-all").addEventListener("change", (event) => {
    state.historySelected.clear();
    if (event.target.checked) state.historyItems.forEach((item) => state.historySelected.add(item.id));
    syncHistorySelection();
  });
  $("history-list").addEventListener("change", (event) => {
    const box = event.target.closest("input[data-history-check]");
    if (!box) return;
    if (box.checked) state.historySelected.add(box.dataset.historyCheck);
    else state.historySelected.delete(box.dataset.historyCheck);
    syncHistorySelection();
  });
  $("history-list").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-history-act]");
    if (button) {
      const id = button.dataset.historyId;
      if (button.dataset.historyAct === "preview") openHistoryPreview(id);
      if (button.dataset.historyAct === "delete") guarded(() => deleteHistory(id));
      return;
    }
    if (event.target.closest(".history-check")) return;
    const row = event.target.closest(".history-row");
    if (!row) return;
    const box = row.querySelector("input[data-history-check]");
    if (!box) return;
    box.checked = !box.checked;
    if (box.checked) state.historySelected.add(box.dataset.historyCheck);
    else state.historySelected.delete(box.dataset.historyCheck);
    syncHistorySelection();
  });
}

/* ---------- 启动 ---------- */
async function init() {
  window.addEventListener("beforeunload", (event) => {
    if (!state.importing) return;
    event.preventDefault();
    event.returnValue = "";
  });
  bindTabs();
  bindTheme();
  bindFilePicker();
  bindPreview();
  bindConfirm();
  bindScan();
  bindDirModal();
  bindRules();
  bindTransfer();
  bindTrash();
  bindHistory();
  renderAnyRows([]);
  guarded(loadSettings);
  guarded(async () => {
    const health = await request("/api/health");
    if (health.ok && health.data) $("version").textContent = "v" + health.data.version;
  });
  guarded(loadRuleList).then(() => markFormClean());
}

init();
