"use strict";
const $ = id => document.getElementById(id);
const NA = "N/A (Unverified)", PLACES = {DXY: 2, EURUSD: 5, XAU: 2, NQ: 2, ES: 2, USDJPY: 3, GBPUSD: 5, USDCAD: 5, USDSEK: 4, USDCHF: 5, XAG: 3, WTI: 2, NDX: 0};
const STRIP = {ES: "S&P 500 futures", GBPUSD: "GBP/USD", USDJPY: "USD/JPY", USDCAD: "USD/CAD", USDCHF: "USD/CHF", XAG: "Silver", WTI: "WTI crude"};
const VIEWS = {overview: "Overview", calendar: "Upcoming releases", prior: "Past releases", context: "Positioning and rates", sources: "Sources"};
const KEY_NOTES = {
  LSE_API_KEY: "London Strategic Edge. Live prices, levels, calendar, positioning. Free plan.", FRED_API_KEY: "FRED. Yields and macro series. Free.",
  FINANCIALJUICE_API_KEY: "FinancialJuice. Real-time wire. Paid.", FINNHUB_API_KEY: "Finnhub. Calendar cross-check. Paid plan.", FMP_API_KEY: "Financial Modeling Prep. Second quote source.",
  GEMINI_API_KEY: "Google Gemini AI (primary for AI brief).", GROQ_API_KEY: "Groq AI (automatic fallback if Gemini is unavailable).",
  AI_API_KEY: "Custom OpenAI-compatible AI key (optional)."};
const webKeysStore = () => { try { return JSON.parse(localStorage.getItem("ophanim_web_keys") || "{}"); } catch { return {}; } };
const activeWebKeys = () => {
  const s = webKeysStore(), out = {};
  for (const [k, v] of Object.entries(s.keys || {})) if (v && (s.enabled || {})[k] !== false) out[k] = v;
  return out;
};
let state = null, live = {ticks: {}, status: "Starting"}, view = "overview", chosen = "XAU", opened = new Set(), offline = false;

// Every value is inserted as text, so vendor strings can never become markup.
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v); else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat(9).filter(c => c !== null && c !== undefined && c !== false));
  return el;
}
function svg(tag, attrs) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}
const zone = (iso, tz, opts) => new Intl.DateTimeFormat("en-GB", {timeZone: tz, hourCycle: "h23", ...opts}).format(new Date(iso));
const HM = {hour: "2-digit", minute: "2-digit"}, DAY = {weekday: "short", day: "2-digit", month: "short"};
// Morocco has been on GMT all year since 20 Sep 2026, and many browsers still carry the old rule.
const casa = iso => new Date(iso) >= new Date("2026-09-20T02:00:00Z") ? "UTC" : "Africa/Casablanca";
const utcStamp = iso => `${zone(iso, "UTC", {day: "2-digit", month: "short"})} ${zone(iso, "UTC", HM)}Z`;
const dayText = iso => zone(iso + "T12:00:00Z", "UTC", {day: "2-digit", month: "short"});
const num = (v, places) => v.toLocaleString("en-US", {minimumFractionDigits: places, maximumFractionDigits: places});
const mark = kind => h("i", {class: `mark ${kind}`, "aria-hidden": "true"});
const color = v => v > 0 ? "var(--up)" : v < 0 ? "var(--down)" : "var(--muted)";
const now = () => state && state.demo && state.report ? new Date(state.report.as_of) : new Date();

function until(iso) {
  const m = Math.round((new Date(iso) - now()) / 60000);
  if (m < 0) return "released";
  return m < 60 ? `in ${m} min` : m < 2880 ? `in ${Math.floor(m / 60)}h ${m % 60}m` : `in ${Math.round(m / 1440)} days`;
}
function change(key, price) {
  const before = state.report.reference[key];
  return before ? (price / before - 1) * 100 : null;
}
function delta(pct) {
  if (pct === null) return null;
  return h("small", {class: pct > 0 ? "pos" : pct < 0 ? "neg" : "muted"}, `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`);
}

