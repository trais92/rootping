// Seite "Störung #N": Eckdaten, Verlauf im Diagnose-Fenster, Diagnosen der
// Quellen nebeneinander (Regeln | KI-Agent) und die Runden dahinter.
//
// Belege einer Diagnose verweisen auf Runden (measurement_id); ein Klick
// springt zur Runde in der Tabelle unten und hebt sie hervor.

import * as api from "../api.js";
import { card, h, kv } from "../dom.js";
import {
  END_REASONS, EVENTS, LAYERS, RULES, SOURCES, duration, incidentBadge, label, layerBadge,
  localizeTimes, num, stream, time, violationText,
} from "../format.js";
import { link, update } from "../state.js";
import { measurementTable } from "./measurement-table.js";
import { contextList } from "./overview.js";
import { seriesCharts } from "./series-charts.js";

const MAX_ROWS = 1000;
const STATES = { clean: "sauber", anomalous: "auffällig", unknown: "unbekannt" };

/**
 * Zeitleiste des Diagnose-Fensters: eine Spur je Messreihe, jede Runde als Strich
 * an ihrer Zeitposition (rot = auffällig). Senkrechte Marken zeigen Beginn,
 * Erkennung und Ende der Störung. So sieht man auf einen Blick, welche Messreihe
 * zuerst kippte und ob Router und Internet gemeinsam betroffen waren.
 * Klick auf einen Strich springt zur Runde in der Tabelle.
 */
function swimlanes(items, detail) {
  const t0 = Date.parse(detail.window_start);
  const t1 = Date.parse(detail.window_end);
  const pos = (iso) => `${Math.min(100, Math.max(0, ((Date.parse(iso) - t0) / Math.max(1, t1 - t0)) * 100))}%`;
  const lanes = new Map();
  for (const m of items) {
    const key = `${m.probe}|${m.target}`;
    if (!lanes.has(key)) lanes.set(key, []);
    lanes.get(key).push(m);
  }
  const inc = detail.incident;
  const marks = [
    ["Beginn", inc.start_ts],
    ["erkannt", inc.trigger?.detected_ts],
    ["Ende", inc.end_ts],
  ].filter(([, ts]) => ts && Date.parse(ts) >= t0 && Date.parse(ts) <= t1);
  const markEls = () => marks.map(([name, ts]) => h("div.sl-mark", { style: { left: pos(ts) }, title: `${name} ${time(ts)}` }));
  const rows = [...lanes.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([, list]) => h("div.sl-row", null,
    h("div.sl-label", null, stream(list[0].probe, list[0].target)),
    h("div.sl-track", null, markEls(), list.map((m) => h(`a.sl-tick.${m.assessment}`, {
      href: "#",
      style: { left: pos(m.ts) },
      title: `${time(m.ts)} · ${STATES[m.assessment] || m.assessment}${m.violations.length ? `: ${m.violations.map((v) => v.text).join(", ")}` : ""}`,
      onclick: (ev) => { ev.preventDefault(); update({ highlight: m.id, alle: 1 }); },
    })))));
  const axis = h("div.sl-row.sl-axis", null, h("div.sl-label"), h("div.sl-track", null,
    h("span", { style: { left: "0" } }, time(detail.window_start)),
    h("span", { style: { right: "0" } }, time(detail.window_end))));
  const legend = marks.length
    ? h("p.small.muted", { style: { margin: "4px 0 0" } }, `Gestrichelt: ${marks.map(([name, ts]) => `${name} ${time(ts).split(" ")[1]}`).join(" · ")}`)
    : null;
  return h("div.swimlanes", null, rows, axis, legend);
}

/** Karte einer Diagnose; ohne Diagnose ein Platzhalter, der sagt, was fehlt. */
function diagnosisCard(source, diagnosis) {
  const title = label(SOURCES, source);
  if (!diagnosis) {
    const text = source === "agent"
      ? "Noch keine KI-Diagnose. Der KI-Agent ist noch nicht angebunden; seine Diagnosen erscheinen hier automatisch, sobald er in die Tabelle diagnoses schreibt (Quelle agent)."
      : "Zu dieser Störung gibt es noch keine Diagnose dieser Quelle (z. B. weil die Störung gerade erst begonnen hat).";
    return h("section.card.diagnosis.missing", null, h("h3", null, title), h("p.muted", null, text));
  }
  const d = diagnosis;
  const evidence = d.evidence.map((e) => h("li", null,
    localizeTimes(e.note),
    e.measurement_id ? [" ", h("a", {
      href: "#",
      onclick: (ev) => { ev.preventDefault(); update({ highlight: e.measurement_id, alle: 1 }); },
    }, `Runde #${e.measurement_id}`)] : null));
  const meta = [`Dauer ${num(d.duration_ms, 0)} ms`, `erstellt ${time(d.created_ts)}`];
  if (d.model) meta.push(`Modell ${d.model}`);
  if (d.tokens_in !== null || d.tokens_out !== null) meta.push(`Tokens ${d.tokens_in ?? "?"} → ${d.tokens_out ?? "?"}`);
  if (d.cost_usd !== null) meta.push(`Kosten ${num(d.cost_usd, 4)} $`);
  return h("section.card.diagnosis", null,
    h("div.card-head", null, h("h3", { style: { margin: 0 } }, title), layerBadge(d.layer),
      d.other_layers.length ? h("span.small.muted", null, `auch: ${d.other_layers.map((l) => label(LAYERS, l)).join(", ")}`) : null),
    h("p.cause", null, d.cause),
    kv([
      ["Sicherheit", d.confidence === null ? "keine Angabe" : h("span", null,
        h("span.meter", null, h("div", { style: { width: `${Math.round(d.confidence * 100)}%` } })),
        `${num(d.confidence * 100, 0)} %`)],
      ["Empfehlung", d.recommendation],
    ]),
    h("h3", { style: { marginTop: "12px" } }, "Belege"),
    evidence.length ? h("ul.small", null, evidence) : h("p.muted.small", null, "keine"),
    h("p.small.muted", { style: { marginBottom: 0 } }, meta.join(" · ")));
}

