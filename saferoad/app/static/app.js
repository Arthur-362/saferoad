/* SafeRoad AI — публичный сайт (режим просмотра).
   Здесь нет ничего, что относится к администрированию: загрузка данных, SQL, хранилища, обучение модели
   находятся в отдельной панели /admin, доступной только после входа. */

const PAGES = [
  { id: "home", group: "Обзор", title: "Главная", icon: "home", filters: true },
  { id: "analytics", group: "Обзор", title: "Аналитика", icon: "chart", filters: true,
    lead: "Как меняется число ДТП по месяцам, дням недели и часам; где и при какой погоде аварий больше всего." },
  { id: "map", group: "Обзор", title: "Карта ДТП", icon: "map", filters: true,
    lead: "Тепловая карта происшествий и рейтинг зон с повышенной концентрацией ДТП." },
  { id: "dash", group: "Обзор", title: "Подробный разбор", icon: "layout",
    lead: "Углублённые срезы: тяжесть, сравнение лет, связь времени суток и погоды с тяжестью происшествий." },
  { id: "ask", group: "Искусственный интеллект", title: "Спросить данные", icon: "chat",
    lead: "Задайте вопрос по данным обычными словами — система покажет ответ, таблицу и график." },
  { id: "forecast", group: "Искусственный интеллект", title: "Прогноз по дням", icon: "trend",
    lead: "Сколько ДТП можно ожидать в ближайшие дни, если сохранятся прежние закономерности." },
  { id: "zones", group: "Искусственный интеллект", title: "Зоны внимания", icon: "target",
    lead: "Где в выбранное время недели и суток ожидается больше всего происшествий." },
  { id: "risk", group: "Искусственный интеллект", title: "Оценка условий", icon: "sliders",
    lead: "Выберите условия — модель покажет, насколько они похожи на условия тяжёлых ДТП в прошлом." },
  { id: "about", group: "Информация", title: "О системе", icon: "info",
    lead: "Откуда данные, как они обрабатываются, как работают модели и какие у них ограничения." },
];

const state = { options: null, noData: null, filters: {}, nav: 0, dataset: null, dash: {}, admin: false };
const cache = new Map();
const cached = async (key, fn) => {
  if (!cache.has(key)) { if (cache.size > 60) cache.delete(cache.keys().next().value); cache.set(key, fn()); }
  try { return await cache.get(key); } catch (e) { cache.delete(key); throw e; }
};
const view = $("view");
const alive = (tok) => tok === state.nav;
const WD = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const MN = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
const SEVN = { 0: "Не указана", 1: "Лёгкая", 2: "Тяжёлая", 3: "Со смертельным исходом" };
const LEVEL_COLOR = { high: "#e5484d", medium: "#f59e0b", low: "#22a869" };
const SEV_COLOR = { 1: "#22a869", 2: "#f59e0b", 3: "#e5484d" };
const SEV_TXT = { 1: "лёгкая", 2: "тяжёлая", 3: "со смертельным исходом" };

/* =============================== каркас =============================== */
function renderShell() {
  $("brand").innerHTML = LOGO + `<div><b>SafeRoad AI</b><span>Аналитика дорожной безопасности</span></div>`;
  const groups = [...new Set(PAGES.map((p) => p.group))];
  $("nav").innerHTML = groups.map((g) => `<div class="nav-title">${esc(g)}</div>` +
    PAGES.filter((p) => p.group === g).map((p) => `<a href="#/${p.id}" data-page="${p.id}">${icon(p.icon)}<span>${esc(p.title)}</span></a>`).join("")).join("");
  document.querySelector("[data-burger]").innerHTML = icon("menu");
  themeButton($("theme-btn"));
  setupNavDrawer();
}
async function renderAdminLink() {
  let admin = false;
  try { admin = (await getJSON("/api/auth/me")).admin; } catch {}
  state.admin = admin;
  $("admin-link").innerHTML = icon(admin ? "shield" : "lock") + `<span>${admin ? "Панель администратора" : "Вход для администратора"}</span>`;
}

const pageHead = (p, extra = "") => `<div class="page-head"><div><h1>${esc(p.title)}</h1>${p.lead ? `<p class="lead">${esc(p.lead)}</p>` : ""}</div><div>${extra}</div></div>`;

