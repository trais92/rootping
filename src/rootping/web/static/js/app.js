// Einstieg der Weboberfläche: Seitenleiste, Kopfleiste, Seitenwechsel, Live-Modus.
//
// Jede Seite ist ein Modul unter pages/ mit einer Funktion render(ctx), die
// ein fertiges Element zurückgibt. Eine neue Seite = ein Modul + ein Eintrag
// in PAGES.

import * as api from "./api.js";
import { seedColors } from "./charts.js";
import { append, h } from "./dom.js";
import { ago } from "./format.js";
import * as evaluation from "./pages/evaluation.js";
import * as history from "./pages/history.js";
import * as incident from "./pages/incident.js";
import * as incidents from "./pages/incidents.js";
import * as measurements from "./pages/measurements.js";
import * as network from "./pages/network.js";
import * as overview from "./pages/overview.js";
import * as patterns from "./pages/patterns.js";
import * as settingsPage from "./pages/settings.js";
import { RANGES, current, range, setSince } from "./state.js";

/** Seiten: Adresse → [Titel in der Seitenleiste, Modul]. Ohne Titel nicht in der Leiste. */
const PAGES = {
  overview: ["Overview", overview],
  history: ["History", history],
  stats: ["Stats", patterns],
  incidents: ["Incidents", incidents],
  incident: [null, incident],
  rounds: ["Rounds", measurements],
  network: ["Network & devices", network],
  evaluation: ["Evaluation", evaluation],
  settings: ["Settings", settingsPage],
};

/** Seiten, auf die sich die Zeitraum-Auswahl auswirkt. */
const USES_RANGE = new Set(["history", "stats", "rounds", "network"]);

const view = document.getElementById("view");
const state = { settings: null, timer: null, live: true, rendering: false, open: 0, title: "RootPing", lastIncident: null, notify: false };

try {
  state.live = localStorage.getItem("rootping-live") !== "0";
  state.notify = localStorage.getItem("rootping-notify") === "1";
} catch {
  // ohne Speicher: Live bleibt an, Meldungen aus
}

/** Tab-Titel und Symbol zeigen offene Störungen, auch wenn der Tab im Hintergrund liegt. */
function showStatusInTab() {
  document.title = state.open ? `(${state.open}) Incident · ${state.title}` : state.title;
  const icon = document.querySelector('link[rel="icon"]');
  const href = state.open ? "/static/favicon-bad.svg" : "/static/favicon.svg";
  if (icon && icon.getAttribute("href") !== href) icon.setAttribute("href", href);
}

/** Schalter "Melden": Browser-Meldung bei neuen Störungen (nur nach Zustimmung). */
function renderNotifyButton() {
  const button = document.getElementById("notify");
  if (!("Notification" in window)) {
    button.hidden = true;
    return;
  }
  const on = state.notify && Notification.permission === "granted";
  button.classList.toggle("active", on);
  button.title = Notification.permission === "denied"
    ? "Notifications are blocked for this page in the browser"
    : on ? "Notifies about new incidents while this page is open (click to turn off)" : "Show a browser notification for new incidents";
}

async function toggleNotify() {
  if (!state.notify && Notification.permission !== "granted") {
    if ((await Notification.requestPermission()) !== "granted") return renderNotifyButton();
  }
  state.notify = !state.notify;
  try { localStorage.setItem("rootping-notify", state.notify ? "1" : "0"); } catch { /* ohne Speicher */ }
  renderNotifyButton();
}

/** Meldet eine Störung, die seit dem letzten Abruf neu begonnen hat. */
function notifyNewIncident(data) {
  const newest = data.recent_incidents[0];
  const seen = state.lastIncident;
  state.lastIncident = newest?.id ?? 0;
  if (seen === null || !newest || newest.id <= seen || !newest.is_open) return; // erster Abruf: nur merken
  if (!state.notify || !("Notification" in window) || Notification.permission !== "granted") return;
  const t = newest.trigger || {};
  const note = new Notification(`RootPing: incident #${newest.id}`, {
    body: `${t.probe ?? ""} ${t.target ?? ""}`.trim() || "new incident detected",
    icon: "/static/favicon-bad.svg",
    tag: `rootping-${newest.id}`,
  });
  note.onclick = () => { window.focus(); location.hash = `#/incident/${newest.id}`; };
}

function renderNav(openIncidents = state.open) {
  const nav = document.getElementById("nav");
  const page = current().page;
  nav.textContent = "";
  for (const [key, [title]] of Object.entries(PAGES)) {
    if (!title) continue;
    const isCurrent = page === key || (key === "incidents" && page === "incident");
    nav.append(h("a", { href: `#/${key}`, class: isCurrent ? "current" : null },
      title, key === "incidents" && openIncidents ? h("span.count", { title: "open incidents" }, String(openIncidents)) : null));
  }
  nav.append(h("div.foot", null, `RootPing ${state.settings?.version ?? ""}`, h("br"), "read-only"));
}

