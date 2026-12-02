// Seite "Incident #N": Eckdaten, Verlauf im Diagnose-Fenster, Diagnosen der
// Quellen nebeneinander (Regeln | KI-Agent) und die Runden dahinter.
//
// Belege einer Diagnose verweisen auf Runden (measurement_id); ein Klick
// springt zur Runde in der Tabelle unten und hebt sie hervor.

import * as api from "../api.js";
import { card, h, kv } from "../dom.js";
import {
  END_REASONS, EVENTS, LAYERS, RULES, SOURCES, STATES, clock, duration, incidentBadge, label, layerBadge,
  localizeTimes, num, stream, time, violationText,
} from "../format.js";
import { link, update } from "../state.js";
import { measurementTable } from "./measurement-table.js";
import { contextList } from "./overview.js";
import { seriesCharts } from "./series-charts.js";

const MAX_ROWS = 1000;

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
    ["start", inc.start_ts],
    ["detected", inc.trigger?.detected_ts],
    ["end", inc.end_ts],
  ].filter(([, ts]) => ts && Date.parse(ts) >= t0 && Date.parse(ts) <= t1);
  const markEls = () => marks.map(([name, ts]) => h("div.sl-mark", { style: { left: pos(ts) }, title: `${name} ${time(ts)}` }));
  const rows = [...lanes.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([, list]) => h("div.sl-row", null,
    h("div.sl-label", null, stream(list[0].probe, list[0].target)),
    h("div.sl-track", null, markEls(), list.map((m) => h(`a.sl-tick.${m.assessment}`, {
      href: "#",
      style: { left: pos(m.ts) },
      title: `${time(m.ts)} · ${(STATES[m.assessment] ?? STATES.unknown)[1].split(":")[0]}${m.violations.length ? `: ${m.violations.map(violationText).join(", ")}` : ""}`,
      onclick: (ev) => { ev.preventDefault(); update({ highlight: m.id, all: 1 }); },
    })))));
  const axis = h("div.sl-row.sl-axis", null, h("div.sl-label"), h("div.sl-track", null,
    h("span", { style: { left: "0" } }, time(detail.window_start)),
    h("span", { style: { right: "0" } }, time(detail.window_end))));
  const legend = marks.length
    ? h("p.small.muted", { style: { margin: "4px 0 0" } }, `Dashed: ${marks.map(([name, ts]) => `${name} ${clock(ts)}`).join(" · ")}`)
    : null;
  return h("div.swimlanes", null, rows, axis, legend);
}

/** Karte einer Diagnose; ohne Diagnose ein Platzhalter, der sagt, was fehlt. */
function diagnosisCard(source, diagnosis) {
  const title = label(SOURCES, source);
  if (!diagnosis) {
    const text = source === "agent"
      ? "No AI diagnosis yet. The AI agent is not connected yet; its diagnoses appear here automatically as soon as it writes to the diagnoses table (source agent)."
      : "No diagnosis from this source for this incident yet (e.g. because it has only just started).";
    return h("section.card.diagnosis.missing", null, h("h3", null, title), h("p.muted", null, text));
  }
  const d = diagnosis;
  const evidence = d.evidence.map((e) => h("li", null,
    localizeTimes(e.note),
    e.measurement_id ? [" ", h("a", {
      href: "#",
      onclick: (ev) => { ev.preventDefault(); update({ highlight: e.measurement_id, all: 1 }); },
    }, `round #${e.measurement_id}`)] : null));
  const meta = [`took ${num(d.duration_ms, 0)} ms`, `created ${time(d.created_ts)}`];
  if (d.model) meta.push(`model ${d.model}`);
  if (d.tokens_in !== null || d.tokens_out !== null) meta.push(`tokens ${d.tokens_in ?? "?"} → ${d.tokens_out ?? "?"}`);
  if (d.cost_usd !== null) meta.push(`cost ${num(d.cost_usd, 4)} $`);
  return h("section.card.diagnosis", null,
    h("div.card-head", null, h("h3", { style: { margin: 0 } }, title), layerBadge(d.layer),
      d.other_layers.length ? h("span.small.muted", null, `also: ${d.other_layers.map((l) => label(LAYERS, l)).join(", ")}`) : null),
    h("p.cause", null, d.cause),
    kv([
      ["Confidence", d.confidence === null ? "not given" : h("span", null,
        h("span.meter", null, h("div", { style: { width: `${Math.round(d.confidence * 100)}%` } })),
        `${num(d.confidence * 100, 0)} %`)],
      ["Recommendation", d.recommendation],
    ]),
    h("h3", { style: { marginTop: "12px" } }, "Evidence"),
    evidence.length ? h("ul.small", null, evidence) : h("p.muted.small", null, "none"),
    h("p.small.muted", { style: { marginBottom: 0 } }, meta.join(" · ")));
}

