const API = "";
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];
const uid = localStorage.uid || (localStorage.uid = "u" + Math.random().toString(36).slice(2, 8));

// Codes matching hour.csv
const SEASONS = { 1: "Winter", 2: "Spring", 3: "Summer", 4: "Fall" };
const SEASON_BY_MONTH = [1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4, 1];
const WEATHERS = { 1: "Clear", 2: "Cloudy", 3: "Light rain", 4: "Heavy rain" };
const DAY_TYPES = { 1: "Working day", 0: "Weekend / holiday" };
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// --- Formatting & API Helpers ---
const fmtNum = (val) => Math.round(val).toLocaleString();
const fmtHour = (h) => String(h).padStart(2, "0") + ":00";
const fmtWin = (start) => `${fmtHour(start)}–${fmtHour(start + 3)}`;
const fmtPct = (val) => (val > 0 ? "+" : "") + val.toFixed(1) + "%";
const esc = (str) => String(str).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmtWeekday = (d) => new Date(d + "T00:00").toLocaleDateString("en", { weekday: "short" });
const fmtDate = (d) => new Date(d + "T00:00").toLocaleDateString("en", { month: "short", day: "numeric" });
const dateOffset = (days = 0) => { const d = new Date(); d.setDate(d.getDate() + days); return d.toLocaleDateString("en-CA"); };

