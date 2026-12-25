const state = {
  system: null,
  apps: [],
  runs: [],
  activeRunId: null,
  pollTimer: null,
  currentAppDetail: null,
  qrKind: "apk",
};

const $ = (id) => document.getElementById(id);

function showToast(msg, ms = 3200) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add("hidden"), ms);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  }
  return data;
}

function fmtBytes(n) {
  if (!n) return "0 KB";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function openModal(id) { $(id).classList.remove("hidden"); }
function closeModal(id) { $(id).classList.add("hidden"); }

document.querySelectorAll("[data-close]").forEach((btn) => {
  btn.addEventListener("click", () => closeModal(btn.dataset.close));
});

// ---- Load System Status & Apps ----
async function refreshAll() {
  try {
    const [sys, appsRes, runsRes] = await Promise.all([
      api("/api/system/status"),
      api("/api/apps"),
      api("/api/runs"),
    ]);
    state.system = sys;
    state.apps = appsRes.apps || [];
    state.runs = runsRes.runs || [];
    renderStatus();
    renderApps();
    renderHistory();
  } catch (err) {
    showToast(`Lỗi tải hệ thống: ${err.message}`);
  }
}

function renderStatus() {
  const sys = state.system;
  if (!sys) return;

  const pillAi = $("pillAi");
  if (sys.ai.configured) {
    pillAi.className = "status-pill ok";
    pillAi.textContent = `🤖 AI Cách 1: ${sys.ai.provider} (${sys.ai.model})`;
  } else {
    pillAi.className = "status-pill warn";
    pillAi.textContent = "🤖 AI Cách 1: Chưa dán API Key (vào Cài đặt)";
  }

  const pillSdk = $("pillSdk");
  if (sys.android_toolchain.ready) {
    pillSdk.className = "status-pill ok";
    pillSdk.textContent = `📱 Android APK: Sẵn sàng (API ${sys.android_toolchain.platform_api})`;
  } else {
    pillSdk.className = "status-pill warn";
    pillSdk.textContent = "📱 Android APK: Thiếu SDK cục bộ";
  }

  const pillUrl = $("pillUrl");
  const pref = sys.tunnel.preferred_base_url || sys.tunnel.lan_url;
  const cfSynced = sys.tunnel.worker_public_url && sys.tunnel.kv_sync_status === "synced";
  pillUrl.className = cfSynced ? "status-pill status-pill-wide ok" : "status-pill status-pill-wide";
  pillUrl.innerHTML = `<span>🌐 Địa chỉ dùng chung Web/APK: <strong>${pref}</strong></span>` +
    `<button class="btn btn-sm btn-ghost" id="btnCopyBaseUrl">Copy</button>`;
  $("btnCopyBaseUrl").onclick = () => {
    navigator.clipboard.writeText(pref);
    showToast("Đã copy địa chỉ máy chủ!");
  };
}

function renderApps() {
  const grid = $("appGrid");
  $("appCountChip").textContent = `${state.apps.length} ứng dụng`;

  if (!state.apps.length) {
    grid.innerHTML = `<div class="detail-card"><p class="muted">Chưa có ứng dụng nào. Bấm <strong>+ Tạo App Mới</strong> để tạo ứng dụng đầu tiên!</p></div>`;
    return;
  }

  grid.innerHTML = state.apps.map((a) => {
    const modeLabel = a.source_mode === "api_icm" ? "Cách 1: AI API" : "Cách 3: Antigravity";
    const statusBadge = a.status === "ready"
      ? `<span class="badge badge-ok">Web + CSDL riêng</span>`
      : a.status === "skeleton"
        ? `<span class="badge badge-warn">Chờ Antigravity xây</span>`
        : `<span class="badge badge-err">Lỗi nạp</span>`;
    const apkBadge = a.apk_ready
      ? `<span class="badge badge-accent">📱 APK sẵn sàng (${fmtBytes(a.apk_size_bytes)})</span>`
      : `<span class="badge">📱 Chưa build APK</span>`;

    return `
      <article class="app-card">
        <div class="app-card-top">
          <div class="app-icon" style="background:${a.color || "#6366f1"}">${a.icon || "🧩"}</div>
          <div>
            <h3 class="app-title">${a.name}</h3>
            <div class="app-slug">/apps/${a.slug}/ • ${modeLabel}</div>
          </div>
        </div>
        <p class="app-desc">${a.description || "Ứng dụng độc lập trong Super App AI."}</p>
        <div class="badges">${statusBadge}${apkBadge}</div>
        <div class="app-card-actions">
          ${a.status === "ready"
            ? `<a class="btn btn-primary btn-sm" href="/apps/${a.slug}/" target="_blank">🚀 Mở Web</a>`
            : `<button class="btn btn-ghost btn-sm" disabled>Chưa sẵn sàng</button>`}
          <button class="btn btn-ghost btn-sm" onclick="openAppDetail('${a.slug}')">📱 APK & Chi tiết</button>
        </div>
      </article>
    `;
  }).join("");
}

function renderHistory() {
  const el = $("historyList");
  if (!state.runs.length) {
    el.innerHTML = `<div class="empty-inline">Chưa có phiên tạo app tự động nào bằng Cách 1.</div>`;
    return;
  }
  el.innerHTML = state.runs.slice(0, 6).map((r) => {
    const cls = r.status === "completed" ? "badge-ok" : r.status === "failed" ? "badge-err" : "badge-accent";
    return `
      <div class="history-item">
        <div>
          <strong>${r.app_name || r.slug}</strong> <span class="muted">(${r.engine})</span>
          <div class="muted">${r.prompt.slice(0, 95)}${r.prompt.length > 95 ? "..." : ""}</div>
        </div>
        <div style="display:flex;align-items:center;gap:8px">
          <span class="badge ${cls}">${r.status}</span>
          <button class="btn btn-sm btn-ghost" onclick="inspectRun('${r.id}')">Xem bước ICM</button>
        </div>
      </div>
    `;
  }).join("");
}

// ---- Live ICM Pipeline Tracker ----
function renderRunTracker(run) {
  $("icmTracker").classList.remove("hidden");
  $("trackerTitle").textContent = `${run.app_name} (/apps/${run.slug}/) — ${run.status.toUpperCase()}`;
  const icons = { pending: "⏳", running: "⚡", done: "✅", failed: "❌" };
  $("trackerSteps").innerHTML = (run.steps || []).map((s) => `
    <div class="step-card ${s.status}">
      <div class="step-title"><span>${s.title}</span><span>${icons[s.status] || ""}</span></div>
      <div class="step-note">${s.note || "Đang chờ bước trước đạt kiểm tra..."}</div>
    </div>
  `).join("");

  const errBox = $("trackerError");
  if (run.error_message) {
    errBox.textContent = run.error_message;
    errBox.classList.remove("hidden");
  } else {
    errBox.classList.add("hidden");
  }
}

window.inspectRun = async (runId) => {
  const run = await api(`/api/runs/${runId}`);
  renderRunTracker(run);
};

function startPollingRun(runId) {
  state.activeRunId = runId;
  clearInterval(state.pollTimer);
  const tick = async () => {
    try {
      const run = await api(`/api/runs/${runId}`);
      renderRunTracker(run);
      if (run.status !== "running") {
        clearInterval(state.pollTimer);
        await refreshAll();
        if (run.status === "completed") {
          showToast(`🎉 Đã xây xong "${run.app_name}" và ghim lên Màn hình chính!`);
        }
      }
    } catch (_) {}
  };
  tick();
  state.pollTimer = setInterval(tick, 1800);
}

$("btnCloseTracker").onclick = () => $("icmTracker").classList.add("hidden");

// ---- Create Modal (Mode 1 & Mode 3) ----
$("btnOpenCreate").onclick = () => {
  $("m3ResultBox").classList.add("hidden");
  openModal("modalCreate");
};

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    const isM1 = tab.dataset.tab === "mode1";
    $("panelMode1").classList.toggle("hidden", !isM1);
    $("panelMode3").classList.toggle("hidden", isM1);
  });
});

