/* SafeRoad AI — панель администратора.
   Файл отдаётся сервером только после входа (маршрут /admin-assets/console.js), посетителям сайта он недоступен.
   Все запросы идут на /api/admin/*, которые дополнительно защищены на сервере. */

const PAGES = [
  { id: "overview", group: "Управление", title: "Обзор системы", icon: "home",
    lead: "Состояние данных, хранилищ и моделей — всё, что нужно проверить перед показом." },
  { id: "import", group: "Данные", title: "Импорт данных", icon: "upload",
    lead: "Загрузите CSV, проверьте отчёт о качестве и при необходимости запустите обработку заново." },
  { id: "dwh", group: "Данные", title: "Хранилище данных", icon: "database",
    lead: "Звёздная схема: измерения, таблица фактов и агрегаты для дашбордов и ИИ." },
  { id: "cassandra", group: "Данные", title: "Cassandra", icon: "server",
    lead: "Быстрые запросы по ключу раздела: лента событий и дневные ряды." },
  { id: "sql", group: "Аналитика", title: "Ad hoc SQL", icon: "terminal",
    lead: "Свободные запросы SELECT к хранилищу. Только чтение — защита работает на двух уровнях." },
  { id: "model", group: "Аналитика", title: "Модель ИИ", icon: "cpu",
    lead: "Обучение модели оценки тяжести ДТП, метрики на тестовой выборке и калибровка." },
  { id: "logs", group: "Система", title: "Журнал действий", icon: "file",
    lead: "Последние записи журнала: загрузки, обработка, входы в панель, ошибки." },
];

const state = { nav: 0 };
const view = $("view");
const alive = (t) => t === state.nav;
const fail = (e) => { if (e.status === 401) { location.reload(); return; } toast(e.message, "err"); };