async function api(path, options = {}) {
  const res = await fetch(API + path, { credentials: "same-origin", ...options });
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    const err = new Error(errBody.detail || res.status);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

function fillSelect(el, map, selected) {
  el.innerHTML = Object.entries(map)
    .map(([val, label]) => `<option value="${val}"${val == selected ? " selected" : ""}>${label}</option>`)
    .join("");
}

function showError(el, msg = "Cannot reach the API. Start the backend and check API in app.js.") {
  el.innerHTML = `<p class="err">${esc(msg)}</p>`;
}

// --- Chart & Table Helpers ---
function renderKpis(el, items) {
  el.innerHTML = items.map(([label, val]) => `<div><span>${label}</span><b>${val}</b></div>`).join("");
}

function renderBars(el, rows) {
  if (!rows.length) { el.innerHTML = '<p class="mute">No predictions yet.</p>'; return; }
  const max = Math.max(...rows.map((r) => r[1]), 1);
  el.innerHTML = rows.map(([label, val]) =>
    `<div class="bar"><span>${label}</span><i><u style="width:${(val / max) * 100}%"></u></i><b>${fmtNum(val)}</b></div>`
  ).join("");
}

function renderStrip(el, vals, selectedHour = -1) {
  const max = Math.max(...vals, 1);
  const peak = vals.indexOf(Math.max(...vals));
  const bars = vals.map((val, h) =>
    `<i title="${fmtHour(h)}: ${fmtNum(val)}" class="${h === peak && val ? "pk" : ""}${h === selectedHour ? " me" : ""}" style="height:${Math.max((val / max) * 100, 3)}%"></i>`
  ).join("");
  const ticks = vals.map((_, h) => `<span>${h % 3 ? "" : String(h).padStart(2, "0")}</span>`).join("");
  el.innerHTML = `<div class="strip">${bars}</div><div class="tick">${ticks}</div>`;
}

function renderLine(el, labels, vals) {
  const w = 600, max = Math.max(...vals, 1), step = Math.ceil(labels.length / 8);
  const x = (i) => 40 + (i * (w - 64)) / Math.max(vals.length - 1, 1);
  const y = (v) => 160 - (v / max) * 130;
  const grid = [0, 0.5, 1].map((t) =>
    `<line class="gl" x1="40" x2="${w - 24}" y1="${y(max * t)}" y2="${y(max * t)}"/><text class="gt" x="32" y="${y(max * t) + 4}" text-anchor="end">${fmtNum(max * t)}</text>`
  ).join("");
  const pts = vals.map((v, i) => `${x(i)},${y(v)}`).join(" ");
  const dots = vals.map((v, i) => `<circle class="dt" cx="${x(i)}" cy="${y(v)}" r="3"><title>${labels[i]}: ${fmtNum(v)}</title></circle>`).join("");
  const xLabels = labels.map((l, i) => (i % step ? "" : `<text class="gt" x="${x(i)}" y="188" text-anchor="middle">${l}</text>`)).join("");
  el.innerHTML = `<svg viewBox="0 0 ${w} 196" role="img">${grid}<polyline class="ln" points="${pts}"/>${dots}${xLabels}</svg>`;
}

function renderPairs(el, rows, names) {
  const max = Math.max(...rows.flatMap((r) => [r[1], r[2]]), 1);
  const cols = rows.map(([label, a, b]) =>
    `<div><div class="cols"><i class="c1" style="height:${(a / max) * 100}%" title="${names[0]}: ${fmtNum(a)}"></i><i class="c2" style="height:${(b / max) * 100}%" title="${names[1]}: ${fmtNum(b)}"></i></div><span>${label}</span></div>`
  ).join("");
  el.innerHTML = `<div class="legend"><span class="k1"></span>${names[0]}<span class="k2"></span>${names[1]}</div><div class="pairs">${cols}</div>`;
}

function renderTable(el, rows, onReload) {
  if (!rows.length) { el.innerHTML = '<tr><td class="mute">No predictions yet.</td></tr>'; return; }
  el.innerHTML = "<tr><th>Date</th><th>Hour</th><th>Season</th><th>Weather</th><th>Day type</th><th>Temp</th><th>Predicted</th><th>Actions</th></tr>" +
    rows.map((r) => `<tr>
      <td>${esc(r.date)}</td><td>${fmtHour(r.hour)}</td><td>${SEASONS[r.season] || "–"}</td>
      <td>${WEATHERS[r.weather] || "–"}</td><td>${DAY_TYPES[r.workingday] || "–"}</td><td>${r.temp}°C</td>
      <td><b>${fmtNum(r.predicted)}</b></td>
      <td class="act"><button type="button" class="ghost edit" data-id="${r.id}">Edit</button><button type="button" class="ghost del" data-id="${r.id}">Delete</button></td>
    </tr>`).join("");

  const byId = Object.fromEntries(rows.map((r) => [String(r.id), r]));
  el.querySelectorAll(".edit").forEach((btn) => btn.onclick = () => openEdit(byId[btn.dataset.id], onReload));
  el.querySelectorAll(".del").forEach((btn) => btn.onclick = async () => {
    try { await api("/predictions/" + btn.dataset.id, { method: "DELETE" }); onReload && onReload(); }
    catch (err) { alert("Delete failed: " + err.message); }
  });
}

const mapGroups = (rows, map) => rows.filter((r) => map[r._id]).map((r) => [map[r._id], r.avg]);

// --- Navigation & Theme ---
const NAV = {
  customer: [["predict", "Predict demand"], ["best", "Best time to ride"], ["mine", "My dashboard"]],
  investor: [["overview", "Overview"], ["predict", "Predict demand"], ["season", "Seasonal demand"], ["weather", "Weather impact"], ["plan", "Maintenance and pricing"], ["log", "Prediction log"]],
};
const LOADERS = { mine: loadMine, overview: loadOverview, season: loadSeason, weather: loadWeather, plan: loadPlan, log: loadLog };

let cachedInsights = null;
const getInsights = () => cachedInsights || (cachedInsights = api("/insights").catch((err) => { cachedInsights = null; throw err; }));
let currentInvestor = null;
let activeRole = "customer";

function hideAllScreens() {
  $("#gate").hidden = true;
  $("#investor-login").hidden = true;
  $("#investor-register").hidden = true;
  $("#app").hidden = true;
}

function showAuthMsg(el, text = "", kind = "err") {
  if (!text) {
    el.hidden = true;
    el.textContent = "";
    el.className = "auth-msg";
    return;
  }
  el.textContent = text;
  el.className = `auth-msg ${kind}`;
  el.hidden = false;
}

function showGate() {
  hideAllScreens();
  $("#gate").hidden = false;
  if (location.hash) history.replaceState(null, "", location.pathname + location.search);
}

function showInvestorLogin(msg = "", kind = "ok") {
  hideAllScreens();
  $("#login-password").value = "";
  showAuthMsg($("#login-msg"), msg, kind);
  $("#investor-login").hidden = false;
  if (location.hash !== "#investor-login") location.hash = "investor-login";
}

function showInvestorRegister() {
  hideAllScreens();
  showAuthMsg($("#register-msg"), "");
  $("#investor-register").hidden = false;
  if (location.hash !== "#investor-register") location.hash = "investor-register";
}

async function enterInvestorPortal() {
  if (!currentInvestor) {
    try {
      currentInvestor = await api("/investor/profile");
    } catch {
      currentInvestor = null;
      showInvestorLogin();
      return;
    }
  }
  openPortal("investor");
}

function openPortal(role) {
  if (role === "investor" && !currentInvestor) {
    enterInvestorPortal();
    return;
  }
  activeRole = role;
  hideAllScreens();
  $("#app").hidden = false;
  $("#logout-btn").hidden = role !== "investor";
  $("#who").textContent = role === "investor" ? `Investor portal · ${currentInvestor.full_name}` : "Customer portal";
  $("#nav").innerHTML = NAV[role].map(([view, label]) => `<button data-v="${view}">${label}</button>`).join("");
  $$("#nav button").forEach((btn) => btn.onclick = () => showView(btn.dataset.v));
  if (role === "investor" && location.hash !== "#investor") location.hash = "investor";
  showView(NAV[role][0][0]);
}

function showView(viewId) {
  $$("#nav button").forEach((btn) => btn.classList.toggle("on", btn.dataset.v === viewId));
  $$(".view").forEach((sec) => sec.hidden = sec.id !== "v-" + viewId);
  scrollTo(0, 0);
  if (LOADERS[viewId]) LOADERS[viewId]();
}

$$(".portal").forEach((btn) => btn.onclick = () => {
  if (btn.dataset.role === "investor") enterInvestorPortal();
  else openPortal(btn.dataset.role);
});
$("#switch").onclick = showGate;
$$(".back-gate").forEach((btn) => btn.onclick = showGate);
$("#to-register").onclick = showInvestorRegister;
$("#to-login").onclick = () => showInvestorLogin();

$("#login-form").onsubmit = async (e) => {
  e.preventDefault();
  showAuthMsg($("#login-msg"), "");
  const form = Object.fromEntries(new FormData(e.target));
  try {
    const res = await api("/investor/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: form.email, password: form.password }),
    });
    currentInvestor = res.investor;
    $("#login-form").reset();
    openPortal("investor");
  } catch (err) {
    showAuthMsg($("#login-msg"), err.message || "Invalid email or password", "err");
  }
};

