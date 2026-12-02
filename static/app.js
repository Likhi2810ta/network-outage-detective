"use strict";

const $ = id => document.getElementById(id);
const ICONS = {device: "💻", router: "📶", dns: "🧭", internet: "🌐"};
const OUTAGES = ["device", "router", "dns", "internet"];
const TITLES = {
  device: "Problem is your device",
  router: "Problem is your router / local network",
  dns: "Problem is DNS",
  internet: "Problem is your internet connection (ISP)",
  degraded: "Connected, but degraded",
  none: "Everything looks healthy",
};

let autoTimer = null;
let running = false;
let lastDiagnosis = null;
let lastSpeedResult = null;
let netInfo = null;
let historyRuns = [];

// Everything that did not originate in this file goes through esc() before innerHTML.
function esc(value){
  return String(value ?? "").replace(/[&<>"']/g, c =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}
const present = v => v !== null && v !== undefined;

async function api(path, body){
  const options = body === undefined ? {} :
    {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
  const res = await fetch(path, options);
  const data = await res.json();
  if(!res.ok && !data.output) throw new Error("HTTP " + res.status);
  return data;
}

function busy(button, label, text){
  button.disabled = Boolean(text);
  if(text) label.innerHTML = `<span class="spinner"></span> ${text}`;
}

// ---- theme ----------------------------------------------------------------
function applyTheme(theme){
  document.documentElement.setAttribute("data-theme", theme);
  $("themeBtn").textContent = theme === "dark" ? "🌙" : "☀️";
}
$("themeBtn").addEventListener("click", () => {
  const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  applyTheme(next);
  try{ localStorage.setItem("outage-detective-theme", next); }catch(e){}
});
(function initTheme(){
  let saved = null;
  try{ saved = localStorage.getItem("outage-detective-theme"); }catch(e){}
  const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (prefersDark ? "dark" : "light"));
})();

// ---- tabs -----------------------------------------------------------------
document.querySelectorAll(".tab").forEach(tab => tab.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach(t => {
    const active = t === tab;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", active);
    $("tab-" + t.dataset.tab).hidden = !active;
  });
  if(tab.dataset.tab === "history") loadHistory();
}));

// ---- diagnosis ------------------------------------------------------------
function statusLabel(status){
  return {ok: "Healthy", degraded: "Degraded", fail: "Failing", skipped: "Skipped"}[status] || status;
}

function stageMetrics(s){
  const bits = [];
  if(present(s.latency_ms)) bits.push(["Latency", `${s.latency_ms} ms`]);
  if(present(s.jitter_ms)) bits.push(["Jitter", `${s.jitter_ms} ms`]);
  if(present(s.packet_loss_pct)) bits.push(["Packet loss", `${s.packet_loss_pct}%`]);
  if(s.target) bits.push(["Target", s.target]);
  return bits;
}

function renderStage(s, i){
  const metrics = stageMetrics(s).map(([k, v]) => `${k}: <b>${esc(v)}</b>`).join("<br>");
  return `
    <div class="stage border-${esc(s.status)}" style="animation-delay:${i * 70}ms">
      <div class="icon-badge">${ICONS[s.name] || "•"}</div>
      <div class="name">${esc(s.label)}</div>
      <span class="status-pill pill-${esc(s.status)}">${esc(statusLabel(s.status))}</span>
      <div class="metric">${metrics}</div>
    </div>`;
}

function renderVerdict(data){
  const stage = data.verdict_stage;
  const failing = OUTAGES.includes(stage);
  const color = failing ? "var(--fail)" : stage === "degraded" ? "var(--warn)" : "var(--ok)";
  const tips = data.suggestions.length ? `
    <div class="suggestions">
      <div class="sugg-title">What to try</div>
      <ul>${data.suggestions.map(s => `<li>${esc(s)}</li>`).join("")}</ul>
    </div>` : "";
  return `
    <div class="verdict">
      <div class="dot ${failing ? "pulse" : ""}" style="background:${color}; color:${color}"></div>
      <div style="flex:1;">
        <h2>${esc(TITLES[stage])}</h2>
        <p>${esc(data.verdict_detail)}</p>
        ${tips}
      </div>
    </div>`;
}

function renderDetails(stages){
  return stages.map(s => {
    const ping = s.raw && s.raw.raw_output ? "\n\n---- ping output ----\n" + s.raw.raw_output : "";
    return `<details><summary>${esc(s.label)} — raw detail</summary><pre>${esc(s.detail + ping)}</pre></details>`;
  }).join("");
}

function notify(previous, data){
  if(!$("notifyToggle").checked || !previous || previous.verdict_stage === data.verdict_stage) return;
  if("Notification" in window && Notification.permission === "granted"){
    new Notification(TITLES[data.verdict_stage], {body: data.verdict_detail});
  }
}

async function runDiagnosis(){
  if(running) return;
  running = true;
  const btn = $("runBtn"), label = $("runBtnLabel"), content = $("content");
  busy(btn, label, "Running…");
  $("checkBtn").disabled = true;
  if(!lastDiagnosis){
    content.innerHTML = `<div class="empty"><div class="spin-lg"></div>Pinging your router, checking DNS, testing internet reachability…</div>`;
  }
  try{
    const data = await api("/api/diagnose", {});
    const flow = data.stages.map(renderStage).join(`<div class="arrow">→</div>`);
    content.innerHTML = renderVerdict(data) + `<div class="flow">${flow}</div>` + renderDetails(data.stages);
    $("lastRun").textContent = `Last checked: ${new Date().toLocaleTimeString()} · ${data.os}`;
    $("lastRun").hidden = false;
    notify(lastDiagnosis, data);
    renderDashboard(data);
    lastDiagnosis = data;
    $("downloadBtn").disabled = false;
    $("downloadBtn").title = "Download this diagnosis as a text file";
    loadNetInfo();
  }catch(err){
    lastDiagnosis = null;
    $("downloadBtn").disabled = true;
    renderDashboard(null);
    content.innerHTML = `<div class="empty">Could not reach the diagnostic server itself — is app.py still running?</div>`;
  }finally{
    running = false;
    btn.disabled = false;
    $("checkBtn").disabled = false;
    label.textContent = "Run Diagnosis";
  }
}
$("runBtn").addEventListener("click", runDiagnosis);

$("autoSelect").addEventListener("change", () => {
  clearInterval(autoTimer);
  const seconds = Number($("autoSelect").value);
  if(seconds){
    autoTimer = setInterval(runDiagnosis, seconds * 1000);
    runDiagnosis();
  }
});

$("notifyToggle").addEventListener("change", async () => {
  if(!$("notifyToggle").checked) return;
  const granted = "Notification" in window && await Notification.requestPermission() === "granted";
  $("notifyToggle").checked = granted;
});

// ---- speed test -----------------------------------------------------------
function speedQuality(mbps){
  if(mbps >= 25) return {label: "Fast", color: "var(--ok)", note: "Fast enough for most everyday use, including HD video."};
  if(mbps >= 5) return {label: "Moderate", color: "var(--warn)", note: "Usable, but slow for HD video calls or large downloads."};
  return {label: "Slow", color: "var(--fail)", note: "Very slow — most modern web use will feel sluggish."};
}

$("speedBtn").addEventListener("click", async () => {
  const btn = $("speedBtn"), label = $("speedBtnLabel"), value = $("speedValue"), note = $("speedNote");
  busy(btn, label, "Testing…");
  note.textContent = "Downloading a test file for a few seconds…";
  try{
    const data = await api("/api/speed", {});
    lastSpeedResult = data.ok ? data : null;
    value.textContent = data.ok ? data.mbps : "—";
    value.className = "speed-value" + (data.ok ? " measured" : "");
    value.style.color = data.ok ? speedQuality(data.mbps).color : "";
    note.textContent = data.ok ? speedQuality(data.mbps).note : `Speed test failed (${data.error || "no connection"}).`;
    $("speedLastRun").textContent = "Last tested: " + new Date().toLocaleTimeString();
    $("speedLastRun").hidden = false;
  }catch(err){
    note.textContent = "Could not reach the diagnostic server itself — is app.py still running?";
  }finally{
    btn.disabled = false;
    label.textContent = "Test Speed";
  }
});

// ---- network info ---------------------------------------------------------
async function loadNetInfo(){
  try{
    netInfo = await api("/api/netinfo");
    const rows = [
      ["Host name", netInfo.hostname],
      ["Local IP", netInfo.local_ip],
      ["Gateway", netInfo.gateway],
      ["DNS servers", netInfo.dns_servers.join(", ")],
    ];
    $("netInfo").innerHTML = rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v || "unknown")}</dd>`).join("");
  }catch(err){
    $("netInfo").innerHTML = "<dt>Unavailable</dt>";
  }
}

// ---- report download ------------------------------------------------------
function buildReportText(data){
  const rule = "-".repeat(60);
  const lines = [
    "INTERNET OUTAGE DETECTIVE — DIAGNOSIS REPORT",
    "Generated: " + new Date().toLocaleString(),
    "Checked: " + new Date(data.checked_at).toLocaleString(),
    "Operating system: " + data.os,
  ];
  if(netInfo){
    lines.push(`Local IP: ${netInfo.local_ip || "unknown"}, gateway: ${netInfo.gateway || "unknown"}`);
    lines.push(`DNS servers: ${netInfo.dns_servers.join(", ") || "unknown"}`);
  }
  lines.push("", "OVERALL VERDICT", data.verdict_detail, "", "STAGE-BY-STAGE RESULTS", rule);
  data.stages.forEach(s => {
    lines.push(`${s.label} — ${statusLabel(s.status).toUpperCase()}`, `  ${s.detail}`);
    const bits = stageMetrics(s).map(([k, v]) => `${k.toLowerCase()} ${v}`);
    if(bits.length) lines.push("  " + bits.join(", "));
    lines.push("");
  });
  if(data.suggestions.length) lines.push("WHAT TO TRY", ...data.suggestions.map(s => "- " + s), "");
  if(lastSpeedResult){
    const q = speedQuality(lastSpeedResult.mbps);
    lines.push(rule, "SPEED TEST (independent check)", `${lastSpeedResult.mbps} Mbps — ${q.label}. ${q.note}`, "");
  }
  lines.push(rule, "Generated locally by Internet Outage Detective.");
  return lines.join("\n");
}

$("downloadBtn").addEventListener("click", () => {
  if(!lastDiagnosis) return;
  const url = URL.createObjectURL(new Blob([buildReportText(lastDiagnosis)], {type: "text/plain"}));
  const a = document.createElement("a");
  a.href = url;
  a.download = `network-diagnosis-report_${new Date().toISOString().replace(/[:.]/g, "-")}.txt`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
});

// ---- history --------------------------------------------------------------
function renderTiles(summary){
  const tiles = [
    ["Checks", summary.checks],
    ["Healthy or degraded", present(summary.uptime_pct) ? summary.uptime_pct + "%" : "—"],
    ["Outages", summary.outages],
    ["Degraded", summary.degraded],
    ["Avg latency", present(summary.avg_internet_ms) ? summary.avg_internet_ms + " ms" : "—"],
  ];
  $("tiles").innerHTML = tiles.map(([k, v]) =>
    `<div class="tile"><div class="tile-label">${k}</div><div class="tile-value">${v}</div></div>`).join("");
}

function niceMax(value){
  const step = Math.pow(10, Math.floor(Math.log10(value || 1)));
  return [1, 2, 4, 5, 10].map(m => m * step).find(m => m >= value);
}

// Single-series line chart drawn at the container's real pixel width.
function renderChart(runs){
  const box = $("chart");
  if(!runs.length){
    box.innerHTML = `<div class="empty">No checks yet. Run a diagnosis first.</div>`;
    return;
  }
  const W = Math.max(box.clientWidth, 280), H = 220, L = 44, R = 12, T = 10, B = 26;
  const max = niceMax(Math.max(10, ...runs.map(r => r.internet_ms || 0)));
  const x = i => runs.length === 1 ? (L + W - R) / 2 : L + i * (W - L - R) / (runs.length - 1);
  const y = v => T + (1 - v / max) * (H - T - B);
  const isOutage = r => OUTAGES.includes(r.verdict);
  const plotted = r => present(r.internet_ms) && !isOutage(r);

  const grid = [0, 0.25, 0.5, 0.75, 1].map(f => `
    <line class="grid" x1="${L}" x2="${W - R}" y1="${y(max * f)}" y2="${y(max * f)}"/>
    <text class="axis" x="${L - 8}" y="${y(max * f) + 4}" text-anchor="end">${+(max * f).toFixed(1)}</text>`).join("");

  let path = "", pen = false, dots = "";
  runs.forEach((r, i) => {
    if(!plotted(r)){ pen = false; return; }
    path += `${pen ? "L" : "M"}${x(i)},${y(r.internet_ms)}`;
    pen = true;
    // A point with no neighbour would be invisible as a line, so give it a marker.
    const alone = !(runs[i - 1] && plotted(runs[i - 1])) && !(runs[i + 1] && plotted(runs[i + 1]));
    if(alone || i === runs.length - 1) dots += `<circle class="dot-point" cx="${x(i)}" cy="${y(r.internet_ms)}" r="4"/>`;
  });
  const crosses = runs.map((r, i) => isOutage(r)
    ? `<path class="outage" d="M${x(i) - 4},${y(0) - 8}l8,8m0,-8l-8,8"/>` : "").join("");
  const time = r => new Date(r.checked_at).toLocaleString([], {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});

  box.innerHTML = `
    <svg width="${W}" height="${H}" role="img" aria-label="Internet latency over recent checks">
      ${grid}
      <path class="series" d="${path}"/>
      ${dots}${crosses}
      <line class="crosshair" y1="${T}" y2="${H - B}" visibility="hidden"/>
      <text class="axis" x="${L}" y="${H - 6}">${esc(time(runs[0]))}</text>
      ${runs.length > 1 ? `<text class="axis" x="${W - R}" y="${H - 6}" text-anchor="end">${esc(time(runs[runs.length - 1]))}</text>` : ""}
    </svg>
    <div class="tooltip" hidden></div>`;

  const svg = box.querySelector("svg"), tip = box.querySelector(".tooltip"), line = box.querySelector(".crosshair");
  svg.addEventListener("pointermove", event => {
    const px = event.clientX - svg.getBoundingClientRect().left;
    const ratio = (px - L) / (W - L - R);
    const i = Math.max(0, Math.min(runs.length - 1, Math.round(ratio * (runs.length - 1))));
    const r = runs[i];
    line.setAttribute("x1", x(i));
    line.setAttribute("x2", x(i));
    line.setAttribute("visibility", "visible");
    tip.innerHTML = `<b>${present(r.internet_ms) ? r.internet_ms + " ms" : "no reply"}</b><br>${esc(TITLES[r.verdict])}<br>${esc(time(r))}`;
    tip.hidden = false;
    tip.style.left = Math.max(0, Math.min(x(i) + 10, W - tip.offsetWidth)) + "px";
  });
  svg.addEventListener("pointerleave", () => { tip.hidden = true; line.setAttribute("visibility", "hidden"); });
}

function renderHistoryTable(runs){
  const cell = v => present(v) ? esc(v) : "—";
  const rows = [...runs].reverse().map(r => `
    <tr><td>${esc(new Date(r.checked_at).toLocaleString())}</td><td>${esc(TITLES[r.verdict])}</td>
    <td>${cell(r.router_ms)}</td><td>${cell(r.dns_ms)}</td><td>${cell(r.internet_ms)}</td><td>${cell(r.packet_loss_pct)}</td></tr>`).join("");
  $("historyTable").innerHTML = `<table><thead><tr><th>Time</th><th>Verdict</th><th>Router ms</th><th>DNS ms</th>
    <th>Internet ms</th><th>Loss %</th></tr></thead><tbody>${rows}</tbody></table>`;
}

async function loadHistory(){
  try{
    const data = await api("/api/history?limit=100");
    historyRuns = data.runs;
    renderTiles(data.summary);
    renderChart(historyRuns);
    renderHistoryTable(historyRuns);
  }catch(err){
    $("chart").innerHTML = `<div class="empty">Could not load history.</div>`;
  }
}

$("clearBtn").addEventListener("click", async () => {
  if(!confirm("Delete all saved checks? This cannot be undone.")) return;
  await api("/api/history/clear", {});
  loadHistory();
});
window.addEventListener("resize", () => { if(!$("tab-history").hidden) renderChart(historyRuns); });

// ---- tools ----------------------------------------------------------------
const TOOL_HELP = {
  ping: "Sends ICMP echo requests: is the host reachable, and how long is the round trip?",
  dns: "Asks your system resolver for every IP address behind a name.",
  port: "Attempts a TCP handshake: is a service (e.g. 80 HTTP, 443 HTTPS, 22 SSH) listening?",
  trace: "Lists each router hop on the way to the host. Can take up to a minute.",
};
function updateToolForm(){
  const name = $("toolName").value;
  $("toolPort").hidden = name !== "port";
  $("toolHelp").textContent = TOOL_HELP[name];
}
$("toolName").addEventListener("change", updateToolForm);
updateToolForm();

$("toolForm").addEventListener("submit", async event => {
  event.preventDefault();
  const btn = $("toolBtn"), out = $("toolOutput");
  busy(btn, btn, "Running…");
  out.textContent = "Working…";
  try{
    const data = await api("/api/tools/" + $("toolName").value,
      {host: $("toolHost").value, port: $("toolPort").value});
    out.textContent = data.output;
  }catch(err){
    out.textContent = "Could not run the tool — is app.py still running?";
  }finally{
    btn.disabled = false;
    btn.textContent = "Run";
  }
});

loadNetInfo();