$("btnRunMode1").onclick = async () => {
  const name = $("m1Name").value.trim();
  const prompt = $("m1Prompt").value.trim();
  const build_mobile_apk = $("m1BuildApk").checked;
  if (!name || !prompt) return showToast("Vui lòng nhập tên app và mô tả yêu cầu.");

  const btn = $("btnRunMode1");
  btn.disabled = true;
  try {
    const res = await api("/api/apps/create-via-api", {
      method: "POST",
      body: JSON.stringify({ name, prompt, build_mobile_apk }),
    });
    closeModal("modalCreate");
    $("m1Name").value = "";
    $("m1Prompt").value = "";
    startPollingRun(res.run.id);
    showToast("Đã khởi chạy quy trình 6 bước ICM Architect!");
  } catch (err) {
    showToast(err.message, 5000);
  } finally {
    btn.disabled = false;
  }
};

$("btnRunMode3").onclick = async () => {
  const name = $("m3Name").value.trim();
  const prompt = $("m3Prompt").value.trim();
  const icon = $("m3Icon").value.trim() || "✨";
  const color = $("m3Color").value || "#6366f1";
  if (!name || !prompt) return showToast("Vui lòng nhập tên app và mô tả yêu cầu.");

  try {
    const res = await api("/api/apps/scaffold-antigravity", {
      method: "POST",
      body: JSON.stringify({ name, prompt, icon, color, has_mobile: true }),
    });
    $("m3PromptText").textContent = res.antigravity_prompt;
    $("m3ResultBox").classList.remove("hidden");
    await refreshAll();
    showToast("Đã tạo khung ICM! Hãy Copy Prompt gửi Antigravity.");
  } catch (err) {
    showToast(err.message);
  }
};

