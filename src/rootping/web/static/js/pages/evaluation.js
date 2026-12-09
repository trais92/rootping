// Seite "Evaluation": Regeln gegen KI-Agent.
//
// Beide Quellen schreiben in dieselbe Tabelle diagnoses (Spalte source). Die
// Seite zählt, welche Schicht jede Quelle wie oft nennt und wo sie sich einig
// sind. Solange es keine KI-Diagnosen gibt, steht dort 0; sobald der Agent
// schreibt, füllt sich die Seite ohne Änderung am Code.

import * as api from "../api.js";
import { card, h, table, tile } from "../dom.js";
import { LAYERS, SOURCES, label, layerBadge, share, time } from "../format.js";
import { link } from "../state.js";

export async function render() {
  const data = await api.compare(200);
  const root = h("div");
  root.append(h("div.page-head", null, h("div", null,
    h("h1", null, "Evaluation: rules vs. AI"),
    h("p.lead", null,
      "Rules and the AI agent diagnose the same incidents and write to the same table. ",
      "This page shows how often each source names each cause and how often both agree."))));

  const noAgent = !data.diagnosed.agent;
  if (noAgent) {
    root.append(h("div.banner.info", null,
      "No AI diagnoses yet. This page shows the rules until the agent has diagnosed incidents: \"rootping diagnose ID --agent\" for one incident, \"rootping lab agent\" for lab runs (needs an API key, free with Gemini)."));
  }

  root.append(h("div.tiles", null,
    tile("Incidents", String(data.incidents_total), null, link("incidents")),
    ...data.sources.map((s) => tile(`diagnosed: ${label(SOURCES, s)}`, String(data.diagnosed[s] ?? 0),
      share(data.diagnosed[s] ?? 0, data.incidents_total))),
    tile("Diagnosed by both", String(data.compared)),
    tile("Agreement", data.compared ? share(data.agreed, data.compared) : "–",
      data.compared ? `${data.agreed} of ${data.compared}` : "nothing to compare yet"),
  ));

  const max = Math.max(1, ...data.sources.flatMap((s) => Object.values(data.counts[s] || {})));
  const matrix = data.layers.map((layer) => h("tr", null,
    h("td", null, layerBadge(layer)),
    ...data.sources.map((s) => {
      const n = data.counts[s]?.[layer] ?? 0;
      return h("td", null, h("div.bar-cell", null,
        h("div.bar", { style: { width: `${Math.round((120 * n) / max)}px`, background: s === "agent" ? "var(--series-7)" : "var(--series-1)" } }),
        h("span.mono", null, String(n))));
    })));
  root.append(h("div.grid.two", null,
    card("Causes per source", "number of diagnoses per cause", table(["Cause", ...data.sources.map((s) => label(SOURCES, s))], matrix)),
    card("Lab evaluation", null,
      h("p.muted", null,
        "Accuracy per decision maker and scenario, confusion matrix and costs come with the fault lab and the evaluation. ",
        "They are based on incidents with a known cause; the tools behind this page deliberately do not reveal those causes."),
      h("p.small", null, "Meaning of the causes:"),
      h("ul.small", null, Object.entries(LAYERS).map(([key, text]) => h("li", null, h("code", null, key), ` – ${text}`)))),
  ));

  const rows = data.incidents.map((row) => h("tr.click", { onclick: () => { location.hash = link(`incident/${row.incident_id}`); } },
    h("td", null, `#${row.incident_id}`),
    h("td.nowrap", null, time(row.start_ts)),
    ...data.sources.map((s) => h("td", null, row.layers[s] ? layerBadge(row.layers[s]) : h("span.muted", null, "–"))),
    h("td", null, row.agree === null ? h("span.muted", null, "–")
      : row.agree ? h("span.badge.icon.ok", { title: "both name the same cause", "aria-label": "agree" }, "=")
        : h("span.badge.icon.warn", { title: "different causes", "aria-label": "disagree" }, "≠"))));
  root.append(card("Incidents compared", "newest first",
    table(["#", "Start", ...data.sources.map((s) => label(SOURCES, s)), "Agree"], rows, "No incidents so far.")));
  return root;
}
