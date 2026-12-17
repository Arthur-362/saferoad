/* SafeRoad AI — общие помощники для публичного сайта и панели администратора (без сборки, чистый JS). */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n) => (n == null ? "—" : Number(n).toLocaleString("ru-RU"));
const pct = (x) => (x == null ? "—" : (x * 100).toFixed(1).replace(".", ",") + "%");
const num = (x, d = 3) => (x == null ? "—" : Number(x).toFixed(d).replace(".", ","));

/* ---------- иконки (набор в стиле Feather) ---------- */
const ICONS = {
  home: '<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
  chart: '<line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>',
  map: '<polygon points="1 6 1 22 8 18 16 22 23 18 23 2 16 6 8 2 1 6"/><line x1="8" y1="2" x2="8" y2="18"/><line x1="16" y1="6" x2="16" y2="22"/>',
  layout: '<rect x="3" y="3" width="18" height="18" rx="2"/><line x1="3" y1="9" x2="21" y2="9"/><line x1="9" y1="21" x2="9" y2="9"/>',
  chat: '<path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/>',
  trend: '<polyline points="23 6 13.5 15.5 8.5 10.5 1 18"/><polyline points="17 6 23 6 23 12"/>',
  target: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
  sliders: '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>',
  info: '<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
  database: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/>',
  terminal: '<polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/>',
  cpu: '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="1" x2="9" y2="4"/><line x1="15" y1="1" x2="15" y2="4"/><line x1="9" y1="20" x2="9" y2="23"/><line x1="15" y1="20" x2="15" y2="23"/><line x1="20" y1="9" x2="23" y2="9"/><line x1="20" y1="14" x2="23" y2="14"/><line x1="1" y1="9" x2="4" y2="9"/><line x1="1" y1="14" x2="4" y2="14"/>',
  server: '<rect x="2" y="2" width="20" height="8" rx="2"/><rect x="2" y="14" width="20" height="8" rx="2"/><line x1="6" y1="6" x2="6.01" y2="6"/><line x1="6" y1="18" x2="6.01" y2="18"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/>',
  lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/>',
  sun: '<circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/>',
  moon: '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
  menu: '<line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="18" x2="21" y2="18"/>',
  users: '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  alert: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
  pin: '<path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>',
  activity: '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>',
  check: '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>',
  refresh: '<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>',
  play: '<polygon points="5 3 19 12 5 21 5 3"/>',
  ext: '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
  layers: '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
  search: '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
  send: '<line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/>',
  filter: '<polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/>',
  clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
  zap: '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
  arrow: '<line x1="5" y1="12" x2="19" y2="12"/><polyline points="12 5 19 12 12 19"/>',
  user: '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  x: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
  inbox: '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/><path d="M5.45 5.11L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
};
const icon = (n, cls = "") => `<svg class="icon ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n] || ""}</svg>`;
const LOGO = `<svg class="logo" viewBox="0 0 40 40" aria-hidden="true"><defs><linearGradient id="lg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4f7bff"/><stop offset="1" stop-color="#1c3fc4"/></linearGradient></defs><rect width="40" height="40" rx="11" fill="url(#lg)"/><path d="M13 33 17.6 8h4.8L27 33z" fill="#fff" fill-opacity=".92"/><path d="M20 11v4M20 19v5M20 28v3" stroke="#1c3fc4" stroke-width="2.2" stroke-linecap="round"/><circle cx="31" cy="10" r="4" fill="#f5a524"/></svg>`;

/* ---------- сеть ---------- */
async function api(path, opts = {}) {
  let r;
  try { r = await fetch(path, { credentials: "same-origin", ...opts }); }
  catch { throw new Error("Сервер недоступен. Проверьте, что приложение запущено."); }
  if (!r.ok) {
    let d = "Ошибка " + r.status;
    try { const j = await r.json(); d = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
    const e = new Error(d); e.status = r.status; throw e;
  }
  return r;
}
const getJSON = async (p) => (await api(p)).json();
const postJSON = async (p, body) => (await api(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) })).json();

/* ---------- уведомления ---------- */
function toast(text, kind = "info", ms = 5200) {
  let box = $("toasts");
  if (!box) { box = document.createElement("div"); box.id = "toasts"; box.className = "toasts"; box.setAttribute("role", "status"); box.setAttribute("aria-live", "polite"); document.body.appendChild(box); }
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.innerHTML = icon(kind === "err" ? "alert" : kind === "ok" ? "check" : "info") + `<div>${esc(text)}</div>`;
  box.appendChild(el);
  setTimeout(() => el.remove(), ms);
}
const callout = (text, kind = "info", ic) => `<div class="callout ${kind}">${icon(ic || (kind === "err" ? "alert" : kind === "ok" ? "check" : "info"))}<div>${esc(text)}</div></div>`;
const emptyHTML = (title, text = "", ic = "inbox") => `<div class="empty">${icon(ic)}<b>${esc(title)}</b>${text ? `<span>${esc(text)}</span>` : ""}</div>`;
const loadingHTML = (t = "Загрузка…") => `<div class="empty"><span><span class="spinner"></span>${esc(t)}</span></div>`;
const skeleton = (h = 120) => `<div class="skel" style="height:${h}px"></div>`;
async function withBusy(btn, label, fn) {
  const html = btn.innerHTML; btn.disabled = true; btn.innerHTML = `<span class="spinner" style="margin:0"></span>${esc(label)}`;
  try { return await fn(); } finally { btn.disabled = false; btn.innerHTML = html; }
}
function download(blob, name) {
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.click(); URL.revokeObjectURL(a.href);
}

