// Seite "Overview": Stand je Messreihe, offene Störung, letzte Stunde, letzte Störungen.

import * as api from "../api.js";
import { card, h, kv, table, tile } from "../dom.js";
import {
  SOURCES, ago, assessmentBadge, duration, incidentBadge, label, layerBadge, ms, num, pct,
  reasons, share, stateLegend, stream, time, triggerText, violationText,
} from "../format.js";
import { link } from "../state.js";
import { seriesCharts } from "./series-charts.js";

/** Gerät und Netz als Schlüssel-Wert-Liste. */
export function contextList(ctx) {
  if (!ctx) return h("p.muted", null, "No network detected.");
  return kv([
    ["Device", ctx.host || "unknown"],
    ["Own IP", ctx.local_ip || "unknown"],
    ["Router", ctx.gateway],
    ["Interface", ctx.interface],
    ["VPN", ctx.vpn || "none"],
    ["Context", h("a", { href: link("network", { context: ctx.id }) }, `#${ctx.id}`)],
  ]);
}

/**
 * Zustandsstreifen: jede Runde der letzten Stunde als schmaler Balken, älteste links.
 * Bei sehr vielen Runden werden benachbarte zusammengefasst; der schlechteste Zustand
 * gewinnt (auffällig vor unbekannt vor sauber), damit kein Ausreißer verschwindet.
 * @param {string} timeline  ein Zeichen je Runde: c = sauber, a = auffällig, u = unbekannt
 */
export function statusStrip(timeline, maxCells = 90) {
  const rank = { c: 0, u: 1, a: 2 };
  const per = Math.max(1, Math.ceil(timeline.length / maxCells));
  const cells = [];
  for (let i = 0; i < timeline.length; i += per) {
    const chunk = timeline.slice(i, i + per);
    cells.push([...chunk].reduce((worst, x) => (rank[x] > rank[worst] ? x : worst), "c"));
  }
  const bad = [...timeline].filter((x) => x === "a").length;
  return h("div.strip", {
    role: "img",
    title: `${bad} of ${timeline.length} rounds anomalous (oldest left, newest right)`,
    "aria-label": `${bad} of ${timeline.length} rounds anomalous`,
  }, cells.map((x) => h(`span.s-${x}`)));
}

/** Diagnosen einer Störung je Quelle (eine Zelle pro Quelle). */
export function diagnosisCells(incident, sources) {
  return sources.map((source) => {
    const found = incident.diagnoses.filter((d) => d.source === source);
    const latest = found[found.length - 1];
    return h("td", null, latest ? layerBadge(latest.layer) : h("span.muted", null, "–"));
  });
}

/** Ebenen der Übersicht, von unten nach oben (wie die Regel-Diagnose prüft). */
const HERO_LEVELS = [
  { probe: "ping_gateway", name: "Router", hint: "your home network" },
  { probe: "ping_internet", name: "Internet", hint: "your provider and beyond" },
  { probe: "dns_lookup", name: "DNS", hint: "name resolution" },
];

/**
 * Großer Kopf der Übersicht: Gesamturteil auf einen Blick und die Kette
 * Router → Internet → DNS mit dem Zustand der jeweils letzten Runde.
 * Das Urteil folgt nur aus Daten, die die Seite ohnehin hat:
 * offene Störung > auffällige letzte Runde > veraltete Messung > alles gut.
 */
function hero(data, open, stale) {
  const anomalous = data.streams.filter((s) => s.latest.assessment === "anomalous").length;
  let kind = "ok";
  let symbol = "✓";
  let headline = "Your connection looks good";
  let sub = `All ${data.streams.length} streams clean · last round ${ago(data.last_ts)}`;
  if (open.length) {
    kind = "bad";
    symbol = "▲";
    headline = `Incident ongoing for ${duration(open[0].duration_s)}`;
    sub = triggerText(open[0].trigger);
  } else if (anomalous) {
    kind = "warn";
    symbol = "▲";
    headline = "Something is off right now";
    sub = `${anomalous} of ${data.streams.length} streams anomalous in the latest round`;
  } else if (stale) {
    kind = "neutral";
    symbol = "?";
    headline = "No current measurements";
    sub = `Last round ${ago(data.last_ts)}`;
  }

  const levels = HERO_LEVELS.map((level) => {
    const list = data.streams.filter((s) => s.probe === level.probe);
    const worst = list.find((s) => s.latest.assessment === "anomalous")
      ?? list.find((s) => s.latest.assessment !== "clean") ?? list[0];
    const values = list.map((s) => s.latest.latency_ms).filter((v) => v !== null && v !== undefined);
    const avg = values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;
    return h("div.hero-level", { title: `${level.name}: ${level.hint}` },
      worst ? assessmentBadge(worst.latest.assessment) : assessmentBadge("unknown"),
      h("div", null,
        h("div.hero-level-name", null, level.name),
        h("div.hero-level-value", null, list.length ? ms(avg) : "not measured")));
  });

  return h(`section.hero.${kind}`, null,
    h("div.hero-main", null,
      h("div.hero-symbol", { "aria-hidden": "true" }, symbol),
      h("div", null,
        h("div.hero-headline", null, headline),
        h("div.hero-sub", null, sub,
          open.length ? [" · ", h("a", { href: link(`incident/${open[0].id}`) }, "Details →")] : null))),
    h("div.hero-chain", null,
      levels.flatMap((el, i) => (i ? [h("span.hero-arrow", { "aria-hidden": "true" }, "→"), el] : [el]))));
}