// The price for a card: a streamed tick, then the last polled quote, then nothing. Never an invented number.
function priceOf(key) {
  const book = state.report.books[key];
  const streamed = key === "NDX" ? "NQ" : key, tick = live.ticks[streamed];
  if (tick) return {price: tick.price, ts: tick.ts, places: PLACES[streamed], pct: change(streamed, tick.price),
    note: key === "NDX" ? "NQ futures" : key === "DXY" ? "Computed from six FX rates" : "Bid"};
  if (book.quote) return {price: book.quote.price, ts: book.quote.ts, places: key === "NDX" ? 2 : PLACES[key], pct: change(key, book.quote.price),
    note: key === "NDX" ? "Nasdaq 100 index" : key === "DXY" ? "Computed from six FX rates" : "Last quote"};
  return null;
}
function age(iso) {
  const s = Math.max(0, (now() - new Date(iso)) / 1000);
  return s < 90 ? zone(iso, "UTC", {...HM, second: "2-digit"}) + "Z" : utcStamp(iso);
}

function drawCards() {
  if (!state.report) return;
  const focus = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.key : null;
  $("cards").replaceChildren(...Object.entries(state.report.books).map(([key, b]) => {
    const p = priceOf(key), last = state.report.daily[key], score = b.score || 0;
    const sub = p ? `${p.note}, ${age(p.ts)}` : last ? `${last.label}: ${num(last.value, last.value < 10 ? 4 : last.value > 1000 ? 0 : 2)} on ${dayText(last.date)}` : "No price source connected";
    return h("button", {type: "button", class: "card", "data-key": key, "aria-pressed": String(key === chosen), onclick: () => { chosen = key; view = "overview"; draw(); }},
      h("div", {class: "row"}, h("span", {class: "name"}, b.name), h("span", {class: `tag ${b.label}`}, b.score === null ? b.label : `${b.label} ${score > 0 ? "+" : ""}${score}`)),
      p ? h("div", {class: "price"}, num(p.price, p.places), delta(p.pct)) : h("div", {class: "price pending"}, "Source Pending"),
      h("div", {class: "sub"}, sub),
      h("div", {class: "gauge"}, h("i", {style: `background:${color(score)};width:${Math.min(100, Math.abs(score)) / 2}%;${score < 0 ? "right" : "left"}:50%`})));
  }));
  if (focus) { const el = $("cards").querySelector(`[data-key="${focus}"]`); if (el) el.focus(); }
  const extras = Object.entries(STRIP).filter(([k]) => live.ticks[k]);
  $("strip").hidden = !extras.length;
  $("strip").replaceChildren(...extras.map(([k, name]) => h("span", {}, h("b", {}, name), num(live.ticks[k].price, PLACES[k]), " ", delta(change(k, live.ticks[k].price)))));
}