export async function render(ctx) {
  const id = ctx.route.id;
  const params = ctx.route.params;
  const detail = await api.incident(id);
  const inc = detail.incident;
  const windowRange = { start: detail.window_start, end: detail.window_end };
  const span = (Date.parse(detail.window_end) - Date.parse(detail.window_start)) / 1000;
  const onlyAnomalous = params.get("alle") !== "1";
  const [chartData, rounds, all] = await Promise.all([
    api.series(windowRange, Math.min(2000, Math.max(50, Math.ceil(span / 10)))),
    api.measurements({ ...windowRange, anomalous: onlyAnomalous, limit: MAX_ROWS }),
    api.measurements({ ...windowRange, limit: MAX_ROWS }),
  ]);
  const highlight = Number(params.get("highlight")) || null;

  const root = h("div");
  root.append(h("p.small", null, h("a", { href: link("stoerungen") }, "← Alle Störungen")));
  root.append(h("div.page-head", null,
    h("h1", null, `Störung #${inc.id}`), incidentBadge(inc)));

  const t = inc.trigger || {};
  root.append(h("div.grid.two", null,
    card("Eckdaten", null, kv([
      ["Beginn", time(inc.start_ts, { year: true })],
      ["Ende", inc.end_ts ? time(inc.end_ts, { year: true }) : "läuft noch"],
      ["Dauer", duration(inc.duration_s)],
      ["Endgrund", inc.end_reason ? label(END_REASONS, inc.end_reason) : "–"],
      ["Ausgelöst durch", t.probe ? stream(t.probe, t.target) : "–"],
      ["Regel", label(RULES, t.rule)],
      ["Erkannt", t.detected_ts ? time(t.detected_ts) : "–"],
      ["Auslösende Werte", (t.violations || []).map(violationText).join(", ") || "–"],
      ["Diagnose-Fenster", `${time(detail.window_start)} bis ${time(detail.window_end)}`],
    ])),
    card("Gerät und Netz", null, contextList(detail.context),
      detail.events.length ? [h("h3", { style: { marginTop: "12px" } }, "Ereignisse im Fenster"),
        h("ul.small", null, detail.events.map((e) => h("li", null, `${time(e.ts)} ${label(EVENTS, e.type)}`)))] : null),
  ));

  root.append(h("h2", { style: { margin: "6px 0 10px" } }, "Diagnosen"));
  const sources = ["rules", "agent"];
  for (const d of inc.diagnoses) if (!sources.includes(d.source)) sources.push(d.source);
  root.append(h("div.diagnoses", null, sources.map((source) => {
    const found = inc.diagnoses.filter((d) => d.source === source);
    return diagnosisCard(source, found[found.length - 1]);
  })));

  root.append(card("Zeitleiste", `jede Runde ein Strich, rot = auffällig${all.total > MAX_ROWS ? ` · die neuesten ${MAX_ROWS} von ${all.total} Runden` : ""} · Klick zeigt die Runde`,
    all.items.length ? swimlanes(all.items, detail) : h("p.muted", null, "Keine Runden im Fenster.")));

  root.append(h("h2", { style: { margin: "6px 0 10px" } }, "Messwerte im Diagnose-Fenster"));
  root.append(h("div.grid.two", null,
    seriesCharts(chartData, { only: ["gateway", "internet", "loss", "dns", "failed"], height: 180, compact: true, syncKey: `incident-${id}` })));

  root.append(card("Runden im Diagnose-Fenster",
    `${rounds.total} ${onlyAnomalous ? "auffällige " : ""}Runden${rounds.total > MAX_ROWS ? `, die neuesten ${MAX_ROWS} gezeigt` : ""}`,
    h("div.filters", null, h("label", null,
      h("input", { type: "checkbox", checked: !onlyAnomalous, onchange: (e) => update({ alle: e.target.checked ? 1 : null }) }),
      "auch unauffällige Runden zeigen")),
    measurementTable(rounds.items, { highlight, empty: "Keine auffälligen Runden im Fenster." })));

  if (highlight) {
    requestAnimationFrame(() => document.getElementById(`m${highlight}`)?.scrollIntoView({ block: "center" }));
  }
  return root;
}
