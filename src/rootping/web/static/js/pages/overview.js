// Seite "Übersicht": Stand je Messreihe, offene Störung, letzte Stunde, letzte Störungen.

import * as api from "../api.js";
import { card, h, kv, table, tile } from "../dom.js";
import {
  SOURCES, ago, assessmentBadge, duration, incidentBadge, label, layerBadge, ms, num, pct,
  reasons, share, stream, time, triggerText,
} from "../format.js";
import { link } from "../state.js";
import { seriesCharts } from "./series-charts.js";

/** Gerät und Netz als Schlüssel-Wert-Liste. */
export function contextList(ctx) {
  if (!ctx) return h("p.muted", null, "Kein Netz erkannt.");
  return kv([
    ["Gerät", ctx.host || "unbekannt"],
    ["Eigene IP", ctx.local_ip || "unbekannt"],
    ["Router", ctx.gateway],
    ["Netzwerkkarte", ctx.interface],
    ["VPN", ctx.vpn || "keins"],
    ["Kontext", h("a", { href: link("netz", { context: ctx.id }) }, `#${ctx.id}`)],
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
    title: `${bad} von ${timeline.length} Runden auffällig (links älteste, rechts neueste)`,
    "aria-label": `${bad} von ${timeline.length} Runden auffällig`,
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

export async function render() {
  const [data, last] = await Promise.all([
    api.overview(60),
    api.series({ since: "1h" }, 240),
  ]);
  const root = h("div");
  root.append(h("div.page-head", null,
    h("div", null, h("h1", null, "Übersicht"),
      h("p.lead", null, "Aktueller Zustand des Netzes, bewertet mit den Schwellen aus der Konfiguration. Alle Zeiten in Ortszeit.")),
  ));

  if (!data.last_ts) {
    root.append(h("div.banner.info", null, "Noch keine Messungen gespeichert. Erst 'rootping run' starten."));
    return root;
  }

  const open = data.recent_incidents.filter((i) => i.is_open);
  for (const inc of open) {
    root.append(h("div.banner.bad", null,
      h("strong", null, `Störung #${inc.id} läuft seit ${duration(inc.duration_s)}`),
      h("span", null, triggerText(inc.trigger)),
      h("a", { href: link(`stoerung/${inc.id}`) }, "Details →")));
  }
  const stale = (Date.now() - Date.parse(data.last_ts)) / 1000 > 120;
  if (stale) {
    root.append(h("div.banner.warn", null,
      `Letzte Messung ${ago(data.last_ts)}. Läuft der Messdienst ('rootping run')?`));
  }

  const clean = data.streams.filter((s) => s.latest.assessment === "clean").length;
  const rounds = data.streams.reduce((n, s) => n + s.rounds - s.unknown, 0);
  const anomalous = data.streams.reduce((n, s) => n + s.anomalous, 0);
  root.append(h("div.tiles", null,
    tile("Messreihen unauffällig", `${clean} / ${data.streams.length}`, "letzte Runde je Messreihe", link("messrunden")),
    tile("Auffällige Runden (1 h)", share(anomalous, rounds), `${anomalous} von ${rounds}`, link("messrunden", { anomalous: 1, since: "1h" })),
    tile("Störungen", String(data.incidents_total), data.incidents_open ? `${data.incidents_open} offen` : "keine offen", link("stoerungen")),
    tile("Gespeicherte Runden", num(data.measurement_count, 0), `seit ${time(data.first_ts, { year: true, seconds: false })}`),
    tile("Letzte Messung", ago(data.last_ts), time(data.last_ts)),
  ));

  const rows = data.streams.map((s) => {
    const m = s.latest;
    const rated = s.rounds - s.unknown;
    const why = m.violations.map((v) => v.text).join(", ");
    return h("tr.click", {
      class: m.assessment === "anomalous" ? "anomalous" : null,
      onclick: () => { location.hash = link("messrunden", { probe: s.probe, target: s.target, since: "1h" }); },
    },
    h("td", null, stream(s.probe, s.target)),
    h("td", null, assessmentBadge(m.assessment)),
    h("td.num", null, ms(m.latency_ms)),
    h("td.num", null, ms(m.max_ms)),
    h("td.num", null, pct(m.loss_pct)),
    h("td.num", null, ms(m.jitter_ms)),
    h("td", null, why ? h("span.why", null, why) : m.error ? `Fehler ${m.error}` : "–"),
    h("td", null, statusStrip(s.timeline)),
    h("td.num", null, `${s.anomalous} / ${rated}`),
    h("td.small", null, reasons(s.reasons) || "–"));
  });
  root.append(card("Aktueller Stand", "letzte Runde je Messreihe · Klick zeigt die Runden",
    table(["Messreihe", "Zustand", { label: "ø", num: true }, { label: "max", num: true },
      { label: "Verlust", num: true }, { label: "Jitter", num: true }, "Warum auffällig",
      "Verlauf (1 h)", { label: "auffällig (1 h)", num: true }, "Gründe (1 h)"], rows,
    "In den letzten 60 Minuten wurde nichts gemessen.")));

  const grid = h("div.grid.two");
  grid.append(card("Gerät und Netz", "der neuesten Messung", contextList(data.context)));
  const incRows = data.recent_incidents.map((inc) => h("tr.click", {
    onclick: () => { location.hash = link(`stoerung/${inc.id}`); },
  },
  h("td", null, `#${inc.id}`),
  h("td.nowrap", null, time(inc.start_ts)),
  h("td.nowrap", null, duration(inc.duration_s)),
  h("td", null, incidentBadge(inc)),
  ...diagnosisCells(inc, data.sources)));
  grid.append(card("Letzte Störungen", null,
    table(["#", "Beginn", "Dauer", "Status", ...data.sources.map((s) => label(SOURCES, s))],
      incRows, data.has_incident_tables ? "Bisher keine Störungen." : "Noch keine Störungstabellen (einmal 'rootping run' starten)."),
    h("p.small", null, h("a", { href: link("stoerungen") }, "Alle Störungen →"))));
  root.append(grid);

  root.append(h("h2", { style: { margin: "18px 0 10px" } }, "Letzte Stunde"));
  if (!data.streams.length) {
    root.append(h("p.muted", null, "In der letzten Stunde wurde nichts gemessen. ",
      h("a", { href: link("verlauf", { since: "all", start: null, end: null }) }, "Ganzen Verlauf ansehen →")));
    return root;
  }
  const charts = seriesCharts(last, { only: ["internet", "gateway", "dns"], height: 170, compact: true, syncKey: "overview" });
  root.append(h("div.grid.two", null, charts));
  return root;
}