$("btnCopyM3Prompt").onclick = () => {
  navigator.clipboard.writeText($("m3PromptText").textContent);
  showToast("Đã copy Prompt chuẩn ICM cho Antigravity!");
};

// ---- App Inspector Modal ----
window.openAppDetail = async (slug) => {
  try {
    const d = await api(`/api/apps/${slug}`);
    state.currentAppDetail = d;
    state.qrKind = d.apk_ready ? "apk" : "web";

    $("detailIcon").textContent = d.icon || "🧩";
    $("detailIcon").style.background = d.color || "#6366f1";
    $("detailName").textContent = d.name;
    $("detailSlug").textContent = `slug: ${d.slug} • v${d.version}`;
    $("detailDesc").textContent = d.description || "";
    $("detailOpenWeb").href = d.web_path;
    $("detailApkUrl").value = d.web_public_url;

    const dl = $("detailDownloadApk");
    if (d.apk_ready) {
      dl.href = d.apk_download_path;
      dl.classList.remove("hidden");
      $("detailApkMeta").innerHTML = `✅ Đã có file <code>${d.slug}.apk</code> (${fmtBytes(d.apk_size_bytes)}) — build lúc ${d.apk_built_at}`;
    } else {
      dl.classList.add("hidden");
      $("detailApkMeta").innerHTML = `⚠️ Chưa có file <code>.apk</code>. Bấm <strong>Build APK</strong> để biên dịch trực tiếp bằng Android SDK trên máy.`;
    }

    updateDetailQr();

    $("detailDbPath").textContent = d.db_path;
    $("detailDbSize").textContent = fmtBytes(d.db_size_bytes);
    $("detailDbTables").innerHTML = (d.db_tables || []).length
      ? d.db_tables.map((t) => `<span class="badge badge-ok">${t.table} (${t.rows} dòng)</span>`).join("")
      : `<span class="muted">Chưa có bảng dữ liệu.</span>`;

    $("detailIcmFolders").innerHTML = Object.entries(d.icm_folders || {}).map(([k, ok]) =>
      `<span class="badge ${ok ? "badge-ok" : "badge-warn"}">${ok ? "✅" : "○"} ${k}</span>`
    ).join("") + (d.has_standalone_deploy ? `<span class="badge badge-accent">☁️ Dockerfile + render.yaml</span>` : "");

    openModal("modalApp");
  } catch (err) {
    showToast(`Không mở được chi tiết app: ${err.message}`);
  }
};

function updateDetailQr() {
  const d = state.currentAppDetail;
  if (!d) return;
  const ts = Date.now();
  $("detailQrImg").src = `/api/apps/${d.slug}/qr.png?kind=${state.qrKind}&t=${ts}`;
  $("detailQrLabel").textContent = state.qrKind === "apk"
    ? `Quét QR tải ${d.slug}.apk cài trên Android`
    : `Quét QR mở Web App ${d.name} trên điện thoại`;
}

$("btnQrApk").onclick = () => { state.qrKind = "apk"; updateDetailQr(); };
$("btnQrWeb").onclick = () => { state.qrKind = "web"; updateDetailQr(); };

$("btnBuildApk").onclick = async () => {
  const d = state.currentAppDetail;
  if (!d) return;
  const btn = $("btnBuildApk");
  btn.disabled = true;
  btn.textContent = "⏳ Đang biên dịch .APK...";
  try {
    const target_url = $("detailApkUrl").value.trim();
    const res = await api(`/api/apps/${d.slug}/build-apk`, {
      method: "POST",
      body: JSON.stringify({ target_url }),
    });
    if (!res.ok) throw new Error(res.error || "Build APK thất bại.");
    showToast(`✅ Build thành công ${d.slug}.apk (${fmtBytes(res.size_bytes)})!`);
    await refreshAll();
    await openAppDetail(d.slug);
  } catch (err) {
    showToast(`Lỗi Build APK: ${err.message}`, 6000);
  } finally {
    btn.disabled = false;
    btn.textContent = "🔨 Build / Rebuild APK";
  }
};

