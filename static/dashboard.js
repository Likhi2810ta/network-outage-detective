"use strict";
// Dashboard and Devices tabs. Shares helpers ($, esc, api, ...) with app.js.

const LIVE_INTERVAL_MS = 3000;
const LIVE_POINTS = 40;
const SERIES = [["router_ms", "Router", "s1"], ["internet_ms", "Internet", "s2"]];
const samples = [];
let livePaused = false;
let liveBusy = false;

// ---- health score and path ------------------------------------------------
function scoreInfo(score){
  if(score >= 85) return ["Excellent", "var(--ok)"];
  if(score >= 65) return ["Fair", "var(--warn)"];
  return ["Poor", "var(--fail)"];
}

function renderDashboard(data){
  const ring = $("scoreRing");
  if(!data){
    $("scoreValue").textContent = "—";
    $("scoreWord").textContent = "Unavailable";
    ring.style.strokeDashoffset = 100;
    $("dashTitle").textContent = "Could not run the check";
    $("dashDetail").textContent = "Is app.py still running?";
    $("path").innerHTML = "";
    return;
  }
  const score = data.health_score;
  const [word, color] = scoreInfo(score);
  $("scoreValue").textContent = score;
  $("scoreWord").textContent = word;
  ring.style.stroke = color;
  ring.style.strokeDashoffset = 100 - score;
  $("dashTitle").textContent = TITLES[data.verdict_stage];
  $("dashDetail").textContent = data.verdict_detail;
  $("dashTips").innerHTML = data.suggestions.map(s => `<li>${esc(s)}</li>`).join("");

  const byName = Object.fromEntries(data.stages.map(s => [s.name, s]));
  $("path").innerHTML = ["device", "router", "dns", "internet"].map((name, i) => {
    // A stage missing from the report was never reached.
    const s = byName[name] || {status: "skipped", label: {router: "Router", dns: "DNS", internet: "Internet"}[name]};
    const link = i ? `<div class="link link-${s.status}"><i></i><i></i><i></i></div>` : "";
    return `${link}
      <div class="node node-${s.status}">
        <div class="node-icon">${ICONS[name]}</div>
        <div class="node-name">${esc(s.label)}</div>
        <div class="node-status">${esc(statusLabel(s.status))}</div>
        <div class="node-ms">${present(s.latency_ms) ? esc(s.latency_ms) + " ms" : "&nbsp;"}</div>
      </div>`;
  }).join("");
}

// ---- live latency ---------------------------------------------------------
function renderLive(){
  const box = $("liveChart");
  const W = Math.max(box.clientWidth, 280), H = 220, L = 40, R = 12, T = 10, B = 22;
  const max = niceMax(Math.max(10, ...samples.flatMap(s => [s.router_ms || 0, s.internet_ms || 0])));
  // New samples enter on the right.
  const x = i => W - R - (samples.length - 1 - i) * (W - L - R) / (LIVE_POINTS - 1);
  const y = v => T + (1 - v / max) * (H - T - B);
  const grid = [0, 0.5, 1].map(f => `
    <line class="grid" x1="${L}" x2="${W - R}" y1="${y(max * f)}" y2="${y(max * f)}"/>
    <text class="axis" x="${L - 8}" y="${y(max * f) + 4}" text-anchor="end">${max * f}</text>`).join("");

  const lines = SERIES.map(([key, , cls]) => {
    let path = "", pen = false, end = "";
    samples.forEach((s, i) => {
      if(!present(s[key])){ pen = false; return; }
      path += `${pen ? "L" : "M"}${x(i)},${y(s[key])}`;
      pen = true;
      if(i === samples.length - 1) end = `<circle class="${cls}-dot" cx="${x(i)}" cy="${y(s[key])}" r="4"/>`;
    });
    return `<path class="line ${cls}" d="${path}"/>${end}`;
  }).join("");
  const lost = samples.map((s, i) => present(s.internet_ms) ? "" :
    `<path class="outage" d="M${x(i) - 4},${y(0) - 8}l8,8m0,-8l-8,8"/>`).join("");

  box.innerHTML = `
    <svg width="${W}" height="${H}" role="img" aria-label="Live latency to router and internet">
      ${grid}${lines}${lost}
      <text class="axis" x="${W - R}" y="${H - 5}" text-anchor="end">now</text>
    </svg>`;
  box.querySelector("svg").addEventListener("pointermove", event => {
    const px = event.clientX - event.currentTarget.getBoundingClientRect().left;
    const i = Math.round(samples.length - 1 - (W - R - px) * (LIVE_POINTS - 1) / (W - L - R));
    showReading(samples[Math.max(0, Math.min(samples.length - 1, i))]);
  });
  box.querySelector("svg").addEventListener("pointerleave", () => showReading());
}