function value(point, long) {
  if (!point) return h("span", {class: "na"}, NA);
  return h("span", {}, h("span", {class: "num"}, point.text), h("span", {class: "src"}, long ? `${point.source}, ${utcStamp(point.at)}` : point.source));
}
function groups(events) {
  const out = [];
  for (const e of events) {
    const last = out[out.length - 1];
    if (last && last[0].time === e.time) last.push(e); else out.push([e]);
  }
  return out;
}
function whenLine(iso) {
  return h("div", {class: "when"}, h("span", {}, `${zone(iso, casa(iso), DAY)} ${zone(iso, casa(iso), HM)} Casablanca, ${zone(iso, "UTC", HM)} UTC`), h("b", {"data-until": iso}, until(iso)));
}
function release(e) {
  const id = e.name + e.time;
  return h("details", {class: "release", open: opened.has(id), ontoggle: ev => ev.target.open ? opened.add(id) : opened.delete(id)},
    h("summary", {}, h("span", {}, h("span", {class: "title"}, e.name), h("span", {class: "muted small"}, ` ${e.period}`), e.weight >= 80 ? h("span", {class: "small hot"}, " High impact") : null),
      e.numeric ? value(e.forecast) : h("span", {class: "na"}, "Text release"), e.numeric ? value(e.previous) : ""),
    h("div", {class: "tree"}, e.branches.map(b => h("div", {class: "branch"}, h("b", {class: b.label === "Hotter" ? "hot" : b.label === "Cooler" ? "cooler" : ""}, b.label), h("span", {}, b.trigger),
      h("div", {class: "effects"}, Object.entries(state.report.instruments).map(([k, n]) => h("span", {title: b.effects[k]}, mark(b.effects[k]), n)))))),
    h("p", {class: "small muted"}, e.channel, e.lean ? ` Estimates: ${e.lean.toLowerCase()}.` : "", e.implied ? ` ${e.implied}` : ""),
    h("p", {class: "small muted"}, [["Consensus", e.forecast], ["Previous", e.previous]].filter(x => x[1]).map(([n, p]) => `${n}: ${p.source}, retrieved ${utcStamp(p.at)}. `)));
}
function calendar(limit) {
  const all = groups(state.report.upcoming.filter(e => state.demo || new Date(e.time) > new Date()));
  if (!all.length) return h("p", {class: "empty"}, "No upcoming releases were returned by any source.");
  return [h("div", {class: "head"}, h("span", {}, "Open a release for its scenarios"), h("span", {}, "Consensus"), h("span", {}, "Previous")),
    all.slice(0, limit).map(g => [whenLine(g[0].time), g.map(release)])];
}