$("btnCopyEditPrompt").onclick = () => {
  if (!state.currentAppDetail) return;
  navigator.clipboard.writeText(state.currentAppDetail.antigravity_edit_prompt);
  showToast("Đã copy Prompt nâng cấp app cho Antigravity!");
};

$("btnDeleteApp").onclick = async () => {
  const d = state.currentAppDetail;
  if (!d) return;
  if (!confirm(`Xóa vĩnh viễn app "${d.name}" cùng toàn bộ CSDL riêng và file APK của nó?`)) return;
  try {
    await api(`/api/apps/${d.slug}`, { method: "DELETE" });
    closeModal("modalApp");
    await refreshAll();
    showToast(`Đã xóa app "${d.name}".`);
  } catch (err) {
    showToast(err.message);
  }
};

// ---- Settings Modal ----
$("btnOpenSettings").onclick = async () => {
  await refreshAll();
  const sys = state.system;
  if (sys) {
    $("cfgAiProvider").value = sys.ai.provider || "gemini";
    $("cfgAiModel").value = sys.ai.model || "gemini-2.5-flash";
    $("cfgAiBaseUrl").value = sys.ai.base_url || "";
    $("cfgAiKey").value = "";

    const t = sys.tunnel;
    $("cfgWorkerUrl").value = t.worker_public_url || "";
    $("cfgWorkerSecret").value = t.worker_update_secret || "superapp2026";
    $("cfgKvKey").value = t.kv_key || "superapp_url";
    $("cfgTunnelToken").value = "";
    renderTunnelBox(t);
  }
  openModal("modalSettings");
};

function renderTunnelBox(t) {
  $("cfgTunnelStatus").innerHTML = `
    <div>Trạng thái Tunnel: <strong>${t.status}</strong> (${t.mode})</div>
    <div>Link hiện tại: <code>${t.public_url || "Chưa bật"}</code></div>
    <div>Link LAN Wi-Fi: <code>${t.lan_url}</code></div>
    <div>Đồng bộ Worker KV: <strong>${t.kv_sync_status}</strong> ${t.kv_sync_error ? `(${t.kv_sync_error})` : ""}</div>
  `;
}

$("btnSaveAi").onclick = async () => {
  try {
    await api("/api/settings/ai", {
      method: "POST",
      body: JSON.stringify({
        provider: $("cfgAiProvider").value,
        api_key: $("cfgAiKey").value.trim() || null,
        model: $("cfgAiModel").value.trim(),
        base_url: $("cfgAiBaseUrl").value.trim(),
      }),
    });
    await refreshAll();
    showToast("✅ Đã lưu cấu hình AI Engine (Cách 1)!");
  } catch (err) {
    showToast(err.message);
  }
};

$("btnSaveCf").onclick = async () => {
  try {
    const res = await api("/api/settings/cloudflare", {
      method: "POST",
      body: JSON.stringify({
        worker_public_url: $("cfgWorkerUrl").value.trim(),
        worker_secret: $("cfgWorkerSecret").value.trim(),
        kv_key: $("cfgKvKey").value.trim(),
        tunnel_token: $("cfgTunnelToken").value.trim() || null,
      }),
    });
    renderTunnelBox(res.tunnel);
    await refreshAll();
    showToast("✅ Đã lưu & đồng bộ cấu hình Cloudflare!");
  } catch (err) {
    showToast(err.message);
  }
};

$("btnStartQuickTunnel").onclick = async () => {
  showToast("Đang bật Quick Tunnel...");
  const res = await api("/api/tunnel/start", { method: "POST", body: JSON.stringify({ mode: "quick" }) });
  renderTunnelBox(res.tunnel);
  await refreshAll();
};

$("btnStartNamedTunnel").onclick = async () => {
  showToast("Đang bật Named Tunnel...");
  const res = await api("/api/tunnel/start", { method: "POST", body: JSON.stringify({ mode: "named" }) });
  renderTunnelBox(res.tunnel);
  await refreshAll();
};

$("btnStopTunnel").onclick = async () => {
  const res = await api("/api/tunnel/stop", { method: "POST" });
  renderTunnelBox(res.tunnel);
  await refreshAll();
  showToast("Đã tắt Tunnel.");
};

$("btnRescan").onclick = async () => {
  await api("/api/system/rescan", { method: "POST" });
  await refreshAll();
  showToast("🔄 Đã quét lại thư mục apps/!");
};

refreshAll();