function renderRanges() {
  const box = document.getElementById("ranges");
  const r = range();
  box.textContent = "";
  for (const [value, text] of RANGES) {
    box.append(h("button", { type: "button", class: r.since === value ? "active" : null, onclick: () => setSince(value) }, text));
  }
  if (r.start) box.append(h("button.active", { type: "button", title: "range selected with the mouse" }, "Selection"));
  box.style.opacity = USES_RANGE.has(current().page) ? "1" : "0.45";
  box.title = USES_RANGE.has(current().page) ? "" : "The time range applies to History, Stats, Rounds and Network";
}

/** Kopfleiste: Gerät und Netz, Zeit der letzten Messung, offene Störungen. */
async function renderHeader() {
  const device = document.getElementById("device");
  const live = document.getElementById("live");
  try {
    const data = await api.overview(10);
    const ctx = data.context;
    device.textContent = "";
    if (ctx) {
      append(device, [
        h("span.chip", { title: "computer name" }, "Device ", h("b", null, ctx.host || "?")),
        h("span.chip", { title: "own IPv4 address" }, "IP ", h("b", null, ctx.local_ip || "?")),
        h("span.chip", { title: `home router via ${ctx.interface}` }, "Router ", h("b", null, ctx.gateway)),
        ctx.vpn ? h("span.chip", { title: "VPN adapter" }, "VPN ", h("b", null, ctx.vpn)) : null,
      ]);
    }
    const age = data.last_ts ? (Date.now() - Date.parse(data.last_ts)) / 1000 : Infinity;
    const level = data.incidents_open ? "bad" : age > 120 ? "warn" : "ok";
    const text = data.incidents_open
      ? `${data.incidents_open} incident open · last round ${ago(data.last_ts)}`
      : data.last_ts ? `last round ${ago(data.last_ts)}` : "no measurements yet";
    live.textContent = "";
    live.append(h(`span.dot.${level}`), h("span", null, text));
    state.open = data.incidents_open;
    notifyNewIncident(data);
    showStatusInTab();
    renderNav();
    seedColors(data.streams.map((s) => `${s.probe}|${s.target}`));
  } catch (err) {
    live.textContent = "";
    live.append(h("span.dot.warn"), h("span", null, err.message));
    renderNav();
  }
}

/** Zeichnet die aktuelle Seite. quiet = Live-Aktualisierung (ohne "lädt …"). */
async function renderPage(quiet = false) {
  if (state.rendering) return;
  state.rendering = true;
  const route = current();
  const entry = PAGES[route.page];
  renderRanges();
  try {
    if (!entry) throw new Error("This page does not exist.");
    if (!quiet) view.replaceChildren(h("p.loading", null, "loading …"));
    const scroll = window.scrollY;
    const el = await entry[1].render({ route, settings: state.settings });
    view.replaceChildren(el);
    if (quiet) window.scrollTo(0, scroll);
    state.title = `${entry[0] ?? `Incident #${route.id}`} – RootPing`;
    showStatusInTab();
  } catch (err) {
    view.replaceChildren(h("div.banner.warn", null, h("strong", null, "Error: "), err.message));
  } finally {
    state.rendering = false;
  }
}

/** Live-Modus: alle refresh_seconds Kopfleiste und Seite neu laden (nicht bei fester Auswahl). */
function schedule() {
  clearInterval(state.timer);
  const button = document.getElementById("refresh");
  button.classList.toggle("active", state.live);
  const seconds = state.settings?.web?.refresh_seconds ?? 10;
  button.title = seconds ? `Reload every ${seconds} s` : "Automatic reload is turned off in [web]";
  if (!state.live || !seconds) return;
  state.timer = setInterval(() => {
    if (document.hidden) return;
    renderHeader();
    // Feste Zeiträume und Detailseiten ändern sich nicht; Formulare nicht stören.
    const route = current();
    if (route.params.get("start") || route.page === "settings") return;
    if (document.activeElement?.tagName === "SELECT") return;
    if (document.body.dataset.busy) return; // z. B. der KI-Agent arbeitet gerade
    renderPage(true);
  }, seconds * 1000);
}

async function start() {
  document.getElementById("refresh").addEventListener("click", () => {
    state.live = !state.live;
    try { localStorage.setItem("rootping-live", state.live ? "1" : "0"); } catch { /* ohne Speicher */ }
    schedule();
  });
  document.getElementById("notify").addEventListener("click", toggleNotify);
  renderNotifyButton();
  document.getElementById("theme").addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    const next = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("rootping-theme", next); } catch { /* ohne Speicher */ }
    renderPage(true); // Diagramme mit neuen Farben zeichnen
  });
  window.addEventListener("hashchange", () => { renderPage(); renderNav(); });
  try {
    state.settings = await api.settings();
  } catch (err) {
    state.settings = { web: { refresh_seconds: 10, max_points: 600 } };
    console.warn(err);
  }
  await renderHeader();
  await renderPage();
  schedule();
}

start();