function chart(book) {
  const c = book.chart;
  if (!c || c.points.length < 5) return h("p", {class: "na"}, `Chart: ${NA}`);
  const W = 600, H = 170, v = c.points.map(p => p[1]), low = Math.min(...v), high = Math.max(...v), places = high < 10 ? 4 : high > 1000 ? 0 : 2;
  const x = i => i * (W - 4) / (v.length - 1) + 2, y = a => H - 12 - (a - low) / ((high - low) || 1) * (H - 24);
  const root = svg("svg", {viewBox: `0 0 ${W} ${H}`, class: "chart", preserveAspectRatio: "none", role: "img", "aria-label": `${c.label}, low ${num(low, places)}, high ${num(high, places)}`});
  for (const a of [low, high]) root.append(svg("line", {x1: 0, x2: W, y1: y(a), y2: y(a), stroke: "#263043", "vector-effect": "non-scaling-stroke"}));
  root.append(svg("polyline", {points: v.map((a, i) => `${x(i).toFixed(1)},${y(a).toFixed(1)}`).join(" "), fill: "none", stroke: "#F59E0B", "stroke-width": 1.8, "vector-effect": "non-scaling-stroke"}));
  const cursor = svg("line", {y1: 0, y2: H, x1: -9, x2: -9, stroke: "#97A1B3", "vector-effect": "non-scaling-stroke"});
  root.append(cursor);
  const rest = `Low ${num(low, places)}, high ${num(high, places)}, last ${num(v[v.length - 1], places)} on ${dayText(c.points[v.length - 1][0])}`;
  const readout = h("div", {class: "mono muted readout"}, rest);
  root.addEventListener("pointermove", ev => {
    const box = root.getBoundingClientRect(), i = Math.max(0, Math.min(v.length - 1, Math.round((ev.clientX - box.left) / box.width * (v.length - 1))));
    cursor.setAttribute("x1", x(i)); cursor.setAttribute("x2", x(i));
    readout.textContent = `${dayText(c.points[i][0])}: ${num(v[i], places)}`;
  });
  root.addEventListener("pointerleave", () => { cursor.setAttribute("x1", -9); cursor.setAttribute("x2", -9); readout.textContent = rest; });
  return h("div", {}, h("div", {class: "small muted"}, `${c.label}, last ${v.length} sessions. ${c.source}`), root, readout);
}
function playbook(key) {
  const b = state.report.books[key], widest = Math.max(1, ...b.drivers.map(d => Math.abs(d.points)));
  return h("div", {class: "panel"},
    h("h2", {}, `${b.name} playbook`), b.vol ? h("p", {class: "Volatility-Event"}, mark("Volatility-Event"), `${b.vol} is due soon, so expect a volatile session.`) : null,
    h("p", {}, b.thesis), chart(b),
    h("div", {class: "split"},
      h("div", {}, h("h3", {}, "Key levels"), h("table", {class: "levels"}, b.levels.map(l => h("tr", {}, h("td", {}, l.label, h("span", {class: "src"}, l.source)),
        h("td", {class: l.pending ? "hot" : "num"}, l.value)))),
        b.press.length ? [h("h3", {}, "Levels quoted in the press (reference)"), h("table", {class: "levels"}, b.press.map(l => h("tr", {}, h("td", {}, l.label, h("span", {class: "src"}, l.source)), h("td", {class: "num"}, l.value))))] : null),
      h("div", {}, h("h3", {}, b.label === "Neutral" ? "What would change the view" : "What would invalidate it"), h("ul", {class: "bullets"}, b.invalidation.map(t => h("li", {}, t))),
        h("h3", {}, "Score drivers"), b.drivers.map(d => h("div", {class: "driver", title: `${d.detail} (${d.source})`}, h("span", {}, d.label, h("span", {class: "src"}, d.detail)),
          h("div", {class: "bar"}, h("i", {style: `background:${color(d.points)};left:0;width:${100 * Math.abs(d.points) / widest}%`})),
          h("span", {class: `num ${d.points > 0 ? "pos" : d.points < 0 ? "neg" : "muted"}`}, `${d.points > 0 ? "+" : ""}${d.points}`))))));
}
function feed() {
  const r = state.report, ahead = r.speakers.filter(s => new Date(s.time) > now()).slice(0, 5);
  return h("div", {class: "stack feed"},
    h("div", {class: "panel"}, h("h2", {}, "Central bank speakers"), ahead.length ? h("ul", {class: "list"}, ahead.map(s => h("li", {}, h("div", {class: "time"}, `${utcStamp(s.time)} ${s.bank}`),
      h("b", {}, s.speaker), h("div", {class: "small muted"}, `${s.text} ${s.source}`)))) : h("p", {class: "muted"}, "None scheduled in any source.")),
    h("div", {class: "panel"}, h("h2", {}, "Headlines"), r.headlines.length ? h("ul", {class: "list"}, r.headlines.slice(0, 9).map(x => h("li", {}, h("div", {class: "time"}, `${utcStamp(x.time)} ${x.source}`),
      x.url ? h("a", {href: x.url, target: "_blank", rel: "noopener noreferrer"}, x.title) : x.title))) : h("p", {class: "muted"}, "No feed returned a headline.")),
    h("div", {class: "panel"}, h("h2", {}, "Correlation regime"), r.regimes.map(t => h("p", {}, t))));
}
const table = (heads, rows) => h("div", {class: "scroll"}, h("table", {class: "data"}, h("thead", {}, h("tr", {}, heads.map(t => h("th", {}, t)))), h("tbody", {}, rows)));
function prior() {
  const rows = groups(state.report.prior).map(g => {
    const said = g.filter(e => e.reaction).map(e => e.reaction);
    return [h("tr", {class: "group"}, h("td", {colspan: 5}, `${zone(g[0].time, "UTC", DAY)} ${zone(g[0].time, "UTC", HM)} UTC, ${g[0].group}`)),
      g.map(e => h("tr", {}, h("td", {}, h("b", {}, e.name), h("span", {class: "muted small"}, ` ${e.period}`), h("span", {class: "src"}, e.checked.length ? `Matches ${e.checked.join(", ")}` : e.actual ? "Single source" : "")),
        h("td", {}, value(e.actual, true)), h("td", {}, value(e.forecast, true)),
        h("td", {}, value(e.previous, true), e.first ? h("span", {class: "src"}, `first print ${e.first.text}`) : null),
        h("td", {}, e.units === null ? h("span", {class: "na"}, NA) : e.units === 0 ? "In line" : h("span", {class: e.units > 0 ? "hot" : "cooler"}, `${e.units > 0 ? "Hotter" : "Cooler"} by ${Math.abs(e.units).toFixed(1)} units`)))),
      said.map(x => h("tr", {}, h("td", {colspan: 5, class: "muted"}, `${x.text} (${x.source})`)))];
  });
  return h("div", {class: "panel"}, h("h2", {}, "Past releases"), h("p", {class: "muted"}, "Hotter means more hawkish or stronger than consensus. One unit is a typical miss for that release."),
    rows.length ? table(["Release", "Actual", "Consensus", "Previous", "Surprise"], rows) : h("p", {class: "empty"}, "No releases in the window were returned."));
}
function context() {
  const items = state.report.readings;
  if (!items.length) return h("div", {class: "panel"}, h("h2", {}, "Positioning and rates"), h("p", {class: "muted"}, "This view needs a London Strategic Edge key. It shows futures positioning, implied volatility and US minus German yield spreads."));
  let last = "";
  const rows = items.map(x => [x.group !== last ? (last = x.group, h("tr", {class: "group"}, h("td", {colspan: 5}, x.group))) : null,
    h("tr", {}, h("td", {}, h("b", {}, x.label)), h("td", {class: "num"}, x.value), h("td", {}, x.change || NA), h("td", {}, x.meaning), h("td", {}, h("span", {class: "src"}, x.source), h("span", {class: "src"}, dayText(x.date))))]);
  return h("div", {class: "panel"}, h("h2", {}, "Positioning and rates"), h("p", {class: "muted"}, "Context only. None of this feeds the bias score."), table(["Measure", "Latest", "Change", "What it means", "Source"], rows));
}
function sources() {
  const r = state.report;
  return h("div", {class: "stack"},
    h("div", {class: "panel"}, h("h2", {}, `Data quality ${r.quality.score}/100`), h("p", {class: "muted"}, "How much of the report is sourced and fresh. It says nothing about whether a view is right."),
      table(["Part", "Score", "Detail"], r.quality.parts.map(p => h("tr", {}, h("td", {}, p.label), h("td", {class: "num"}, `${p.pct}%`), h("td", {}, p.detail))))),
    h("div", {class: "panel"}, h("h2", {}, "Connections"), table(["Source", "Status", "Detail"], r.health.map(x => h("tr", {}, h("td", {}, h("b", {}, x.name)), h("td", {class: x.status}, x.status === "OK" ? "OK" : x.status[0] + x.status.slice(1).toLowerCase()), h("td", {}, x.detail)))),
      r.missing.length ? h("p", {class: "muted small"}, `Keys not set: ${r.missing.join(", ")}`) : null, r.issues.map(t => h("p", {class: "hot small"}, t))),
    h("div", {class: "panel"}, h("h2", {}, "Where sources disagreed"), r.conflicts.length ? table(["Event", "Field", "Used", "Also reported"], r.conflicts.map(c => h("tr", {}, h("td", {}, c.event), h("td", {}, c.field), h("td", {}, `${c.used} (${c.used_source})`), h("td", {}, c.others)))) : h("p", {class: "muted"}, "No disagreements.")));
}