/* =============================== каркас =============================== */
function renderShell() {
  $("brand").innerHTML = LOGO + `<div><b>SafeRoad AI</b><span>Панель управления</span></div>`;
  $("role-badge").innerHTML = icon("shield") + "Администратор";
  const groups = [...new Set(PAGES.map((p) => p.group))];
  $("nav").innerHTML = groups.map((g) => `<div class="nav-title">${esc(g)}</div>` +
    PAGES.filter((p) => p.group === g).map((p) => `<a href="#/${p.id}" data-page="${p.id}">${icon(p.icon)}<span>${esc(p.title)}</span></a>`).join("")).join("");
  $("to-site").innerHTML = icon("ext") + "<span>Открыть сайт</span>";
  $("logout").innerHTML = icon("logout") + "<span>Выйти</span>";
  $("logout").onclick = async () => { try { await postJSON("/api/auth/logout"); } finally { location.href = "/admin"; } };
  document.querySelector("[data-burger]").innerHTML = icon("menu");
  themeButton($("theme-btn")); setupNavDrawer();
}
const pageHead = (p, extra = "") => `<div class="page-head"><div><h1>${esc(p.title)}</h1><p class="lead">${esc(p.lead)}</p></div><div>${extra}</div></div>`;
let logTimer = null;
async function route() {
  clearInterval(logTimer);
  const hash = (location.hash || "").replace(/^#\/?/, "");
  const page = PAGES.find((p) => p.id === hash) || PAGES[0];
  const tok = ++state.nav;
  document.querySelectorAll("#nav a").forEach((a) => (a.dataset.page === page.id ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  $("crumb").textContent = `Администратор · ${page.title}`;
  document.title = `${page.title} — панель администратора`;
  view.innerHTML = `<div class="page" id="page">${pageHead(page)}<div id="body">${skeleton(140)}</div></div>`;
  window.scrollTo({ top: 0 });
  try { await RENDER[page.id]($("body"), tok); }
  catch (e) {
    if (e.status === 401) return location.reload();
    if (!alive(tok)) return;
    $("body").innerHTML = callout(e.message, "err") + `<button class="btn" id="retry">${icon("refresh")}Повторить</button>`; $("retry").onclick = route;
  }
}

/* =============================== вспомогательное =============================== */
function qualityHTML(r) {
  const miss = Object.entries(r.missing).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${fmt(v)}</td></tr>`).join("");
  const k = (ic, v, l, tone = "") => `<div class="kpi ${tone}"><div class="ico">${icon(ic)}</div><div><div class="v">${fmt(v)}</div><div class="l">${l}</div></div></div>`;
  return `<div class="kpis">${k("file", r.rows_in, "строк в файле") + k("check", r.rows_out, "строк после очистки", "green") + k("layers", r.removed.duplicates, "дубликатов удалено", "amber") + k("clock", r.removed.invalid_date, "исключено из-за даты", "amber") + k("pin", r.coords_invalid, "неверных координат обнулено", "red")}</div>
    <p class="muted small">Распознанные колонки: ${Object.entries(r.mapping).map(([k2, v]) => `${esc(v)} → <b>${esc(k2)}</b>`).join(", ")}. Период: ${esc(r.period.join(" … "))}. Версия правил: ${esc(r.processing_version)}.</p>
    <div class="grid g2"><div><h3 style="margin-bottom:8px;font-size:15px">Пропуски по полям</h3><div class="tablewrap"><table><thead><tr><th>Поле</th><th class="num">Пустых</th></tr></thead><tbody>${miss}</tbody></table></div></div>
    <div><h3 style="margin-bottom:8px;font-size:15px">Правила очистки</h3><ul class="clean">${r.rules.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div></div>`;
}
const stat = (ok, text) => `<span class="status"><i class="dot ${ok === true ? "ok" : ok === false ? "bad" : "warn"}"></i>${esc(text)}</span>`;

const RENDER = {};

/* ---------- Обзор ---------- */
RENDER.overview = async (body, tok) => {
  const o = await getJSON("/api/admin/overview"); if (!alive(tok)) return;
  const d = o.dataset, dw = o.dwh, c = o.cassandra, m = o.model;
  const dwBuilt = dw && dw.initialized && (dw.datasets || []).length > 0;
  const card = (ic, title, ok, big, sub, link) => `<div class="sys"><div class="sys-h">${icon(ic)}${title}<i class="dot ${ok === true ? "ok" : ok === false ? "bad" : "warn"}"></i></div><b class="big">${big}</b><span class="muted small">${sub}</span>${link ? `<a class="more" href="${link[0]}">${link[1]} →</a>` : ""}</div>`;
  body.innerHTML = `<div class="sys-grid">
      ${card("upload", "Набор данных", !!d, d ? esc(d.name) : "Нет данных", d ? `${fmt(d.rows_out)} из ${fmt(d.rows_in)} строк после очистки · правила v${esc(d.processing_version)}` : "Загрузите CSV, чтобы сайт заработал.", ["#/import", d ? "Отчёт и загрузка" : "Загрузить данные"])}
      ${card("database", "Хранилище данных", dwBuilt, dwBuilt ? `${fmt(dw.datasets[0].fact_rows)} фактов` : "Не построено", dwBuilt ? `построено ${esc(dw.datasets[0].built_at)} за ${dw.datasets[0].seconds} с` : "Подробный разбор и ИИ-ассистент ждут хранилище.", ["#/dwh", "Управление"])}
      ${card("server", "Cassandra", c.available ? (c.loaded.length ? true : null) : null, c.available ? "Подключена" : "Не подключена", c.available ? (c.loaded.length ? `загружено наборов: ${c.loaded.length}` : "Данные не загружены") : esc(c.message || "Необязательный компонент — сайт работает без неё."), ["#/cassandra", "Открыть"])}
      ${card("cpu", "Модель ИИ", m.trained, m.trained ? esc(m.name || "Обучена") : "Не обучена", m.trained ? `ROC-AUC на тесте: ${num(m.roc_auc, 3)}` : "Без модели «Оценка условий» на сайте недоступна.", ["#/model", m.trained ? "Метрики" : "Обучить"])}
      ${card("zap", "Языковая модель (Claude)", o.llm_available ? true : null, o.llm_available ? "Ключ задан" : "Ключа нет", o.llm_available ? (o.public_llm ? "Доступна и посетителям (PUBLIC_LLM=1)" : "Только вам; посетители работают в режиме rules") : "Ассистент работает по правилам. Для llm задайте ANTHROPIC_API_KEY.")}
      ${card("server", "Режим обработки", true, esc(o.backend), `версия приложения ${esc(o.version)}`)}
    </div>
    <div class="grid g2"><div class="card"><div class="card-h"><h2>Кто что видит</h2></div><div class="roles">
        <div><span class="tag ok">Посетитель</span><ul class="clean"><li>Главная, аналитика, карта, подробный разбор</li><li>Прогноз, зоны внимания, оценка условий, вопросы к данным</li><li>Экспорт сводки в CSV (только агрегаты)</li></ul></div>
        <div><span class="tag warn">Администратор</span><ul class="clean"><li>Всё перечисленное слева</li><li>Загрузка и повторная обработка данных</li><li>Хранилище, Cassandra, SQL, обучение модели, журнал</li></ul></div></div>
      <p class="muted small" style="margin-top:12px">Разделение работает на сервере: адреса <code>/api/admin/*</code> без входа возвращают 401, а страницы этой панели посетителям не отдаются.</p></div>
    <div class="card"><div class="card-h"><h2>Быстрые действия</h2></div><div class="row center" style="gap:10px">
        <a class="btn primary" href="#/import">${icon("upload")}Загрузить данные</a><a class="btn" href="#/model">${icon("cpu")}Переобучить модель</a><a class="btn" href="/" target="_blank" rel="noopener">${icon("ext")}Открыть сайт</a></div>
      <p class="muted small" style="margin-top:14px">Совет: после новой загрузки сайт автоматически показывает последний набор. Переобучить модель стоит после загрузки новых данных.</p></div></div>`;
};

/* ---------- Импорт данных ---------- */
RENDER.import = async (body, tok) => {
  body.innerHTML = `<div class="card"><div class="card-h"><div><h2>Загрузка CSV</h2><div class="sub">Обязательная колонка — <b>date</b>. Остальные необязательны: id, time, latitude, longitude, region, weather, road_condition, severity, vehicles, casualties. Поддерживаются синонимы (в т. ч. STATS19), до 50 МБ.</div></div></div>
      <label class="drop" id="drop" for="up-file">${icon("upload")}<div><b id="drop-t">Перетащите CSV сюда или нажмите, чтобы выбрать файл</b></div><div class="muted small">Исходный файл сохранится отдельно от очищенных данных</div><input type="file" id="up-file" accept=".csv"></label>
      <div class="row" style="margin-top:14px"><div class="field grow" style="min-width:260px"><label for="up-source">Источник и лицензия</label><input type="text" id="up-source" placeholder="например: UK STATS19, OGL v3"></div>
        <button class="btn primary" id="btn-upload">${icon("play")}Загрузить и обработать</button></div></div>
    <div class="card" id="report-card"><div class="card-h"><h2>Отчёт о качестве данных</h2></div><div id="quality">${emptyHTML("Выберите набор ниже или загрузите файл", "", "file")}</div></div>
    <div class="card flush"><div class="card-h" style="padding:18px 20px 0"><div><h2>Загруженные наборы</h2><div class="sub">Сайт показывает самый свежий набор (верхняя строка).</div></div></div><div id="ds-wrap" style="margin-top:12px"></div></div>`;
  const drop = $("drop"), file = $("up-file");
  const pick = () => { $("drop-t").textContent = file.files[0] ? `${file.files[0].name} · ${(file.files[0].size / 1048576).toFixed(1).replace(".", ",")} МБ` : "Перетащите CSV сюда или нажмите, чтобы выбрать файл"; };
  file.onchange = pick;
  ["dragover", "dragenter"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => { if (e.dataTransfer.files.length) { file.files = e.dataTransfer.files; pick(); } });
  const showReport = async (id) => { try { $("quality").innerHTML = qualityHTML(await getJSON(`/api/admin/datasets/${id}/report`)); } catch (e) { fail(e); } };
  const list = async () => {
    const ds = await getJSON("/api/admin/datasets"); if (!alive(tok)) return ds;
    $("ds-wrap").innerHTML = ds.length ? `<div class="tablewrap"><table><thead><tr><th>ID</th><th>Файл</th><th>Источник</th><th class="num">Строк до</th><th class="num">После</th><th>Правила</th><th></th></tr></thead><tbody>${ds.map((d, i) => `<tr><td>${d.id}${i === 0 ? ` <span class="tag ok">на сайте</span>` : ""}</td><td>${esc(d.name)}</td><td>${esc(d.source)}</td><td class="num">${fmt(d.rows_in)}</td><td class="num">${fmt(d.rows_out)}</td><td>${esc(d.processing_version)}</td>
        <td><button class="btn sm" data-act="rep" data-id="${d.id}">Отчёт</button> <button class="btn sm" data-act="re" data-id="${d.id}">Обработать заново</button></td></tr>`).join("")}</tbody></table></div>` : emptyHTML("Нет загруженных наборов", "Загрузите первый CSV выше.", "database");
    return ds;
  };
  const ds = await list();
  if (ds.length) await showReport(ds[0].id);
  $("ds-wrap").onclick = async (e) => {
    const b = e.target.closest("button"); if (!b) return; const id = +b.dataset.id;
    if (b.dataset.act === "rep") { await showReport(id); $("report-card").scrollIntoView({ behavior: "smooth", block: "start" }); }
    if (b.dataset.act === "re") await withBusy(b, "Обработка…", async () => {
      try { const r = await postJSON(`/api/admin/datasets/${id}/reprocess`); $("quality").innerHTML = qualityHTML(r.report); toast("Повторная обработка завершена.", "ok"); await list(); } catch (err) { fail(err); }
    });
  };
  $("btn-upload").onclick = (e) => {
    const f = file.files[0]; if (!f) { toast("Выберите CSV-файл.", "err"); return; }
    withBusy(e.currentTarget, "Обработка…", async () => {
      const fd = new FormData(); fd.append("file", f); fd.append("source", $("up-source").value);
      try {
        const r = await (await api("/api/admin/upload", { method: "POST", body: fd })).json();
        $("quality").innerHTML = qualityHTML(r.report); file.value = ""; pick();
        toast(r.dwh_error ? `Файл загружен, но хранилище не построено: ${r.dwh_error}` : "Файл загружен, хранилище построено. Сайт уже показывает новые данные.", r.dwh_error ? "err" : "ok");
        await list(); $("report-card").scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (err) { fail(err); }
    });
  };
};

/* ---------- Хранилище данных ---------- */
RENDER.dwh = async (body, tok) => {
  const s = await getJSON("/api/admin/dwh/status"); if (!alive(tok)) return;
  body.innerHTML = `<div class="card"><div class="card-h"><div><h2>Слои данных</h2><div class="sub">Сырой CSV → очищенные записи <code>accidents</code> → хранилище: измерения, факты и агрегаты. Строится автоматически после загрузки.</div></div>
      <button class="btn primary" id="dwh-build">${icon("refresh")}Построить / перестроить</button></div>
    ${s.initialized ? `<div class="tablewrap"><table><thead><tr><th>Таблица</th><th class="num">Строк</th></tr></thead><tbody>${Object.entries(s.tables).map(([t, n]) => `<tr><td><code>${esc(t)}</code></td><td class="num">${fmt(n)}</td></tr>`).join("")}</tbody></table></div>
      <p class="muted small" style="margin-top:12px">Построено для наборов: ${s.datasets.map((m) => `#${m.dataset_id} (${esc(m.built_at)}, ${fmt(m.fact_rows)} фактов, ${m.seconds} с)`).join("; ") || "—"}</p>` : emptyHTML("Хранилище ещё не создано", "", "database")}</div>`;
  $("dwh-build").onclick = (e) => withBusy(e.currentTarget, "Построение…", async () => {
    try { const r = await postJSON("/api/admin/dwh/build"); toast(`Готово: ${fmt(r.fact_rows)} фактов за ${r.seconds} с.`, "ok"); await route(); } catch (err) { fail(err); }
  });
};

/* ---------- Cassandra ---------- */
function csTable(rows) {
  if (!rows.length) return emptyHTML("Нет данных для этого ключа раздела", "Проверьте район и месяц.", "inbox");
  const cols = Object.keys(rows[0]);
  return htmlTable(cols, rows.map((r) => cols.map((c) => r[c] ?? "—")));
}
RENDER.cassandra = async (body, tok) => {
  const [c, o] = await Promise.all([getJSON("/api/admin/cassandra/status"), getJSON("/api/options")]); if (!alive(tok)) return;
  const msg = c.available ? (c.loaded.length ? "Cassandra подключена. Загружено: " + c.loaded.map((l) => `#${l.dataset_id} (${fmt(l.events)} событий)`).join(", ") : "Cassandra подключена, данные не загружены.") : c.message;
  body.innerHTML = `<div class="card"><div class="card-h"><div><h2>Подключение</h2><div class="sub">Запуск: <code>docker compose up -d cassandra</code>, затем «Загрузить». Cassandra необязательна — без неё сайт работает.</div></div>
      <button class="btn primary" id="cs-load">${icon("upload")}Загрузить набор</button></div>${stat(c.available ? (c.loaded.length ? true : null) : false, msg)}</div>
    <div class="card"><div class="card-h"><div><h2>Запросы по ключу раздела</h2><div class="sub">Ключ: район + месяц. Ответ приходит за миллисекунды при любом объёме.</div></div></div>
      <div class="row"><div class="field" style="width:220px"><label for="cs-region">Район</label><select id="cs-region"></select></div>
        <div class="field" style="width:170px"><label for="cs-month">Месяц</label><input type="month" id="cs-month" value="2025-12"></div>
        <div class="field" style="width:110px"><label for="cs-limit">Строк</label><input type="number" id="cs-limit" min="1" max="200" value="20"></div>
        <button class="btn" id="cs-feed">Последние ДТП (лента)</button><button class="btn" id="cs-daily">Ряд по дням</button></div>
      <div id="cs-result" style="margin-top:14px"></div></div>`;
  fillSelect($("cs-region"), o.regions);
  $("cs-load").onclick = (e) => withBusy(e.currentTarget, "Загрузка…", async () => {
    try { const r = await postJSON("/api/admin/cassandra/load"); toast(`Загружено в Cassandra: ${fmt(r.events)} событий, ${fmt(r.daily_rows)} дневных строк.`, "ok"); await route(); } catch (err) { fail(err); }
  });
  const q = async (kind) => {
    const p = new URLSearchParams({ region: $("cs-region").value, limit: $("cs-limit").value }); if (kind === "feed") p.set("ym", $("cs-month").value);
    const t = performance.now(); $("cs-result").innerHTML = loadingHTML();
    try { const rows = await getJSON(`/api/admin/cassandra/${kind}?` + p); $("cs-result").innerHTML = csTable(rows) + `<p class="muted small" style="margin-top:10px">${rows.length} строк за ${Math.round(performance.now() - t)} мс (запрос по ключу раздела)</p>`; }
    catch (err) { $("cs-result").innerHTML = callout(err.message, "err"); }
  };
  $("cs-feed").onclick = () => q("feed"); $("cs-daily").onclick = () => q("daily");
};

/* ---------- Ad hoc SQL ---------- */
RENDER.sql = async (body, tok) => {
  const [ex, sc] = await Promise.all([getJSON("/api/admin/adhoc/examples"), getJSON("/api/admin/adhoc/schema")]); if (!alive(tok)) return;
  let last = null;
  body.innerHTML = `<div class="card"><div class="callout info">${icon("shield")}<div>Выполняется один запрос <code>SELECT</code> под ролью <code>analyst</code> без прав на запись и на служебные таблицы. Лимит — 1000 строк и 30 секунд. Нужны ROLLUP/CUBE? Используйте Spark SQL: <code>python -m bigdata.spark_sql --list</code>.</div></div>
      <div class="row center" style="margin-bottom:10px"><div class="field" style="width:320px"><label for="ah-example">Пример запроса</label><select id="ah-example"></select></div>
        <button class="btn primary" id="ah-run" style="align-self:flex-end">${icon("play")}Выполнить (Ctrl+Enter)</button><button class="btn" id="ah-csv" style="align-self:flex-end">${icon("download")}Скачать CSV</button><span id="ah-status" class="status" style="align-self:flex-end;padding-bottom:10px"></span></div>
      <textarea id="ah-sql" class="sql-editor" rows="9" spellcheck="false" aria-label="SQL-запрос"></textarea><div id="ah-result" style="margin-top:14px"></div></div>
    <div class="card"><div class="card-h"><h2>Схема хранилища</h2></div>${sc.map((t) => `<details><summary><b>${esc(t.table)}</b> — ${esc(t.description)}</summary>${htmlTable(["Колонка", "Тип"], t.columns.map((c) => [c.name, c.type]))}</details>`).join("")}</div>`;
  fillSelect($("ah-example"), ex.map((e, i) => ({ value: i, label: e.title })), "— выберите пример —");
  $("ah-example").onchange = () => { const e = ex[+$("ah-example").value]; if (e) $("ah-sql").value = e.sql; };
  if (ex[0]) $("ah-sql").value = ex[0].sql;
  const run = (btn) => withBusy(btn, "Выполняется…", async () => {
    try {
      const r = await postJSON("/api/admin/adhoc", { sql: $("ah-sql").value }); last = r;
      $("ah-status").textContent = `${fmt(r.row_count)} строк, ${r.seconds} с${r.truncated ? " (показаны первые 1000)" : ""}`;
      $("ah-result").innerHTML = r.rows.length ? htmlTable(r.columns, r.rows) : emptyHTML("Запрос выполнен, строк нет");
    } catch (e) { if (e.status === 401) return location.reload(); $("ah-status").textContent = ""; $("ah-result").innerHTML = callout(e.message, "err"); }
  });
  $("ah-run").onclick = (e) => run(e.currentTarget);
  $("ah-sql").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); run($("ah-run")); } });
  $("ah-csv").onclick = () => {
    if (!last) { toast("Сначала выполните запрос.", "err"); return; }
    const q = (v) => { const t = String(v ?? ""); return /[",\n;]/.test(t) ? '"' + t.replace(/"/g, '""') + '"' : t; };
    download(new Blob(["\ufeff" + [last.columns.map(q).join(",")].concat(last.rows.map((r) => r.map(q).join(","))).join("\r\n")], { type: "text/csv;charset=utf-8" }), "adhoc_result.csv");
  };
};

/* ---------- Модель ИИ ---------- */
function metricsHTML(m) {
  const row = (n, k) => `<tr><td>${n}</td><td class="num">${m.model[k] ?? "—"}</td><td class="num">${m.baseline[k] ?? "—"}</td></tr>`;
  const list = (a) => a.map((x) => `<li>${esc(x.feature)} <span class="muted">(${x.weight > 0 ? "+" : ""}${x.weight})</span></li>`).join("");
  const c = m.confusion;
  const cand = (m.candidates || []).map((k) => `<tr><td>${esc(k.label)}${k.name === m.chosen ? ` <span class="tag ok">выбрана</span>` : ""}</td><td class="num">${k.val.pr_auc}</td><td class="num">${k.test.roc_auc}</td><td class="num">${k.test.pr_auc}</td><td class="num">${k.test.f1}</td></tr>`).join("");
  const imp = (m.importance || []).map((x) => `<tr><td>${esc(x.feature)}</td><td class="num">${x.drop_roc_auc}</td></tr>`).join("");
  const cal = (m.calibration || []).map((x) => `<tr><td>${x.bin}</td><td class="num">${x.mean_score}</td><td class="num">${x.observed_rate}</td><td class="num">${fmt(x.n)}</td></tr>`).join("");
  return `<p class="muted">${esc(m.task)}. Разбиение: ${esc(m.split)}. Обучение: ${fmt(m.n_train)} (${esc(m.train_period.join(" … "))}), ${m.n_val ? "валидация: " + fmt(m.n_val) + ", " : ""}тест: ${fmt(m.n_test)} (${esc(m.test_period.join(" … "))}). Доля тяжёлых: ${pct(m.positive_rate_train)} / ${pct(m.positive_rate_test)}.</p>
  ${cand ? `<h3 style="font-size:15px;margin:16px 0 8px">Кандидаты</h3><div class="tablewrap"><table><thead><tr><th>Модель</th><th class="num">PR-AUC (валидация)</th><th class="num">ROC-AUC (тест)</th><th class="num">PR-AUC (тест)</th><th class="num">F1 (тест)</th></tr></thead><tbody>${cand}</tbody></table></div><p class="muted small">Модель выбирается по валидации, тест остаётся независимым.</p>` : ""}
  <h3 style="font-size:15px;margin:16px 0 8px">Метрики на тестовой выборке</h3>
  <div class="tablewrap"><table class="metric-table"><thead><tr><th>Метрика</th><th class="num">${esc(m.chosen_label || "Модель")}</th><th class="num">Базовая линия</th></tr></thead><tbody>${row("Precision", "precision")}${row("Recall", "recall")}${row("F1", "f1")}${row("ROC-AUC", "roc_auc")}${row("PR-AUC", "pr_auc")}${row("Accuracy (справочно)", "accuracy")}</tbody></table></div>
  <p class="muted small">Классы несбалансированы, поэтому смотрим на precision/recall/F1/PR-AUC: базовая линия «всегда лёгкая» имеет высокую accuracy, но находит 0 тяжёлых.</p>
  <p>Матрица ошибок: TN <b>${c.tn}</b> · FP <b>${c.fp}</b> · FN <b>${c.fn}</b> · TP <b>${c.tp}</b></p>
  ${imp ? `<div class="grid g2"><div><h3 style="font-size:15px;margin-bottom:6px">Важность признаков</h3><div class="muted small" style="margin-bottom:6px">падение ROC-AUC при перемешивании</div><div class="tablewrap"><table><tbody>${imp}</tbody></table></div></div>
  <div><h3 style="font-size:15px;margin-bottom:6px">Калибровка (децили теста)</h3><div class="muted small" style="margin-bottom:6px">Brier ${m.brier ?? "—"}</div><div class="tablewrap"><table><thead><tr><th>Дециль</th><th class="num">Ср. оценка</th><th class="num">Факт. доля</th><th class="num">N</th></tr></thead><tbody>${cal}</tbody></table></div></div></div>
  <p class="muted small">Средняя оценка заметно выше фактической доли: оценка не является вероятностью (классы взвешены, калибровка не делалась).</p>` : ""}
  ${m.top_up && m.top_up.length ? `<div class="grid g2"><div><b>Повышают оценку</b><ul class="clean">${list(m.top_up)}</ul></div><div><b>Понижают оценку</b><ul class="clean">${list(m.top_down)}</ul></div></div>` : ""}
  <p class="muted small">Не используются: ${esc(m.excluded.join("; "))}.</p>${callout(m.disclaimer, "info")}`;
}
RENDER.model = async (body, tok) => {
  const [m, sp] = await Promise.all([getJSON("/api/admin/ml/metrics"), getJSON("/api/admin/ml/spark").catch(() => ({}))]); if (!alive(tok)) return;
  body.innerHTML = `<div class="card"><div class="card-h"><div><h2>Модель оценки тяжести ДТП</h2><div class="sub">Логистическая регрессия и градиентный бустинг; разбиение по времени 70/15/15, сравнение с базовой линией.</div></div>
      <button class="btn primary" id="btn-train">${icon("play")}${m.model ? "Переобучить" : "Обучить"} модель</button></div>
    <div id="ml-metrics">${m.model ? metricsHTML(m) : emptyHTML("Модель ещё не обучена", "Нажмите «Обучить модель» — это займёт около 15 секунд.", "cpu")}</div></div>
    <div class="card"><div class="card-h"><div><h2>Распределённое обучение: Spark MLlib</h2><div class="sub">Режим Big Data (H2 + Spark). Запуск: <code>python -m bigdata.spark_ml</code></div></div></div>
    ${sp.model ? `<p class="muted small">${esc(sp.engine)} · ${esc(sp.trained_at)} · записей: ${fmt(sp.n_total)}, тест: ${fmt(sp.n_test)}. ${esc(sp.split)}</p>${htmlTable(["Метрика", "Spark MLlib", "Базовая линия"], ["precision", "recall", "f1", "roc_auc", "accuracy"].map((k) => [k, sp.model[k], sp.baseline[k]]))}` : emptyHTML("Задание Spark MLlib ещё не запускалось", "Команда: python -m bigdata.spark_ml", "cpu")}</div>`;
  $("btn-train").onclick = (e) => withBusy(e.currentTarget, "Обучение…", async () => {
    try { const r = await postJSON("/api/admin/ml/train"); $("ml-metrics").innerHTML = metricsHTML(r); toast("Модель обучена. «Оценка условий» на сайте использует её сразу.", "ok"); } catch (err) { fail(err); }
  });
};

/* ---------- Журнал ---------- */
RENDER.logs = async (body, tok) => {
  body.innerHTML = `<div class="card"><div class="row center" style="margin-bottom:12px"><div class="field" style="width:150px"><label for="lg-n">Показать строк</label><select id="lg-n"><option>100</option><option selected>200</option><option>500</option><option>1000</option></select></div>
      <button class="btn" id="lg-refresh" style="align-self:flex-end">${icon("refresh")}Обновить</button>
      <label class="check" style="align-self:flex-end;padding-bottom:10px"><input type="checkbox" id="lg-auto"> Автообновление (5 с)</label></div><div id="lg-box" class="logbox"></div></div>`;
  const load = async () => {
    try {
      const r = await getJSON("/api/admin/logs?lines=" + $("lg-n").value); if (!alive(tok)) return;
      const box = $("lg-box"); const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
      box.innerHTML = r.lines.length ? r.lines.map((l) => { const lv = (l.split(" | ")[1] || "").trim(); return `<div class="${esc(lv)}">${esc(l)}</div>`; }).join("") : "Журнал пуст.";
      if (atEnd || !box.dataset.init) { box.scrollTop = box.scrollHeight; box.dataset.init = 1; }
    } catch (e) { if (e.status === 401) location.reload(); }
  };
  $("lg-refresh").onclick = load; $("lg-n").onchange = load;
  $("lg-auto").onchange = (e) => { clearInterval(logTimer); if (e.target.checked) logTimer = setInterval(load, 5000); };
  await load();
};

/* =============================== старт =============================== */
renderShell();
window.addEventListener("hashchange", route);
route();