$("#register-form").onsubmit = async (e) => {
  e.preventDefault();
  showAuthMsg($("#register-msg"), "");
  const form = Object.fromEntries(new FormData(e.target));
  if (form.password !== form.confirm_password) {
    showAuthMsg($("#register-msg"), "Passwords do not match", "err");
    return;
  }
  try {
    const res = await api("/investor/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        full_name: form.full_name,
        email: form.email,
        password: form.password,
        confirm_password: form.confirm_password,
      }),
    });
    $("#register-form").reset();
    $("#login-email").value = res.investor.email;
    showInvestorLogin("Registration successful. Please log in.", "ok");
  } catch (err) {
    showAuthMsg($("#register-msg"), err.message || "Registration failed", "err");
  }
};

$("#logout-btn").onclick = async () => {
  try {
    await api("/investor/logout", { method: "POST" });
  } catch {
    // Clear client state even if session was already expired
  }
  currentInvestor = null;
  showInvestorLogin("You have been logged out.", "ok");
};

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.theme = theme;
  $$(".theme").forEach((btn) => btn.textContent = theme === "dark" ? "Light theme" : "Dark theme");
}
$$(".theme").forEach((btn) => btn.onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
setTheme(localStorage.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"));

// --- Customer: Predict Demand ---
const hourMap = Object.fromEntries(Array.from({ length: 24 }, (_, h) => [h, fmtHour(h)]));
fillSelect($("#h"), hourMap, 14);
fillSelect($("#s"), SEASONS);
fillSelect($("#w"), DAY_TYPES);
fillSelect($("#wx"), WEATHERS);
fillSelect($("#bw"), WEATHERS);
fillSelect($("#bn"), { 0: "Match each date", ...SEASONS });

$("#d").min = dateOffset();
$("#d").max = dateOffset(365);
$("#d").value = dateOffset();
$("#d").onchange = () => {
  const d = new Date($("#d").value + "T00:00");
  if (isNaN(d)) return;
  $("#s").value = SEASON_BY_MONTH[d.getMonth()];
  $("#w").value = d.getDay() % 6 ? 1 : 0;
};
$("#d").onchange();

$("#f").onsubmit = async (e) => {
  e.preventDefault();
  const form = Object.fromEntries(new FormData(e.target));
  const userLabel = activeRole === "investor" && currentInvestor ? currentInvestor.email : uid;
  const body = { role: activeRole, user: userLabel, date: form.date, hour: +form.hour, season: +form.season, temp: +form.temp, humidity: +form.humidity, windspeed: +form.windspeed, weather: +form.weather, workingday: +form.workingday };
  try {
    const res = await api("/predict", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    $("#out").innerHTML = `<h3>Forecast</h3><div class="big">${fmtNum(res.predicted)}<small>rentals at ${fmtHour(body.hour)}</small></div><div id="strip"></div>
      <p class="note">${fmtDate(body.date)}, ${DAY_TYPES[body.workingday].toLowerCase()}. The outlined bar is your hour, the dark bar the daily peak.</p>`;
    renderStrip($("#strip"), res.hourly, body.hour);

    const peakVal = res.hourly[res.peak_hour];
    const isBusy = res.predicted >= peakVal * 0.85;
    $("#alert").innerHTML = `<h3>Peak hours</h3>
      <div class="callout hot"><b>Highest demand at ${fmtHour(res.peak_hour)}</b><span>about ${fmtNum(peakVal)} rentals</span></div>
      <div class="callout cool"><b>Least crowded daytime hour (07:00 to 21:00): ${fmtHour(res.low_hour)}</b><span>about ${fmtNum(res.hourly[res.low_hour])} rentals</span></div>
      <p class="note">${isBusy ? `${fmtHour(body.hour)} is close to the daily peak, so expect busy stations and fewer free bikes.` : `${fmtHour(body.hour)} is well below the daily peak, so bikes should be easy to find.`}</p>`;

    const workVal = body.workingday ? res.predicted : res.alt_predicted;
    const offVal = body.workingday ? res.alt_predicted : res.predicted;
    const diffPct = workVal ? (offVal / workVal - 1) * 100 : 0;
    $("#cmp").innerHTML = `<h3>Working day vs weekend / holiday at ${fmtHour(body.hour)}</h3><div id="cb"></div>
      <p class="note">Demand at this hour is <b>${Math.abs(diffPct).toFixed(0)}% ${diffPct < 0 ? "lower" : "higher"}</b> on a weekend or holiday than on a working day.</p>`;
    renderBars($("#cb"), [["Working day", workVal], ["Weekend / holiday", offVal]]);
    $("#extra").hidden = false;
  } catch (err) {
    $("#extra").hidden = true;
    $("#out").innerHTML = `<h3>Forecast</h3><p class="err">Prediction failed: ${esc(err.message)}. Check that the API is running.</p>`;
  }
};

// --- Customer: Best Time to Ride ---
$("#bs").value = dateOffset();
$("#be").value = dateOffset(6);
$("#bs").min = dateOffset();

$("#bf").onsubmit = async (e) => {
  e.preventDefault();
  const form = Object.fromEntries(new FormData(e.target));
  try {
    const res = await api("/best-time?" + new URLSearchParams(form));
    $("#bhint").hidden = true; $("#bhint").className = "mute pad"; $("#bres").hidden = false; $("#btab").hidden = false;
    renderLine($("#bchart"), res.days.map((d) => fmtDate(d.date)), res.days.map((d) => d.total));
    const best = res.best_day;
    $("#brec").innerHTML = `<h3>Recommendation</h3><ul class="ticks">
      <li>Least crowded day: <b>${fmtWeekday(best.date)} ${fmtDate(best.date)}</b> (${DAY_TYPES[best.working].toLowerCase()})</li>
      <li>Best time that day: <b>${fmtWin(best.start)}</b>, about ${fmtNum(best.avg)} rentals per hour</li>
      ${res.quiet.working ? `<li>Quietest on working days: <b>${fmtWin(res.quiet.working.start)}</b>, about ${fmtNum(res.quiet.working.avg)} rentals per hour</li>` : ""}
      ${res.quiet.off ? `<li>Quietest on weekends / holidays: <b>${fmtWin(res.quiet.off.start)}</b>, about ${fmtNum(res.quiet.off.avg)} rentals per hour</li>` : ""}</ul>
      <p class="note">Riding hours only (07:00 to 21:00), using the season, weather and temperature you set. Weekday mornings are commuter rush hour, so the quietest window differs by day type. A weekend counts as a day off. The table compares every day.</p>`;
    $("#bt").innerHTML = "<tr><th>Date</th><th>Day type</th><th>Quietest window</th><th>Rentals / hour</th><th>Busiest hour</th><th>Rentals / day</th></tr>" +
      res.days.map((d) => `<tr><td>${fmtWeekday(d.date)} ${fmtDate(d.date)}</td><td>${DAY_TYPES[d.working]}</td><td>${fmtWin(d.start)}</td><td>${fmtNum(d.avg)}</td><td>${fmtHour(d.peak)}</td><td>${fmtNum(d.total)}</td></tr>`).join("");
  } catch (err) {
    $("#bres").hidden = true; $("#btab").hidden = true; $("#bhint").hidden = false; $("#bhint").className = "err pad";
    $("#bhint").textContent = err.message.length < 80 ? err.message : "Request failed. Check that the API is running.";
  }
};

// --- Customer Dashboard & Edit Modal (CRUD) ---
async function loadMine() {
  try {
    const res = await api("/dashboard/customer?user=" + uid);
    const top = res.recent.length ? Math.max(...res.recent.map((x) => x.predicted)) : 0;
    renderKpis($("#ck"), [["Predictions made", res.count], ["Average predicted rentals", fmtNum(res.avg)], ["Highest of your last 10", res.recent.length ? fmtNum(top) : "–"]]);
    renderTable($("#ct"), res.recent, loadMine);
  } catch { showError($("#ck")); }
}

fillSelect($("#eh"), hourMap, 14); fillSelect($("#es"), SEASONS); fillSelect($("#ew"), DAY_TYPES); fillSelect($("#ewx"), WEATHERS);
let afterEdit = null;

function openEdit(row, onReload) {
  if (!row) return;
  afterEdit = onReload;
  $("#eid").value = row.id; $("#eid-lbl").textContent = "#" + row.id;
  $("#ed").value = row.date; $("#eh").value = row.hour; $("#es").value = row.season; $("#ew").value = row.workingday;
  $("#et").value = row.temp; $("#ehm").value = row.humidity; $("#ews").value = row.windspeed; $("#ewx").value = row.weather;
  $("#edit-dlg").showModal();
}

$("#ecancel").onclick = () => $("#edit-dlg").close();
$("#ef").onsubmit = async (e) => {
  e.preventDefault();
  const form = Object.fromEntries(new FormData(e.target));
  const body = { date: form.date, hour: +form.hour, season: +form.season, temp: +form.temp, humidity: +form.humidity, windspeed: +form.windspeed, weather: +form.weather, workingday: +form.workingday };
  try {
    await api("/predictions/" + form.id, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    $("#edit-dlg").close();
    if (afterEdit) afterEdit();
  } catch (err) { alert("Update failed: " + err.message); }
};

// --- Investor Views ---
async function loadOverview() {
  try {
    const data = await getInsights();
    renderKpis($("#ok"), [["Rentals in the data", fmtNum(data.total)], ["Average per day", fmtNum(data.per_day)], ["Growth, 2011 to 2012", fmtPct(data.growth)], ["Average per hour", fmtNum(data.mean)]]);
    renderBars($("#oshare"), [["Working day", data.share[1]], ["Weekend / holiday", data.share[0]]]);
    $("#oshare").querySelectorAll("b").forEach((el) => el.textContent += "%");
    $("#oshare-n").innerHTML = `Working days carry <b>${data.share[1].toFixed(0)}%</b> of all rentals but also most of the calendar, so compare the hourly shapes: commuter peaks on working days, a midday hump on days off.`;
    renderStrip($("#oh1"), data.hours[1]); renderStrip($("#oh0"), data.hours[0]);
  } catch (err) { showError($("#ok"), err.message.includes("hour.csv") ? err.message : undefined); }
}

async function loadSeason() {
  try {
    const data = await getInsights();
    renderPairs($("#sp"), data.season.map((s) => [SEASONS[s.id], s.prev, s.curr]), ["2011", "2012"]);
    $("#sc").innerHTML = data.season.map((s) => {
      const pct = (s.curr / s.prev - 1) * 100;
      return `<div class="bar" style="grid-template-columns:90px 1fr"><span>${SEASONS[s.id]}</span><b class="${pct < 0 ? "neg" : "pos"}" style="text-align:left">${fmtPct(pct)}</b></div>`;
    }).join("");
    const sorted = [...data.season].sort((a, b) => b.curr - a.curr);
    const top = sorted[0], low = sorted[sorted.length - 1];
    $("#si").innerHTML = `Demand is highest in <b>${SEASONS[top.id]}</b> (${fmtNum(top.curr)} rentals per hour in 2012) and lowest in <b>${SEASONS[low.id]}</b> (${fmtNum(low.curr)}). Add bikes before ${SEASONS[top.id]} and plan servicing around ${SEASONS[low.id]}.`;
  } catch { showError($("#sp")); }
}

async function loadWeather() {
  try {
    const data = await getInsights();
    renderBars($("#wb"), Object.entries(data.weather).filter(([k]) => WEATHERS[k]).map(([k, v]) => [WEATHERS[k], v]));
    $("#wt").innerHTML = "<tr><th>Quartile</th><th>Range (°C)</th><th>Avg rentals</th><th>Vs average</th></tr>" +
      data.temp.map((t, i) => `<tr><td>Q${i + 1}</td><td>${t.lo} to ${t.hi}</td><td>${fmtNum(t.avg)}</td><td class="${t.impact < 0 ? "neg" : "pos"}">${fmtPct(t.impact)}</td></tr>`).join("");
    const ranked = Object.entries(data.weather).filter(([k]) => WEATHERS[k]).sort((a, b) => b[1] - a[1]);
    const hot = data.temp[data.temp.length - 1], cold = data.temp[0];
    $("#wi").innerHTML = `Rentals are highest in <b>${WEATHERS[ranked[0][0]].toLowerCase()}</b> weather and lowest in <b>${WEATHERS[ranked[ranked.length - 1][0]].toLowerCase()}</b> (${fmtNum(ranked[ranked.length - 1][1])} per hour). The warmest quarter of hours sees ${fmtPct(hot.impact)} against the average, the coldest ${fmtPct(cold.impact)}.`;
  } catch { showError($("#wb")); }
}

async function loadPlan() {
  try {
    const data = await getInsights();
    const monthly = Array.from({ length: 12 }, (_, i) => data.month[i + 1]);
    renderLine($("#pm"), MONTHS, monthly);
    const ord = monthly.map((val, i) => [val, i]).sort((a, b) => b[0] - a[0]);
    $("#pmi").innerHTML = `<li>Highest usage in <b>${MONTHS[ord[0][1]]}</b> and <b>${MONTHS[ord[1][1]]}</b>. Finish preventive servicing before then.</li>
      <li><b>${MONTHS[ord[11][1]]}</b> is the quietest month (${fmtNum(ord[11][0])} rentals per hour), the best window to take bikes out for brakes, tires and batteries.</li>`;

    const hours = data.hours[1];
    let bestStart = 7, minSum = Infinity;
    for (let s = 7; s <= 18; s++) {
      const sum = hours[s] + hours[s + 1] + hours[s + 2];
      if (sum < minSum) { minSum = sum; bestStart = s; }
    }
    $("#pdi").innerHTML = `<li>Lowest-demand daytime window on working days: <b>${fmtWin(bestStart)}</b>, about ${fmtNum(minSum / 3)} rentals per hour against ${fmtNum(data.mean)} overall.</li>
      <li>Off-peak discounts fit this window best, since bikes sit unused and a lower price costs little peak revenue.</li>`;
  } catch { showError($("#pm")); }
}

async function loadLog() {
  try {
    const res = await api("/dashboard/investor");
    const dayMap = Object.fromEntries(res.day.map((x) => [x._id, x.avg]));
    const gap = dayMap[0] && dayMap[1] ? fmtPct((dayMap[0] / dayMap[1] - 1) * 100) : "–";
    const hours = Array(24).fill(0);
    res.hour.forEach((x) => hours[x._id] = x.avg);
    renderKpis($("#ik"), [["Predictions logged", res.total], ["Average predicted rentals", fmtNum(res.avg)], ["Busiest hour logged", res.total ? fmtHour(hours.indexOf(Math.max(...hours))) : "–"], ["Days off vs working days", gap]]);
    renderBars($("#is"), mapGroups(res.season, SEASONS));
    renderBars($("#iw"), mapGroups(res.weather, WEATHERS));
    renderBars($("#id"), mapGroups(res.day, DAY_TYPES));
    renderStrip($("#ih"), hours);
    renderTable($("#it"), res.recent, loadLog);
  } catch (err) {
    if (err.status === 401) {
      currentInvestor = null;
      showInvestorLogin("Session expired. Please log in again.", "err");
      return;
    }
    showError($("#ik"));
  }
}

async function syncFromHash() {
  if (location.hash === "#investor") {
    await enterInvestorPortal();
  } else if (location.hash === "#investor-login" || location.hash === "#investor-register") {
    try {
      currentInvestor = currentInvestor || await api("/investor/profile");
      openPortal("investor");
    } catch {
      currentInvestor = null;
      if (location.hash === "#investor-register") {
        if ($("#investor-register").hidden) showInvestorRegister();
      } else if ($("#investor-login").hidden) {
        showInvestorLogin();
      }
    }
  } else if (!location.hash && $("#gate").hidden) {
    showGate();
  }
}

window.addEventListener("hashchange", syncFromHash);
syncFromHash();