export async function render() {
  const [data, last] = await Promise.all([
    api.overview(60),
    api.series({ since: "1h" }, 240),
  ]);
  const root = h("div");
  root.append(h("div.page-head", null,
    h("div", null, h("h1", null, "Overview"),
      h("p.lead", null, "Is the network fine right now, and if not, where is the problem? All times are local.")),
  ));

  if (!data.last_ts) {
    root.append(h("div.banner.info", null, "No measurements stored yet. Start measuring with 'rootping start' (or 'rootping run')."));
    return root;
  }

  const open = data.recent_incidents.filter((i) => i.is_open);
  const stale = (Date.now() - Date.parse(data.last_ts)) / 1000 > 120;
  root.append(hero(data, open, stale));
  for (const inc of open.slice(1)) {
    root.append(h("div.banner.bad", null,
      h("strong", null, `Incident #${inc.id} ongoing for ${duration(inc.duration_s)}`),
      h("span", null, triggerText(inc.trigger)),
      h("a", { href: link(`incident/${inc.id}`) }, "Details →")));
  }
  if (stale) {
    root.append(h("div.banner.warn", null,
      `Last round ${ago(data.last_ts)}. Is the service ('rootping run') running?`));
  }

  const clean = data.streams.filter((s) => s.latest.assessment === "clean").length;
  const rounds = data.streams.reduce((n, s) => n + s.rounds - s.unknown, 0);
  const anomalous = data.streams.reduce((n, s) => n + s.anomalous, 0);
  root.append(h("div.tiles", null,
    tile("Streams clean", `${clean} / ${data.streams.length}`, "latest round per stream", link("rounds")),
    tile("Anomalous rounds (1 h)", share(anomalous, rounds), `${anomalous} of ${rounds}`, link("rounds", { anomalous: 1, since: "1h" })),
    tile("Incidents", String(data.incidents_total), data.incidents_open ? `${data.incidents_open} open` : "none open", link("incidents")),
    tile("Stored rounds", num(data.measurement_count, 0), `since ${time(data.first_ts, { year: true, seconds: false })}`),
    tile("Last round", ago(data.last_ts), time(data.last_ts)),
  ));

  const rows = data.streams.map((s) => {
    const m = s.latest;
    const rated = s.rounds - s.unknown;
    const why = m.violations.map(violationText).join(", ");
    return h("tr.click", {
      class: m.assessment === "anomalous" ? "anomalous" : null,
      onclick: () => { location.hash = link("rounds", { probe: s.probe, target: s.target, since: "1h" }); },
    },
    h("td", null, stream(s.probe, s.target)),
    h("td", null, assessmentBadge(m.assessment)),
    h("td.num", null, ms(m.latency_ms)),
    h("td.num", null, ms(m.max_ms)),
    h("td.num", null, pct(m.loss_pct)),
    h("td.num", null, ms(m.jitter_ms)),
    h("td", null, why ? h("span.why", null, why) : m.error ? `error ${m.error}` : "–"),
    h("td", null, statusStrip(s.timeline)),
    h("td.num", null, `${s.anomalous} / ${rated}`),
    h("td.small", null, reasons(s.reasons) || "–"));
  });
  root.append(card("Current state", "latest round per stream · click shows the rounds",
    table(["Stream", { label: h("span", { title: "state of the latest round" }, "") }, { label: "avg", num: true }, { label: "max", num: true },
      { label: "Loss", num: true }, { label: "Jitter", num: true }, "Why anomalous",
      "Last hour", { label: "anomalous (1 h)", num: true }, "Reasons (1 h)"], rows,
    "Nothing was measured in the last 60 minutes."),
    stateLegend()));

  const grid = h("div.grid.two");
  grid.append(card("Device & network", "of the latest round", contextList(data.context)));
  const incRows = data.recent_incidents.map((inc) => h("tr.click", {
    onclick: () => { location.hash = link(`incident/${inc.id}`); },
  },
  h("td", null, `#${inc.id}`),
  h("td.nowrap", null, time(inc.start_ts)),
  h("td.nowrap", null, duration(inc.duration_s)),
  h("td", null, incidentBadge(inc)),
  ...diagnosisCells(inc, data.sources)));
  grid.append(card("Recent incidents", null,
    table(["#", "Start", "Duration", "Status", ...data.sources.map((s) => label(SOURCES, s))],
      incRows, data.has_incident_tables ? "No incidents so far." : "No incident tables yet (run 'rootping run' once)."),
    h("p.small", null, h("a", { href: link("incidents") }, "All incidents →"))));
  root.append(grid);

  root.append(h("h2", { style: { margin: "18px 0 10px" } }, "Last hour"));
  if (!data.streams.length) {
    root.append(h("p.muted", null, "Nothing was measured in the last hour. ",
      h("a", { href: link("history", { since: "all", start: null, end: null }) }, "See the full history →")));
    return root;
  }
  const charts = seriesCharts(last, { only: ["internet", "gateway", "dns"], height: 170, compact: true, syncKey: "overview" });
  root.append(h("div.grid.two", null, charts));
  return root;
}