export async function render(ctx) {
  const id = ctx.route.id;
  const params = ctx.route.params;
  const detail = await api.incident(id);
  const inc = detail.incident;
  const windowRange = { start: detail.window_start, end: detail.window_end };
  const span = (Date.parse(detail.window_end) - Date.parse(detail.window_start)) / 1000;
  const onlyAnomalous = params.get("all") !== "1";
  const [chartData, rounds, all] = await Promise.all([
    api.series(windowRange, Math.min(2000, Math.max(50, Math.ceil(span / 10)))),
    api.measurements({ ...windowRange, anomalous: onlyAnomalous, limit: MAX_ROWS }),
    api.measurements({ ...windowRange, limit: MAX_ROWS }),
  ]);
  const highlight = Number(params.get("highlight")) || null;

  const root = h("div");
  root.append(h("p.small", null, h("a", { href: link("incidents") }, "← All incidents")));
  root.append(h("div.page-head", null,
    h("h1", null, `Incident #${inc.id}`), incidentBadge(inc)));

  const t = inc.trigger || {};
  root.append(h("div.grid.two", null,
    card("Key facts", null, kv([
      ["Start", time(inc.start_ts, { year: true })],
      ["End", inc.end_ts ? time(inc.end_ts, { year: true }) : "ongoing"],
      ["Duration", duration(inc.duration_s)],
      ["End reason", inc.end_reason ? label(END_REASONS, inc.end_reason) : "–"],
      ["Triggered by", t.probe ? stream(t.probe, t.target) : "–"],
      ["Rule", label(RULES, t.rule)],
      ["Detected", t.detected_ts ? time(t.detected_ts) : "–"],
      ["Triggering values", (t.violations || []).map(violationText).join(", ") || "–"],
      ["Diagnosis window", `${time(detail.window_start)} to ${time(detail.window_end)}`],
    ])),
    card("Device & network", null, contextList(detail.context),
      detail.events.length ? [h("h3", { style: { marginTop: "12px" } }, "Events in the window"),
        h("ul.small", null, detail.events.map((e) => h("li", null, `${time(e.ts)} ${label(EVENTS, e.type)}`)))] : null),
  ));

  root.append(h("h2", { style: { margin: "6px 0 10px" } }, "Diagnoses"));
  const sources = ["rules", "agent"];
  for (const d of inc.diagnoses) if (!sources.includes(d.source)) sources.push(d.source);
  root.append(h("div.diagnoses", null, sources.map((source) => {
    const found = inc.diagnoses.filter((d) => d.source === source);
    return diagnosisCard(source, found[found.length - 1]);
  })));

  root.append(card("Timeline", `one tick per round, red = anomalous${all.total > MAX_ROWS ? ` · newest ${MAX_ROWS} of ${all.total} rounds` : ""} · click shows the round`,
    all.items.length ? swimlanes(all.items, detail) : h("p.muted", null, "No rounds in the window.")));

  root.append(h("h2", { style: { margin: "6px 0 10px" } }, "Measurements in the diagnosis window"));
  root.append(h("div.grid.two", null,
    seriesCharts(chartData, { only: ["gateway", "internet", "loss", "dns", "failed"], height: 180, compact: true, syncKey: `incident-${id}` })));

  root.append(card("Rounds in the diagnosis window",
    `${rounds.total} ${onlyAnomalous ? "anomalous " : ""}rounds${rounds.total > MAX_ROWS ? `, newest ${MAX_ROWS} shown` : ""}`,
    h("div.filters", null, h("label", null,
      h("input", { type: "checkbox", checked: !onlyAnomalous, onchange: (e) => update({ all: e.target.checked ? 1 : null }) }),
      "also show clean rounds")),
    measurementTable(rounds.items, { highlight, empty: "No anomalous rounds in the window." })));

  if (highlight) {
    requestAnimationFrame(() => document.getElementById(`m${highlight}`)?.scrollIntoView({ block: "center" }));
  }
  return root;
}