/* ---------- тема (светлая / тёмная) ---------- */
const Theme = {
  get() { return document.documentElement.dataset.theme || "light"; },
  init() {
    let t = null; try { t = localStorage.getItem("saferoad-theme"); } catch {}
    if (!t) t = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    document.documentElement.dataset.theme = t;
  },
  toggle() {
    const t = this.get() === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem("saferoad-theme", t); } catch {}
    document.dispatchEvent(new CustomEvent("themechange", { detail: t }));
    return t;
  },
};
Theme.init();
function themeButton(el) {
  const paint = () => { el.innerHTML = icon(Theme.get() === "dark" ? "sun" : "moon"); el.title = Theme.get() === "dark" ? "Светлая тема" : "Тёмная тема"; el.setAttribute("aria-label", el.title); };
  el.addEventListener("click", () => { Theme.toggle(); paint(); }); paint();
}

/* ---------- адаптивное меню ---------- */
function setupNavDrawer() {
  const open = (v) => document.body.classList.toggle("nav-open", v);
  document.querySelectorAll("[data-burger]").forEach((b) => b.addEventListener("click", () => open(true)));
  document.querySelectorAll(".scrim").forEach((s) => s.addEventListener("click", () => open(false)));
  document.querySelector(".sidebar")?.addEventListener("click", (e) => { if (e.target.closest("a")) open(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") open(false); });
}

/* ---------- графики Plotly: единый стиль, учитывающий тему ---------- */
const PAL = { brand: "#3b6cff", sev: { 0: "#94a3b8", 1: "#22a869", 2: "#f59e0b", 3: "#e5484d" } };
const cssv = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
function baseLayout() {
  const ink = cssv("--ink-2"), grid = cssv("--line");
  return {
    margin: { t: 12, r: 14, b: 44, l: 50 }, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: "Inter, system-ui, sans-serif", size: 12.5, color: ink }, colorway: ["#3b6cff", "#f59e0b", "#22a869", "#e5484d", "#8b5cf6", "#06b6d4"],
    xaxis: { gridcolor: grid, zerolinecolor: grid, linecolor: grid, automargin: true }, yaxis: { gridcolor: grid, zerolinecolor: grid, linecolor: grid, automargin: true },
    hoverlabel: { font: { family: "Inter, system-ui, sans-serif" } }, legend: { orientation: "h", y: -0.2 },
  };
}
const CFG = { responsive: true, displaylogo: false, displayModeBar: false };
function draw(id, data, extra = {}) {
  if (typeof Plotly === "undefined") throw new Error("Библиотека графиков не загрузилась. Проверьте подключение к интернету и обновите страницу.");
  const b = baseLayout();
  const lay = { ...b, ...extra, xaxis: { ...b.xaxis, ...(extra.xaxis || {}) }, yaxis: { ...b.yaxis, ...(extra.yaxis || {}) } };
  return Plotly.newPlot(id, data, lay, CFG);
}
const chartEmpty = (id, t = "Нет данных для выбранных фильтров") => { $(id).innerHTML = emptyHTML(t, "", "chart"); };
function barChart(id, rows, { xt = "", yt = "", horiz = false, color = PAL.brand } = {}) {
  if (!rows.length) return chartEmpty(id, "Нет данных в этом разрезе");
  const k = rows.map((r) => r.k), n = rows.map((r) => r.n);
  draw(id, [{ x: horiz ? n.slice().reverse() : k, y: horiz ? k.slice().reverse() : n, type: "bar", orientation: horiz ? "h" : "v", marker: { color },
    hovertemplate: horiz ? "%{y}: %{x:,} ДТП<extra></extra>" : "%{x}: %{y:,} ДТП<extra></extra>" }],
    { xaxis: { title: xt, type: horiz ? "linear" : "category" }, yaxis: { title: yt }, ...(horiz ? { margin: { t: 12, r: 14, b: 44, l: 130 } } : {}) });
}
function timelineChart(id, s) {
  if (!s.timeline.length) return chartEmpty(id);
  draw(id, [{ x: s.timeline.map((r) => r.k), y: s.timeline.map((r) => r.n), type: "scatter", mode: "lines", fill: "tozeroy", fillcolor: "rgba(59,108,255,.14)",
    line: { color: PAL.brand, width: 2.5, shape: "spline", smoothing: 0.5 }, hovertemplate: "%{x}: %{y:,} ДТП<extra></extra>" }], { yaxis: { title: "ДТП в месяц" } });
}
function severityChart(id, s) {
  if (!s.severity.length) return chartEmpty(id, "В данных нет поля тяжести");
  draw(id, [{ labels: s.severity.map((r) => r.k), values: s.severity.map((r) => r.n), type: "pie", hole: 0.58, textinfo: "percent", sort: false,
    marker: { colors: ["#22a869", "#f59e0b", "#e5484d"], line: { color: cssv("--surface"), width: 3 } }, hovertemplate: "%{label}: %{value:,} (%{percent})<extra></extra>" }],
    { margin: { t: 6, r: 6, b: 6, l: 6 }, legend: { orientation: "h", y: -0.05 } });
}

/* ---------- таблицы и формы ---------- */
function fillSelect(sel, items, first) {
  sel.innerHTML = (first ? `<option value="">${esc(first)}</option>` : "") +
    items.map((i) => (typeof i === "object" ? `<option value="${esc(i.value)}">${esc(i.label)}</option>` : `<option value="${esc(i)}">${esc(i)}</option>`)).join("");
}
function htmlTable(cols, rows, { max = 1000 } = {}) {
  return `<div class="tablewrap"><table><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${
    rows.slice(0, max).map((r) => `<tr>${r.map((v) => `<td>${esc(v ?? "NULL")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
const MONTHS_RU = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"];