function showReading(sample){
  const s = sample || samples[samples.length - 1];
  if(!s) return;
  const when = sample ? `at ${s.time}` : "now";
  $("liveLegend").innerHTML = SERIES.map(([key, label, cls]) =>
    `<span><i class="swatch ${cls}"></i>${label}: <b>${present(s[key]) ? esc(s[key]) + " ms" : "no reply"}</b></span>`
  ).join("") + `<span class="when">${esc(when)}</span>`;
}

async function liveTick(){
  if(livePaused || liveBusy || document.hidden || $("tab-dashboard").hidden) return;
  liveBusy = true;
  try{
    const data = await api("/api/live", {});
    samples.push({...data, time: new Date().toLocaleTimeString()});
    if(samples.length > LIVE_POINTS) samples.shift();
    renderLive();
    showReading();
  }catch(err){
    $("liveLegend").textContent = "Live monitoring lost contact with app.py.";
  }finally{
    liveBusy = false;
  }
}

$("liveBtn").addEventListener("click", () => {
  livePaused = !livePaused;
  $("liveBtn").textContent = livePaused ? "Resume" : "Pause";
});
$("checkBtn").addEventListener("click", runDiagnosis);
window.addEventListener("resize", () => { if(!$("tab-dashboard").hidden) renderLive(); });

// ---- devices --------------------------------------------------------------
const DEVICE_ICONS = {"this computer": "💻", router: "📶", device: "🔌"};

function renderDevices(data){
  $("scanSummary").textContent =
    `${data.devices.length} devices found on ${data.subnet} in ${data.seconds} s.`;
  const rows = data.devices.map(d => `
    <tr>
      <td>${DEVICE_ICONS[d.role]} ${d.role === "device" ? "Device" : d.role === "router" ? "Router" : "This computer"}</td>
      <td>${esc(d.ip)}</td>
      <td>${esc(d.name || "—")}</td>
      <td>${esc(d.mac || "—")}${d.randomized_mac ? ' <span class="badge">private address</span>' : ""}</td>
      <td>${d.role === "this computer" ? "—" : d.answers_ping ? esc(d.latency_ms) + " ms" : "no ping reply"}</td>
    </tr>`).join("");
  $("deviceTable").innerHTML = `<table>
    <thead><tr><th>Type</th><th>IP address</th><th>Name</th><th>MAC address</th><th>Ping</th></tr></thead>
    <tbody>${rows}</tbody></table>`;
}

$("scanBtn").addEventListener("click", async () => {
  const btn = $("scanBtn");
  busy(btn, btn, "Scanning…");
  $("scanSummary").textContent = "Pinging every address on your network. This takes about 15 seconds.";
  try{
    const data = await api("/api/scan", {});
    if(data.devices) renderDevices(data);
    else $("scanSummary").textContent = data.output;
  }catch(err){
    $("scanSummary").textContent = "Scan failed — is app.py still running?";
  }finally{
    btn.disabled = false;
    btn.textContent = "Scan network";
  }
});

runDiagnosis();
liveTick();
setInterval(liveTick, LIVE_INTERVAL_MS);
