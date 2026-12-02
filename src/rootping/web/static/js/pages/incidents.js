// Seite "Störungen": alle Störungen mit Auslöser und Diagnosen je Quelle.
//
// Filter (Status, Schicht der Regel-Diagnose, Messart) wirken auf die geladene
// Seite; geblättert wird auf dem Server (limit/offset).

import * as api from "../api.js";
import { h, table } from "../dom.js";
import {
  LAYERS, PROBES, SOURCES, duration, incidentBadge, label, time, triggerText, violationText,
} from "../format.js";
import { current, link, update } from "../state.js";
import { diagnosisCells } from "./overview.js";

const PAGE = 100;

/** Ob die Quellen einer Störung dieselbe Schicht nennen ("✓", "✗" oder "–"). */
function agreement(incident) {
  const latest = {};
  for (const d of incident.diagnoses) latest[d.source] = d.layer;
  const layers = Object.values(latest);
  if (layers.length < 2) return h("span.muted", null, "–");
  return new Set(layers).size === 1
    ? h("span.badge.ok", null, "✓ einig")
    : h("span.badge.warn", null, "≠ uneinig");
}

export async function render() {
  const params = current().params;
  const offset = Number(params.get("offset") || 0);
  const [data, overview] = await Promise.all([api.incidents(PAGE, offset), api.overview(1)]);
  const sources = overview.sources;
  const status = params.get("status") || "";
  const layer = params.get("layer") || "";
  const probe = params.get("probe") || "";

  const items = data.items.filter((inc) => {
    if (status === "open" && !inc.is_open) return false;
    if (status === "closed" && inc.is_open) return false;
    if (probe && inc.trigger?.probe !== probe) return false;
    if (layer) {
      const rules = inc.diagnoses.filter((d) => d.source === "rules").pop();
      if (!rules || rules.layer !== layer) return false;
    }
    return true;
  });

  const select = (name, value, options) => h("select", {
    onchange: (e) => update({ [name]: e.target.value, offset: null }),
  }, options.map(([v, text]) => h("option", { value: v, selected: v === value }, text)));

  const root = h("div");
  root.append(h("div.page-head", null, h("div", null,
    h("h1", null, "Störungen"),
    h("p.lead", null,
      "Eine Störung beginnt, wenn eine Messreihe anhaltend oder gehäuft auffällig ist, und endet, wenn alle beteiligten Messreihen wieder sauber sind. ",
      "Jede Störung bekommt eine Diagnose von den Regeln; Diagnosen des KI-Agenten erscheinen in derselben Liste, sobald es sie gibt."))));

  root.append(h("div.filters", null,
    h("label", null, "Status", select("status", status, [["", "alle"], ["open", "läuft"], ["closed", "beendet"]])),
    h("label", null, "Schicht (Regeln)", select("layer", layer, [["", "alle"], ...Object.entries(LAYERS)])),
    h("label", null, "Auslöser", select("probe", probe, [["", "alle"], ...Object.entries(PROBES)])),
    h("span.muted.small", null, `${items.length} von ${data.items.length} auf dieser Seite · ${data.total} insgesamt, ${data.open} offen`),
  ));

  const rows = items.map((inc) => {
    const values = (inc.trigger?.violations || []).map(violationText).join(", ");
    return h("tr.click", { onclick: () => { location.hash = link(`stoerung/${inc.id}`); } },
      h("td", null, h("a", { href: link(`stoerung/${inc.id}`) }, `#${inc.id}`)),
      h("td.nowrap", null, time(inc.start_ts)),
      h("td.nowrap", null, inc.end_ts ? time(inc.end_ts) : "–"),
      h("td.num", null, duration(inc.duration_s)),
      h("td", null, incidentBadge(inc)),
      h("td", null, triggerText(inc.trigger), values && h("div.small.muted", null, values)),
      ...diagnosisCells(inc, sources),
      h("td", null, agreement(inc)));
  });

  root.append(h("section.card", null, table(
    ["#", "Beginn", "Ende", { label: "Dauer", num: true }, "Status", "Auslöser",
      ...sources.map((s) => label(SOURCES, s)), "Regeln = KI?"],
    rows, data.total ? "Keine Störung passt zu den Filtern." : "Bisher keine Störungen erkannt.")));

  if (data.total > PAGE) {
    root.append(h("div.pager", null,
      h("button", { type: "button", disabled: offset === 0, onclick: () => update({ offset: Math.max(0, offset - PAGE) }) }, "← Neuere"),
      h("span", null, `${offset + 1}–${Math.min(offset + PAGE, data.total)} von ${data.total}`),
      h("button", { type: "button", disabled: offset + PAGE >= data.total, onclick: () => update({ offset: offset + PAGE }) }, "Ältere →")));
  }
  return root;
}