function drawMain() {
  if (!state.report) return;
  const body = {overview: () => h("div", {class: "overview"}, h("div", {class: "panel"}, h("h2", {}, "Next releases"), calendar(6)), playbook(chosen), feed()),
    calendar: () => h("div", {class: "panel"}, h("h2", {}, "Upcoming releases"), calendar()), prior, context, sources}[view]();
  $("main").replaceChildren(body);
}
function drawFrame() {
  $("tabs").replaceChildren(...Object.entries(VIEWS).map(([k, name]) => h("button", {type: "button", role: "tab", "aria-selected": String(k === view), onclick: () => { view = k; draw(); }}, name)));
  const r = state.report, notes = [];
  if (offline) notes.push("The terminal program is not responding. Start it again to resume.");
  if (state.error) notes.push(state.error);
  if (r && r.kind === "captured") notes.push(`Snapshot from ${utcStamp(r.as_of)}. Prices and dates do not update.`);
  if (r && r.kind === "synthetic") notes.push("Synthetic test data. Every number here is invented.");
  const auth = state && state.auth;
  if (auth && auth.enabled) {
    if (!auth.user) notes.push("Community demo mode. Login with Discord to unlock live updates, custom API keys, and AI brief.");
    else if (!auth.premium) notes.push(`Signed in as ${auth.user.username} (Demo). A Premium Discord role is required for live mode.`);
  }
  const hasQuotes = r && Object.values(r.books || {}).some(b => b.quote);
  if (r && state.editable && r.missing.includes("LSE_API_KEY") && !hasQuotes) notes.push("No price feed. Add your London Strategic Edge key under API keys to get live prices and levels.");
  $("notice").hidden = !notes.length; $("notice").textContent = notes.join(" ");
  $("discordlogin").hidden = !(auth && auth.enabled && !auth.user);
  $("discordlogout").hidden = !(auth && auth.enabled && auth.user);
  if (auth && auth.user) $("discordlogout").textContent = `${auth.user.username} (Logout)`;
  $("pdf").hidden = !state.pdf; $("aibtn").hidden = $("refresh").hidden = $("keys").hidden = !state.editable;
  $("footer").replaceChildren(r ? h("details", {}, h("summary", {}, `Research tool, not financial advice. Run ${r.run_id}, data as of ${utcStamp(r.as_of)}${state.next ? `, next update ${zone(state.next, "UTC", HM)}Z` : ""}.`), h("p", {}, r.disclaimer)) : "");
}
function drawStatus() {
  const s = offline ? "Disconnected" : live.busy ? "Updating" : live.status;
  $("status").textContent = s === "Live" ? "Live prices" : s;
  $("status").className = "status " + (s === "Live" ? "live" : s === "Snapshot" ? "snap" : /Stopped|Disconnected|Reconnecting/.test(s) ? "bad" : "");
  $("refresh").disabled = live.busy; $("refresh").textContent = live.busy ? "Updating" : "Refresh";
}
function tickClocks() {
  const t = new Date().toISOString(), T = {...HM, second: "2-digit"};
  $("clocks").replaceChildren(...[["Casablanca", casa(t)], ["UTC", "UTC"], ["New York", "America/New_York"]].map(([n, z]) => h("span", {}, `${n} `, h("b", {}, zone(t, z, T)))));
  document.querySelectorAll("[data-until]").forEach(el => { el.textContent = until(el.dataset.until); });
}
function draw() { drawFrame(); drawStatus(); drawCards(); drawMain(); }