async function route() {
  const hash = (location.hash || "").replace(/^#\/?/, "");
  const page = PAGES.find((p) => p.id === hash) || PAGES[0];
  const tok = ++state.nav;
  document.querySelectorAll("#nav a").forEach((a) => (a.dataset.page === page.id ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  $("crumb").textContent = `${page.group} · ${page.title}`;
  document.title = `${page.title} — SafeRoad AI`;
  if (map) { map.remove(); map = null; }
  view.innerHTML = `<div class="page" id="page">${page.id === "home" ? "" : pageHead(page, page.id === "analytics" ? `<button class="btn primary" id="btn-export">${icon("download")}Экспорт сводки в CSV</button>` : "")}
    ${page.filters && !state.noData ? filtersHTML() : ""}<div id="body">${skeletonPage()}</div></div>`;
  window.scrollTo({ top: 0 });
  if (page.filters && !state.noData) bindFilters();
  const body = $("body");
  if (state.noData) { body.innerHTML = emptyHTML("Данные пока не загружены", state.noData, "database"); return; }
  try { await RENDER[page.id](body, tok, page); }
  catch (e) {
    if (!alive(tok)) return;
    body.innerHTML = callout(e.message, "err") + `<button class="btn" id="retry">${icon("refresh")}Повторить</button>`;
    $("retry").onclick = route;
  }
}
const skeletonPage = () => `<div class="kpis">${[1, 2, 3, 4].map(() => skeleton(86)).join("")}</div><div class="grid g2">${skeleton(340)}${skeleton(340)}</div>`;

/* =============================== фильтры =============================== */
const FIELDS = ["from", "to", "region", "weekday", "hfrom", "hto", "weather", "severity"];
function filtersHTML() {
  return `<form class="filters" id="filters" autocomplete="off">
    <div class="filters-h">${icon("filter")}Фильтры<span class="badge" id="f-count" hidden></span></div>
    <div class="form-grid">
      <div class="field"><label for="f-from">С даты</label><input type="date" id="f-from"></div>
      <div class="field"><label for="f-to">По дату</label><input type="date" id="f-to"></div>
      <div class="field"><label for="f-region">Район</label><select id="f-region"></select></div>
      <div class="field"><label for="f-weekday">День недели</label><select id="f-weekday"></select></div>
      <div class="field"><label for="f-hfrom">Час от</label><input type="number" id="f-hfrom" min="0" max="23" placeholder="0"></div>
      <div class="field"><label for="f-hto">Час до</label><input type="number" id="f-hto" min="0" max="23" placeholder="23"></div>
      <div class="field"><label for="f-weather">Погода</label><select id="f-weather"></select></div>
      <div class="field"><label for="f-severity">Тяжесть</label><select id="f-severity"></select></div>
    </div>
    <div class="filters-actions"><button class="btn primary" type="submit">${icon("check")}Применить</button><button class="btn" type="button" id="f-reset">Сбросить</button></div>
  </form>`;
}
function bindFilters() {
  const o = state.options, f = state.filters;
  fillSelect($("f-region"), o.regions, "Все"); fillSelect($("f-weekday"), o.weekdays, "Все");
  fillSelect($("f-weather"), o.weather, "Все"); fillSelect($("f-severity"), o.severity, "Любая");
  $("f-from").min = $("f-to").min = o.period[0]; $("f-from").max = $("f-to").max = o.period[1];
  FIELDS.forEach((k) => { $("f-" + k).value = f[k] ?? ""; });
  countFilters();
  $("filters").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = (k) => $("f-" + k).value;
    if (v("from") && v("to") && v("from") > v("to")) { toast("Начальная дата позже конечной.", "err"); return; }
    if (v("hfrom") !== "" && v("hto") !== "" && +v("hfrom") > +v("hto")) { toast("Час «от» больше часа «до».", "err"); return; }
    FIELDS.forEach((k) => (state.filters[k] = v(k)));
    route();
  });
  $("f-reset").addEventListener("click", () => { state.filters = {}; route(); });
}
function countFilters() {
  const n = FIELDS.filter((k) => state.filters[k] !== "" && state.filters[k] != null).length;
  $("f-count").hidden = !n; $("f-count").textContent = n ? `выбрано: ${n}` : "";
}
function qs(extra = {}) {
  const f = state.filters, p = new URLSearchParams();
  const set = (k, v) => { if (v !== "" && v != null) p.set(k, v); };
  set("date_from", f.from); set("date_to", f.to); set("region", f.region); set("weekday", f.weekday);
  set("hour_from", f.hfrom); set("hour_to", f.hto); set("weather", f.weather); set("severity", f.severity);
  Object.entries(extra).forEach(([k, v]) => set(k, v));
  return p.toString();
}
const getSummary = () => cached("sum?" + qs(), () => getJSON("/api/summary?" + qs()));

/* =============================== страницы =============================== */
const RENDER = {};

/* ---------- Главная ---------- */
const kpi = (ic, v, l, tone = "") => `<div class="kpi ${tone}"><div class="ico">${icon(ic)}</div><div><div class="v">${v}</div><div class="l">${l}</div></div></div>`;
function kpiRow(s) {
  return `<div class="kpis">${kpi("alert", fmt(s.total), "ДТП в выборке") + kpi("users", fmt(s.casualties), "пострадавших (где указано)", "red") +
    kpi("activity", pct(s.severe_share), "доля тяжёлых и со смертельным исходом", "amber") + kpi("pin", fmt(s.with_coordinates), "записей с координатами", "green")}</div>`;
}
RENDER.home = async (body, tok) => {
  const d = state.dataset, o = state.options;
  const pills = d ? [`${icon("pin")}${esc(o.period[0].slice(0, 4))}–${esc(o.period[1].slice(0, 4))}`, `${icon("database")}${fmt(d.rows)} записей`,
    `${icon("clock")}обновлено ${esc(String(d.updated_at || "").slice(0, 10))}`].map((x) => `<span class="pill">${x}</span>`).join("") : "";
  $("page").insertAdjacentHTML("afterbegin", `<section class="hero"><h1>Где, когда и при каких условиях случаются ДТП</h1>
    <p>SafeRoad AI собирает историю дорожно-транспортных происшествий в одну картину: показывает статистику, карту опасных мест, прогноз по дням и помогает понять, на что обратить внимание в первую очередь.</p>
    <div class="pills">${pills}</div></section>`);
  const s = await getSummary(); if (!alive(tok)) return;
  const src = d ? (/синтет/i.test(d.source || "") ? callout(`Источник данных: ${d.source}. Это демонстрационные данные, они не отражают реальную статистику.`, "warn", "alert") : callout(`Источник данных: ${d.source || "не указан"}.`, "info")) : "";
  if (!s.total) { body.innerHTML = emptyHTML("Нет ДТП для выбранных фильтров", "Измените или сбросьте фильтры.", "filter"); return; }
  body.innerHTML = kpiRow(s) + `<div class="grid g-12">
      <div class="card"><div class="card-h"><div><h2>Динамика по месяцам</h2><div class="sub">Сколько происшествий регистрировалось в каждом месяце</div></div></div><div id="ch-tl" class="chart"></div></div>
      <div class="card"><div class="card-h"><div><h2>Тяжесть происшествий</h2><div class="sub">Доли по степени тяжести</div></div></div><div id="ch-sev" class="chart"></div></div></div>
    ${src}
    <div class="card-h" style="margin-top:26px"><h2>Что посмотреть дальше</h2></div>
    <div class="tiles">${[
      ["map", "Карта ДТП", "Тепловая карта и рейтинг мест, где аварий больше всего.", "#/map"],
      ["trend", "Прогноз по дням", "Ожидаемое число ДТП на ближайшие недели.", "#/forecast"],
      ["target", "Зоны внимания", "Где и когда чаще всего ожидаются происшествия.", "#/zones"],
      ["chat", "Спросить данные", "Вопрос на русском — ответ с таблицей и графиком.", "#/ask"],
    ].map(([ic, t, tx, h]) => `<a class="tile" href="${h}"><div class="ico">${icon(ic)}</div><b>${t}</b><span>${tx}</span><span class="go">Открыть ${icon("arrow")}</span></a>`).join("")}</div>`;
  timelineChart("ch-tl", s); severityChart("ch-sev", s);
};

/* ---------- Аналитика ---------- */
RENDER.analytics = async (body, tok) => {
  const s = await getSummary(); if (!alive(tok)) return;
  $("btn-export").onclick = (e) => withBusy(e.currentTarget, "Готовлю…", async () => {
    try { const r = await api("/api/export/summary.csv?" + qs()); download(await r.blob(), "saferoad_summary.csv"); toast("Файл сохранён. В нём только агрегаты, без персональных данных.", "ok"); }
    catch (err) { toast(err.message, "err"); }
  });
  if (!s.total) { body.innerHTML = emptyHTML("Нет ДТП для выбранных фильтров", "Измените или сбросьте фильтры.", "filter"); return; }
  const c = (id, t, sub) => `<div class="card"><div class="card-h"><div><h2>${t}</h2>${sub ? `<div class="sub">${sub}</div>` : ""}</div></div><div id="${id}" class="chart"></div></div>`;
  body.innerHTML = kpiRow(s) + c("c-tl", "Динамика по месяцам") + `<div class="grid g2">${c("c-wd", "По дням недели")}${c("c-h", "По часам суток")}</div>
    <div class="grid g2">${c("c-reg", "Районы с наибольшим числом ДТП")}${c("c-w", "Погодные условия")}</div>`;
  timelineChart("c-tl", s);
  barChart("c-wd", s.weekday, { xt: "День недели", yt: "Число ДТП" }); barChart("c-h", s.hour, { xt: "Час суток", yt: "Число ДТП" });
  barChart("c-reg", s.regions, { xt: "Число ДТП", horiz: true }); barChart("c-w", s.weather, { xt: "Погода", yt: "Число ДТП" });
};

/* ---------- Карта ---------- */
let map, heatLayer, zoneLayer, pointLayer, tiles;
const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
RENDER.map = async (body, tok) => {
  if (typeof L === "undefined") throw new Error("Библиотека карты не загрузилась. Проверьте подключение к интернету и обновите страницу.");
  const mp = state.mapPrefs || (state.mapPrefs = { cell: "500", level: "", heat: true, zones: true, points: false });
  body.innerHTML = `<div class="card"><div class="row" style="margin-bottom:14px">
      <div class="field" style="width:170px"><label for="hs-cell">Размер ячейки</label><select id="hs-cell"><option value="250">250 м</option><option value="500">500 м</option><option value="1000">1 км</option></select></div>
      <div class="field" style="width:230px"><label for="hs-level">Уровень зон</label><select id="hs-level"><option value="">Все</option><option value="high">Высокая концентрация</option><option value="medium">Средняя</option><option value="low">Умеренная</option></select></div>
      <div class="seg" role="group" aria-label="Слои карты"><label><input type="checkbox" id="lay-heat"> Тепло</label><label><input type="checkbox" id="lay-zones"> Зоны</label><label><input type="checkbox" id="lay-points"> Точки</label></div>
    </div><div id="map-note" class="muted small" style="margin-bottom:10px"></div><div id="map"></div>
    <div class="legend"><span><i style="background:${LEVEL_COLOR.high}"></i>Высокая концентрация</span><span><i style="background:${LEVEL_COLOR.medium}"></i>Средняя</span><span><i style="background:${LEVEL_COLOR.low}"></i>Умеренная</span>
      <span>Цвет дублируется текстом в таблице и во всплывающих окнах.</span></div></div>
    <div class="card flush"><div class="card-h" style="padding:18px 20px 0"><div><h2>Рейтинг зон концентрации ДТП</h2><div class="sub" id="hs-note"></div></div></div>
      <div class="tablewrap" style="margin-top:12px"><table id="hs-table"><thead><tr><th>#</th><th>Уровень</th><th class="num">ДТП</th><th class="num">Тяжёлых</th><th class="num">Смертельных</th><th>Район</th><th>Координаты</th></tr></thead><tbody></tbody></table></div></div>`;
  $("hs-cell").value = mp.cell; $("hs-level").value = mp.level; $("lay-heat").checked = mp.heat; $("lay-zones").checked = mp.zones; $("lay-points").checked = mp.points;
  map = L.map("map", { zoomControl: true }).setView([42.8746, 74.5698], 12);
  tiles = L.tileLayer(TILE_URL, { maxZoom: 19, attribution: "© OpenStreetMap" }).addTo(map);
  zoneLayer = L.layerGroup(); pointLayer = L.layerGroup(); heatLayer = null;
  const sync = () => {
    mp.heat = $("lay-heat").checked; mp.zones = $("lay-zones").checked; mp.points = $("lay-points").checked;
    if (heatLayer) (mp.heat ? heatLayer.addTo(map) : map.removeLayer(heatLayer));
    mp.zones ? zoneLayer.addTo(map) : map.removeLayer(zoneLayer); mp.points ? pointLayer.addTo(map) : map.removeLayer(pointLayer);
  };
  ["lay-heat", "lay-zones", "lay-points"].forEach((id) => $(id).addEventListener("change", sync));
  ["hs-cell", "hs-level"].forEach((id) => $(id).addEventListener("change", () => { mp.cell = $("hs-cell").value; mp.level = $("hs-level").value; route(); }));
  $("map-note").innerHTML = `<span class="spinner"></span>Загружаю карту…`;
  const [m, h] = await Promise.all([cached("map?" + qs(), () => getJSON("/api/map?" + qs())),
    cached("hs?" + qs({ cell_m: mp.cell, level: mp.level }), () => getJSON("/api/hotspots?" + qs({ cell_m: mp.cell, level: mp.level })))]);
  if (!alive(tok)) return;
  const tb = document.querySelector("#hs-table tbody");
  if (!m.available) { $("map-note").textContent = m.message; tb.innerHTML = `<tr><td colspan="7">${emptyHTML(m.message)}</td></tr>`; return; }
  $("map-note").textContent = `Точек с координатами: ${fmt(m.total)}${m.sampled ? " (на тепловой карте показана выборка)" : ""}.`;
  const cs = m.heat.map((q) => q[2]).sort((a, b) => a - b), hmax = Math.max(1, cs[Math.floor(cs.length * 0.95)] || 1);
  heatLayer = typeof L.heatLayer === "function" ? L.heatLayer(m.heat, { radius: 14, blur: 18, minOpacity: 0.3, max: hmax }) : null;
  m.markers.forEach((p) => L.circleMarker([p.lat, p.lon], { radius: 4, color: SEV_COLOR[p.severity] || "#667085", weight: 1, fillOpacity: 0.7 })
    .bindPopup(`Тяжесть: ${esc(SEV_TXT[p.severity] || "не указана")}<br>Район: ${esc(p.region || "—")}`).addTo(pointLayer));
  h.cells.forEach((c) => {
    const b = [[c.lat - c.dlat / 2, c.lon - c.dlon / 2], [c.lat + c.dlat / 2, c.lon + c.dlon / 2]];
    L.rectangle(b, { color: LEVEL_COLOR[c.level], weight: 2, fillOpacity: 0.15 }).bindPopup(`<b>Зона №${c.rank}</b> — ${esc(c.level_label)}<br>ДТП: ${c.count}, тяжёлых: ${c.severe}, смертельных: ${c.fatal}`).addTo(zoneLayer);
  });
  tb.innerHTML = h.cells.length ? h.cells.map((c) => `<tr><td>${c.rank}</td><td><span class="tag ${c.level}">${esc(c.level_label)}</span></td><td class="num">${fmt(c.count)}</td>
    <td class="num">${fmt(c.severe)} (${pct(c.severe_share)})</td><td class="num">${fmt(c.fatal)}</td><td>${esc(c.region || "—")}</td><td class="muted">${c.lat}, ${c.lon}</td></tr>`).join("")
    : `<tr><td colspan="7">${emptyHTML("Нет зон выбранного уровня")}</td></tr>`;
  $("hs-note").textContent = h.note || "";
  if (m.heat.length) map.fitBounds(L.latLngBounds(m.heat.map((q) => [q[0], q[1]])).pad(0.05), { maxZoom: 15 });
  sync();
};

/* ---------- Подробный разбор (данные хранилища) ---------- */
RENDER.dash = async (body, tok) => {
  const p = new URLSearchParams(); const f = state.dash;
  if (f.y0) p.set("year_from", f.y0); if (f.y1) p.set("year_to", f.y1); if (f.region) p.set("region", f.region);
  let d;
  try { d = await cached("dash?" + p, () => getJSON("/api/dashboard?" + p)); }
  catch (e) { if (e.status === 409) { body.innerHTML = emptyHTML("Подробный разбор пока недоступен", e.message, "layout"); return; } throw e; }
  if (!alive(tok)) return;
  const k = d.kpi;
  body.innerHTML = `<div class="card"><div class="row"><div class="field" style="width:140px"><label for="d-y0">Год с</label><select id="d-y0"></select></div>
      <div class="field" style="width:140px"><label for="d-y1">Год по</label><select id="d-y1"></select></div>
      <div class="field" style="width:220px"><label for="d-region">Район</label><select id="d-region"></select></div>
      <button class="btn primary" id="d-apply">${icon("check")}Показать</button></div></div>
    <div class="kpis">${kpi("alert", fmt(k.total), "ДТП") + kpi("users", fmt(k.casualties), "пострадавших", "red") + kpi("activity", pct(k.severe_share), "доля тяжёлых и смертельных", "amber") + kpi("alert", fmt(k.fatal), "со смертельным исходом", "red")}</div>
    ${d.insights.length ? `<div class="card"><div class="card-h"><div><h2>Главное из данных</h2><div class="sub">Автоматические выводы по цифрам — это описание истории, а не прогноз.</div></div></div><ul class="checks">${d.insights.map((x) => `<li>${icon("check")}<span>${esc(x)}</span></li>`).join("")}</ul></div>` : ""}
    <div class="grid g2"><div class="card"><div class="card-h"><h2>Динамика по месяцам и тяжести</h2></div><div id="c1" class="chart"></div></div>
      <div class="card"><div class="card-h"><h2>Год к году</h2></div><div id="c2" class="chart"></div></div></div>
    <div class="grid g2"><div class="card"><div class="card-h"><div><h2>Когда происходят ДТП</h2><div class="sub">День недели × час суток</div></div></div><div id="c3" class="chart"></div></div>
      <div class="card"><div class="card-h"><div><h2>Доля тяжёлых ДТП по часам, %</h2></div></div><div id="c4" class="chart"></div></div></div>
    <div class="grid g2"><div class="card"><div class="card-h"><h2>Погода и тяжесть</h2></div><div id="c5" class="chart"></div></div>
      <div class="card"><div class="card-h"><h2>Время суток</h2></div><div id="c6" class="chart"></div></div></div>
    <div class="grid g2"><div class="card"><div class="card-h"><h2>Районы</h2></div><div id="c7" class="chart"></div></div>
      <div class="card flush"><div class="card-h" style="padding:18px 20px 0"><h2>Топ-10 мест (ячейки ~500 м)</h2></div><div class="tablewrap" style="margin-top:12px"><table><thead><tr><th>#</th><th>Район</th><th class="num">ДТП</th><th class="num">Тяжёлых</th><th class="num">Доля</th></tr></thead><tbody>
      ${d.zones.map((z) => `<tr><td>${z.rank}</td><td>${esc(z.region)}</td><td class="num">${fmt(z.n)}</td><td class="num">${fmt(z.severe)}</td><td class="num">${pct(z.severe_share)}</td></tr>`).join("")}</tbody></table></div></div></div>`;
  fillSelect($("d-y0"), d.meta.years, "Все"); fillSelect($("d-y1"), d.meta.years, "Все"); fillSelect($("d-region"), d.meta.regions, "Все");
  $("d-y0").value = f.y0 || ""; $("d-y1").value = f.y1 || ""; $("d-region").value = f.region || "";
  $("d-apply").onclick = () => { state.dash = { y0: $("d-y0").value, y1: $("d-y1").value, region: $("d-region").value }; route(); };
  if (!k.total) { ["c1", "c2", "c3", "c4", "c5", "c6", "c7"].forEach((i) => chartEmpty(i)); return; }
  const key = (r) => `${r.year}-${String(r.month).padStart(2, "0")}`, keys = [...new Set(d.monthly.map(key))];
  draw("c1", [3, 2, 1, 0].filter((sv) => d.monthly.some((r) => r.sev === sv)).map((sv) => ({ type: "bar", name: SEVN[sv], x: keys,
    y: keys.map((kk) => d.monthly.filter((r) => key(r) === kk && r.sev === sv).reduce((a, r) => a + r.n, 0)), marker: { color: PAL.sev[sv] } })), { barmode: "stack", yaxis: { title: "Число ДТП" } });
  const years = [...new Set(d.monthly.map((r) => r.year))];
  draw("c2", years.map((y) => ({ type: "scatter", mode: "lines+markers", name: String(y), x: MN, y: MN.map((_, i) => d.monthly.filter((r) => r.year === y && r.month === i + 1).reduce((a, r) => a + r.n, 0)) })), { yaxis: { title: "Число ДТП" } });
  const z = WD.map((_, w) => Array.from({ length: 24 }, (_, h) => d.heat.filter((r) => r.weekday === w && r.hour === h).reduce((a, r) => a + r.n, 0)));
  draw("c3", [{ type: "heatmap", z, x: Array.from({ length: 24 }, (_, h) => h), y: WD, colorscale: "YlOrRd", hovertemplate: "%{y}, %{x}:00 — %{z} ДТП<extra></extra>" }], { xaxis: { title: "Час суток", dtick: 2 }, margin: { t: 12, r: 10, b: 48, l: 40 } });
  const byH = Array.from({ length: 24 }, (_, h) => { const rs = d.heat.filter((r) => r.hour === h), n = rs.reduce((a, r) => a + r.n, 0); return n ? (rs.reduce((a, r) => a + r.severe, 0) / n) * 100 : null; });
  draw("c4", [{ type: "scatter", mode: "lines+markers", x: Array.from({ length: 24 }, (_, h) => h), y: byH, line: { color: "#e5484d", width: 2.5 }, name: "доля тяжёлых, %" }], { xaxis: { title: "Час суток", dtick: 2 }, yaxis: { title: "%" } });
  const ws = [...new Set(d.weather.map((r) => r.weather))];
  draw("c5", [3, 2, 1, 0].filter((sv) => d.weather.some((r) => r.sev === sv)).map((sv) => ({ type: "bar", name: SEVN[sv], x: ws, y: ws.map((w) => d.weather.filter((r) => r.weather === w && r.sev === sv).reduce((a, r) => a + r.n, 0)), marker: { color: PAL.sev[sv] } })), { barmode: "stack" });
  draw("c6", [{ type: "bar", x: d.parts.map((q) => q.part), y: d.parts.map((q) => q.n), marker: { color: PAL.brand }, text: d.parts.map((q) => `тяжёлых ${((q.severe / q.n) * 100).toFixed(1)}%`), textposition: "auto" }], { yaxis: { title: "Число ДТП" } });
  barChart("c7", d.regions.map((r) => ({ k: r.region, n: r.n })), { xt: "Число ДТП", horiz: true });
};

/* ---------- Спросить данные (ИИ-ассистент) ---------- */
RENDER.ask = async (body, tok) => {
  const st = await cached("aist", () => getJSON("/api/ai/status")); if (!alive(tok)) return;
  body.innerHTML = `<div class="card"><div class="card-h"><div><h2>Ваш вопрос</h2><div class="sub">Например: «В каком районе больше всего ДТП зимой?» Ассистент понимает вопросы про районы, время, погоду и тяжесть.</div></div></div>
      <form class="ask" id="ask-form"><input type="text" id="as-q" maxlength="500" placeholder="Задайте вопрос по данным…" aria-label="Вопрос по данным" required>
        ${st.can_choose_engine ? `<select id="as-engine" style="width:130px" aria-label="Режим"><option value="auto">auto</option><option value="rules">rules</option><option value="llm">llm${st.llm_available ? "" : " (нет ключа)"}</option></select>` : ""}
        <button class="btn primary" type="submit">${icon("send")}Спросить</button></form>
      <div class="row" style="margin-top:14px;gap:8px"><span class="muted small" style="margin-right:4px">Попробуйте:</span>${st.examples.map((q) => `<button type="button" class="chip-btn" data-q="${esc(q)}">${esc(q)}</button>`).join("")}</div></div>
    <div id="as-out"></div>`;
  const ask = async (q) => {
    $("as-q").value = q; $("as-out").innerHTML = `<div class="card">${loadingHTML("Анализирую данные…")}</div>`;
    try {
      const r = await postJSON("/api/ai/ask", { question: q, engine: $("as-engine")?.value || "auto" });
      let h = `<div class="card"><div class="answer">${esc(r.answer)}</div>`;
      if (r.understood?.length) h += `<p><span class="muted small">Как понят вопрос: </span>${r.understood.filter(Boolean).map((u) => `<span class="chip">${esc(u)}</span>`).join("")}</p>`;
      if (r.suggestions) h += `<p class="muted small">Попробуйте так: ${r.suggestions.slice(0, 5).map((s) => `<button type="button" class="chip-btn" data-q="${esc(s)}">${esc(s)}</button>`).join(" ")}</p>`;
      if (r.chart) h += `<div id="as-chart" class="chart" style="min-height:280px"></div>`;
      if (r.rows?.length) h += htmlTable(r.columns, r.rows, { max: 50 });
      if (r.sql) h += `<details><summary>SQL-запрос (${esc(r.engine)}, ${r.seconds} с)</summary><pre>${esc(r.sql)}</pre></details>`;
      $("as-out").innerHTML = h + `</div>`;
      $("as-out").querySelectorAll("[data-q]").forEach((b) => (b.onclick = () => ask(b.dataset.q)));
      if (r.chart) draw("as-chart", [{ type: r.chart.kind === "line" ? "scatter" : "bar", x: r.chart.x, y: r.chart.y, marker: { color: PAL.brand }, line: { color: PAL.brand } }], { title: { text: r.chart.title, font: { size: 13 } }, margin: { t: 36, r: 10, b: 60, l: 54 } });
    } catch (e) { $("as-out").innerHTML = `<div class="card">${callout(e.message, "err")}</div>`; }
  };
  $("ask-form").onsubmit = (e) => { e.preventDefault(); const q = $("as-q").value.trim(); if (q) ask(q); };
  body.querySelectorAll("[data-q]").forEach((b) => (b.onclick = () => ask(b.dataset.q)));
};

/* ---------- Прогноз по дням ---------- */
RENDER.forecast = async (body, tok) => {
  const o = state.options, fp = state.fc || (state.fc = { region: "", h: "30" });
  body.innerHTML = `<div class="card"><div class="row"><div class="field" style="width:230px"><label for="fc-region">Район</label><select id="fc-region"></select></div>
      <div class="field" style="width:170px"><label for="fc-h">Горизонт прогноза</label><select id="fc-h"><option value="14">14 дней</option><option value="30">30 дней</option><option value="60">60 дней</option><option value="90">90 дней</option></select></div>
      <button class="btn primary" id="fc-run">${icon("play")}Построить прогноз</button></div></div><div id="fc-out"></div>`;
  fillSelect($("fc-region"), o.regions, "Все районы"); $("fc-region").value = fp.region; $("fc-h").value = fp.h;
  const run = async () => {
    fp.region = $("fc-region").value; fp.h = $("fc-h").value;
    const p = new URLSearchParams({ horizon: fp.h }); if (fp.region) p.set("region", fp.region);
    $("fc-out").innerHTML = `<div class="card">${loadingHTML("Считаю прогноз…")}</div>`;
    try {
      const f = await cached("fc?" + p, () => getJSON("/api/ai/forecast?" + p)); if (!alive(tok)) return; const m = f.metrics, s = f.summary;
      $("fc-out").innerHTML = `<div class="kpis">${kpi("activity", num(s.avg_daily_history, 1), "ДТП в день в среднем за историю") + kpi("trend", num(s.avg_daily_forecast, 1), "ДТП в день в прогнозе", "amber") + kpi("alert", fmt(s.total_forecast), `всего за ${f.horizon} дн.`, "red")}</div>
        <div class="card"><div class="card-h"><div><h2>Ожидаемое число ДТП по дням</h2><div class="sub">Яркая линия — прогноз, голубая полоса — диапазон, в который с вероятностью 80% попадали дни на проверке.</div></div></div><div id="ch-fc" class="chart" style="min-height:360px"></div></div>
        <div class="card"><div class="card-h"><div><h2>Насколько можно доверять прогнозу</h2><div class="sub">Модель проверена на последних ${m.backtest_days} днях истории, которые она «не видела».</div></div></div>
          <div class="mini-stats"><div><b>${num(m.model.mae, 1)}</b><span>средняя ошибка модели, ДТП/день</span></div><div><b>${num(m.naive.mae, 1)}</b><span>ошибка простой базовой оценки</span></div><div><b>${pct(m.model.wape)}</b><span>относительная ошибка модели</span></div></div>
          <p class="muted small" style="margin-top:12px">${esc(m.interval)}. ${esc(f.method)}</p>${callout(f.disclaimer, "info")}</div>`;
      const x = f.forecast.map((r) => r.date);
      draw("ch-fc", [{ type: "scatter", mode: "lines", name: "история", x: f.history.map((r) => r.date), y: f.history.map((r) => r.n), line: { color: "#94a3b8", width: 1.5 } },
        { type: "scatter", mode: "lines", x, y: f.forecast.map((r) => r.hi), line: { width: 0 }, showlegend: false, hoverinfo: "skip" },
        { type: "scatter", mode: "lines", name: "диапазон 80%", x, y: f.forecast.map((r) => r.lo), fill: "tonexty", fillcolor: "rgba(59,108,255,.2)", line: { width: 0 } },
        { type: "scatter", mode: "lines", name: "прогноз", x, y: f.forecast.map((r) => r.yhat), line: { color: PAL.brand, width: 2.8 } }], { yaxis: { title: "ДТП в день" } });
    } catch (e) { $("fc-out").innerHTML = `<div class="card">${callout(e.message, "err")}</div>`; }
  };
  $("fc-run").onclick = run; run();
};

/* ---------- Зоны внимания ---------- */
RENDER.zones = async (body, tok) => {
  const o = state.options, zp = state.zp || (state.zp = { wd: "", part: "", region: "", metric: "all" });
  body.innerHTML = `<div class="card"><div class="row">
      <div class="field" style="width:170px"><label for="pt-wd">День недели</label><select id="pt-wd"></select></div>
      <div class="field" style="width:170px"><label for="pt-part">Часть суток</label><select id="pt-part"><option value="">Любая</option><option>Ночь</option><option>Утро</option><option>День</option><option>Вечер</option></select></div>
      <div class="field" style="width:210px"><label for="pt-region">Район</label><select id="pt-region"></select></div>
      <div class="field" style="width:190px"><label for="pt-metric">Считать</label><select id="pt-metric"><option value="all">все ДТП</option><option value="severe">только тяжёлые ДТП</option></select></div>
      <button class="btn primary" id="pt-run">${icon("search")}Показать</button></div></div><div id="pt-out"></div>`;
  fillSelect($("pt-wd"), o.weekdays, "Любой"); fillSelect($("pt-region"), o.regions, "Все районы");
  $("pt-wd").value = zp.wd; $("pt-part").value = zp.part; $("pt-region").value = zp.region; $("pt-metric").value = zp.metric;
  const run = async () => {
    Object.assign(zp, { wd: $("pt-wd").value, part: $("pt-part").value, region: $("pt-region").value, metric: $("pt-metric").value });
    const p = new URLSearchParams({ metric: zp.metric, top: 10 }); if (zp.wd) p.set("weekday", zp.wd); if (zp.part) p.set("part", zp.part); if (zp.region) p.set("region", zp.region);
    $("pt-out").innerHTML = `<div class="card">${loadingHTML()}</div>`;
    try {
      const r = await cached("pt?" + p, () => getJSON("/api/ai/patrol?" + p)); if (!alive(tok)) return;
      if (!r.cells.length) { $("pt-out").innerHTML = `<div class="card">${emptyHTML("Нет данных для выбранного интервала")}</div>`; return; }
      const mx = Math.max(...r.cells.map((c) => c.expected), 0.0001);
      $("pt-out").innerHTML = `<div class="card flush"><div class="card-h" style="padding:18px 20px 0"><div><h2>Где ожидается больше всего ДТП</h2><div class="sub">Топ-10 ячеек карты (~500 м). История: ${Math.round(r.weeks)} нед.</div></div></div><div class="tablewrap" style="margin-top:12px"><table>
        <thead><tr><th>#</th><th>Район</th><th>Ожидается за выбранный интервал</th><th class="num">Было за период</th><th class="num">Доля тяжёлых</th><th>Координаты</th></tr></thead><tbody>
        ${r.cells.map((c) => `<tr><td>${c.rank}</td><td>${esc(c.region)}</td><td><div class="bar-cell"><i style="width:${Math.max(4, (c.expected / mx) * 130)}px"></i><b>${num(c.expected, 2)}</b></div></td><td class="num">${fmt(c.observed)}</td><td class="num">${pct(c.severe_share)}</td><td class="muted">${c.lat}, ${c.lon}</td></tr>`).join("")}</tbody></table></div></div>
        ${callout(r.note, "info")}`;
    } catch (e) { $("pt-out").innerHTML = `<div class="card">${callout(e.message, "err")}</div>`; }
  };
  $("pt-run").onclick = run; run();
};

/* ---------- Оценка условий ---------- */
RENDER.risk = async (body, tok) => {
  const o = state.options, rp = state.rp || (state.rp = { hour: 18, weekday: "4", month: "1", region: "неизвестно", weather: "неизвестно", road: "неизвестно", veh: 2 });
  body.innerHTML = `<div class="grid g2">
    <div class="card"><div class="card-h"><div><h2>Условия</h2><div class="sub">Заполните поля и нажмите «Оценить».</div></div></div>
      <form id="rk-form" class="form-grid" style="grid-template-columns:repeat(2,minmax(0,1fr))">
        <div class="field"><label for="p-hour">Час (0–23)</label><input type="number" id="p-hour" min="0" max="23"></div>
        <div class="field"><label for="p-weekday">День недели</label><select id="p-weekday"></select></div>
        <div class="field"><label for="p-month">Месяц</label><select id="p-month"></select></div>
        <div class="field"><label for="p-veh">Число машин</label><input type="number" id="p-veh" min="1" max="10"></div>
        <div class="field"><label for="p-region">Район</label><select id="p-region"></select></div>
        <div class="field"><label for="p-weather">Погода</label><select id="p-weather"></select></div>
        <div class="field" style="grid-column:1/-1"><label for="p-road">Состояние дороги</label><select id="p-road"></select></div>
        <button class="btn primary" type="submit" style="grid-column:1/-1">${icon("zap")}Оценить условия</button></form></div>
    <div><div class="card" id="rk-out">${loadingHTML("Считаю…")}</div><div class="card" id="rk-model"></div></div></div>`;
  fillSelect($("p-weekday"), o.weekdays); fillSelect($("p-month"), MONTHS_RU.map((m, i) => ({ value: i + 1, label: m[0].toUpperCase() + m.slice(1) })));
  fillSelect($("p-region"), ["неизвестно", ...o.regions]); fillSelect($("p-weather"), ["неизвестно", ...o.weather]); fillSelect($("p-road"), ["неизвестно", ...o.road_conditions]);
  const ids = { hour: "p-hour", weekday: "p-weekday", month: "p-month", region: "p-region", weather: "p-weather", road: "p-road", veh: "p-veh" };
  Object.entries(ids).forEach(([k, id]) => ($(id).value = rp[k]));
  const run = async () => {
    Object.entries(ids).forEach(([k, id]) => (rp[k] = $(id).value));
    const b = { hour: +rp.hour, weekday: +rp.weekday, month: +rp.month, region: rp.region, weather: rp.weather, road_condition: rp.road, vehicles: +rp.veh };
    if (!(b.hour >= 0 && b.hour <= 23) || !(b.vehicles >= 1)) { toast("Проверьте значения: час 0–23, машин не меньше 1.", "err"); return; }
    try {
      const r = await postJSON("/api/ml/predict", b); if (!alive(tok)) return;
      const c = r.category;
      $("rk-out").innerHTML = `<div class="card-h"><h2>Результат</h2></div><span class="tag ${c}">${esc(r.category_label)}</span>
        <div class="risk-scale" aria-hidden="true"><div class="${c === "low" ? "on low" : ""}">Пониженный</div><div class="${c === "medium" ? "on medium" : ""}">Средний</div><div class="${c === "high" ? "on high" : ""}">Повышенный</div></div>
        <p class="muted small">Индекс модели: <b>${num(r.score, 2)}</b>. ${esc(r.explanation)}</p>${callout(r.disclaimer, "warn", "alert")}`;
    } catch (e) { $("rk-out").innerHTML = `<div class="card-h"><h2>Результат</h2></div>${callout(/не обучена/i.test(e.message) ? "Модель ещё не готова. Загляните позже." : e.message, "warn")}`; }
  };
  $("rk-form").onsubmit = (e) => { e.preventDefault(); run(); };
  run();
  try {
    const m = await cached("mlov", () => getJSON("/api/ml/overview")); if (!alive(tok)) return;
    $("rk-model").innerHTML = m.trained ? `<div class="card-h"><div><h2>Насколько модель надёжна</h2><div class="sub">${esc(m.task || "")}</div></div></div>
      <div class="mini-stats"><div><b>${num(m.roc_auc, 2)}</b><span>ROC-AUC (0,5 — угадывание, 1 — идеал)</span></div><div><b>${num(m.f1, 2)}</b><span>F1 модели</span></div><div><b>${num(m.baseline_f1, 2)}</b><span>F1 простой базовой оценки</span></div></div>
      <p class="muted small" style="margin-top:12px">Проверено на ${fmt(m.n_test)} ДТП ${m.test_period ? `за период ${esc(m.test_period.join(" — "))}` : ""}, которые не использовались при обучении.</p>` : `<p class="muted">Модель ещё не обучена.</p>`;
  } catch { $("rk-model")?.remove(); }
};

/* ---------- О системе ---------- */
RENDER.about = async (body, tok) => {
  const a = await getJSON("/api/about"); if (!alive(tok)) return;
  const d = a.dataset;
  body.innerHTML = `<div class="grid g2"><div class="card"><div class="card-h"><h2>Что это</h2></div>
      <p>SafeRoad AI — учебная платформа для анализа исторических данных о ДТП. Путь данных: <b>загрузка → проверка и очистка → хранение → аналитика → карта и зоны концентрации → модели ИИ → экспорт</b>.</p>
      <p class="muted">Платформа показывает закономерности в прошлом. Она не заменяет официальные системы мониторинга и не даёт гарантий безопасности.</p></div>
    <div class="card"><div class="card-h"><h2>Набор данных</h2></div>${d ? `<ul class="clean" style="list-style:none;padding:0;margin:0"><li><b>Название:</b> ${esc(d.name)}</li><li><b>Источник:</b> ${esc(d.source)}</li><li><b>Записей после очистки:</b> ${fmt(d.rows)}</li><li><b>Обновлён:</b> ${esc(d.updated_at)}</li><li><b>Версия правил обработки:</b> ${esc(a.processing_version)}</li></ul>` : `<p class="muted">Данные не загружены.</p>`}</div></div>
    <div class="grid g2"><div class="card"><div class="card-h"><h2>Как обрабатываются данные</h2></div><ul class="checks">${a.rules.map((x) => `<li>${icon("check")}<span>${esc(x)}</span></li>`).join("")}</ul></div>
    <div class="card"><div class="card-h"><h2>Как работает ИИ</h2></div>
      <p><b>Прогноз по дням</b> — статистическая модель по тренду, дню недели и сезону; проверяется на последних днях истории.</p>
      <p><b>Зоны внимания</b> — ожидаемое число ДТП на участок карты в выбранное время; сглаживание не даёт случайным всплескам попасть в топ.</p>
      <p><b>Оценка условий</b> — модель относит условия к пониженной, средней или повышенной категории по сходству с прошлыми тяжёлыми ДТП. Обучение идёт на более ранних данных, проверка — на более поздних.</p>
      <p><b>Спросить данные</b> — вопрос на русском превращается в безопасный запрос только на чтение.</p></div></div>
    <div class="card"><div class="card-h"><h2>Ограничения</h2></div>${callout("Важно: результаты нельзя считать официальным предупреждением или вероятностью конкретной аварии.", "warn", "alert")}<ul class="clean">${a.limitations.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`;
};

/* =============================== старт =============================== */
(async function init() {
  renderShell();
  document.addEventListener("themechange", () => route());
  window.addEventListener("hashchange", route);
  renderAdminLink();
  try {
    const [ds, o] = await Promise.all([getJSON("/api/dataset"), getJSON("/api/options")]);
    state.options = o;
    if (ds.available) { state.dataset = ds; const pill = $("ds-pill"); pill.hidden = false; pill.textContent = `${fmt(ds.rows)} ДТП · ${o.period[0].slice(0, 4)}–${o.period[1].slice(0, 4)}`; }
  } catch (e) { state.noData = e.message; }
  route();
})();