const get = async path => { const r = await fetch(path); if (!r.ok) throw new Error(r.status); return r.json(); };
const post = async (path, body) => {
  const r = await fetch(path, {method: "POST", headers: {"X-Ophanim": "1", "Content-Type": "application/json"}, body: JSON.stringify(body || {})});
  const reply = await r.json();
  if (!r.ok) throw new Error(reply.error || "The request failed.");
  return reply;
};
async function poll() {
  try {
    live = await get("/api/ticks");
    const back = offline;
    offline = false;
    if (!state || state.version !== live.version || back) { state = await get("/api/state"); draw(); } else { drawStatus(); if (Object.keys(live.ticks).length) drawCards(); }
  } catch (e) {
    if (!offline && state) { offline = true; drawFrame(); drawStatus(); }
  }
  setTimeout(poll, 1000);
}
$("refresh").addEventListener("click", async () => {
  live.busy = true; drawStatus();
  try {
    const reply = await post("/api/refresh", state && state.web_keys ? {keys: activeWebKeys()} : {});
    if (reply.report) { state.report = reply.report; live.busy = false; draw(); }
  } catch (e) { $("notice").hidden = false; $("notice").textContent = e.message; live.busy = false; drawStatus(); }
});
$("discordlogout").addEventListener("click", async () => { await post("/auth/logout"); location.reload(); });
$("aibtn").addEventListener("click", () => { $("aierror").textContent = ""; $("aidialog").showModal(); });
$("aicancel").addEventListener("click", () => $("aidialog").close());
$("aiform").addEventListener("submit", async ev => {
  ev.preventDefault();
  $("aierror").textContent = ""; $("airun").disabled = true; $("aioutput").textContent = "Thinking...";
  try {
    const body = {question: $("aiquestion").value, report: state ? state.report : null};
    if (state && state.web_keys) body.keys = activeWebKeys();
    const reply = await post("/api/ai", body);
    $("aioutput").className = "aiout";
    $("aioutput").textContent = `${reply.summary}\n\n— ${reply.model}`;
  } catch (e) { $("aierror").textContent = e.message; $("aioutput").textContent = ""; }
  $("airun").disabled = false;
});
$("keys").addEventListener("click", async () => {
  const saved = await get("/api/keys");
  const webStore = saved.web_keys ? webKeysStore() : null;
  const keyMap = webStore ? Object.fromEntries(Object.keys(saved.keys).map(k => [k, Boolean((webStore.keys || {})[k])])) : saved.keys;
  const enabledMap = webStore ? (webStore.enabled || {}) : (saved.enabled || {});
  $("keypath").textContent = saved.path; $("formerror").textContent = "";
  $("fields").replaceChildren(...Object.entries(keyMap).map(([n, set]) => {
    const enabled = enabledMap[n] !== false;
    const badge = h("span", {class: `keystate ${!set ? "na" : enabled ? "OK" : "PARTIAL"}`}, !set ? "Not set" : enabled ? "Active" : "Suspended");
    const chk = h("input", {type: "checkbox", id: `en_${n}`, "data-key-toggle": n, checked: enabled ? "checked" : null});
    const inp = h("input", {id: n, name: n, type: "password", autocomplete: "off", spellcheck: "false", placeholder: set ? (enabled ? "Saved (active)" : "Saved (suspended)") : "Not set"});
    const sync = () => {
      badge.textContent = !set && !inp.value.trim() ? "Not set" : chk.checked ? "Active" : "Suspended";
      badge.className = `keystate ${!set && !inp.value.trim() ? "na" : chk.checked ? "OK" : "PARTIAL"}`;
    };
    chk.addEventListener("change", sync);
    inp.addEventListener("input", () => { if (inp.value.trim()) chk.checked = true; sync(); });
    return h("div", {class: "keyrow"},
      h("div", {class: "keyhead"}, h("label", {for: `en_${n}`, class: "keytoggle"}, chk, h("span", {}, n)), badge),
      h("div", {class: "small muted"}, KEY_NOTES[n] || ""), inp);
  }));
  $("dialog").showModal();
});
$("cancel").addEventListener("click", () => $("dialog").close());
$("form").addEventListener("submit", async ev => {
  ev.preventDefault();
  const keys = Object.fromEntries(new FormData($("form")));
  const enabled = {};
  $("fields").querySelectorAll("[data-key-toggle]").forEach(el => { enabled[el.dataset.keyToggle] = el.checked; });
  if (state && state.web_keys) {
    const prev = webKeysStore().keys || {};
    const merged = {...prev};
    for (const [k, v] of Object.entries(keys)) if (v.trim()) merged[k] = v.trim();
    localStorage.setItem("ophanim_web_keys", JSON.stringify({keys: merged, enabled}));
    $("dialog").close();
    $("refresh").click();
    return;
  }
  try { await post("/api/keys", {keys, enabled}); $("dialog").close(); live.busy = true; drawStatus(); } catch (e) { $("formerror").textContent = e.message; }
});
document.addEventListener("keydown", ev => {
  const i = Number(ev.key) - 1, names = Object.keys(VIEWS);
  if (names[i] && state && !ev.ctrlKey && !ev.metaKey && !ev.altKey && ev.target.tagName !== "INPUT") { view = names[i]; draw(); }
});
tickClocks(); setInterval(tickClocks, 1000); poll();
