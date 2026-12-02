// Seite "Auswertung": Regeln gegen KI-Agent.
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
    h("h1", null, "Auswertung: Regeln gegen KI"),
    h("p.lead", null,
      "Regeln und KI-Agent diagnostizieren dieselben Störungen und schreiben in dieselbe Tabelle. ",
      "Hier steht, welche Ursache jede Quelle wie oft nennt und wie oft beide übereinstimmen."))));

  const noAgent = !data.diagnosed.agent;
  if (noAgent) {
    root.append(h("div.banner.info", null,
      "Noch keine KI-Diagnosen. Bis der KI-Agent angebunden ist, zeigt diese Seite nur die Regeln; die Spalten für den Agenten füllen sich dann automatisch."));
  }

  root.append(h("div.tiles", null,
    tile("Störungen", String(data.incidents_total), null, link("stoerungen")),
    ...data.sources.map((s) => tile(`mit Diagnose: ${label(SOURCES, s)}`, String(data.diagnosed[s] ?? 0),
      share(data.diagnosed[s] ?? 0, data.incidents_total))),
    tile("Von beiden diagnostiziert", String(data.compared)),
    tile("Übereinstimmung", data.compared ? share(data.agreed, data.compared) : "–",
      data.compared ? `${data.agreed} von ${data.compared}` : "noch kein Vergleich möglich"),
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
    card("Ursachen je Quelle", "Anzahl Diagnosen je Schicht", table(["Schicht", ...data.sources.map((s) => label(SOURCES, s))], matrix)),
    card("Labor-Auswertung", null,
      h("p.muted", null,
        "Trefferquote je Entscheider und Szenario, Konfusionsmatrix und Kosten kommen mit dem Störungslabor und der Auswertung. ",
        "Grundlage sind Störungen mit bekannter Ursache; die Werkzeuge dieser Oberfläche geben diese Ursachen bewusst nicht heraus."),
      h("p.small", null, "Bedeutung der Schichten:"),
      h("ul.small", null, Object.entries(LAYERS).map(([key, text]) => h("li", null, h("code", null, key), ` – ${text}`)))),
  ));

  const rows = data.incidents.map((row) => h("tr.click", { onclick: () => { location.hash = link(`stoerung/${row.incident_id}`); } },
    h("td", null, `#${row.incident_id}`),
    h("td.nowrap", null, time(row.start_ts)),
    ...data.sources.map((s) => h("td", null, row.layers[s] ? layerBadge(row.layers[s]) : h("span.muted", null, "–"))),
    h("td", null, row.agree === null ? h("span.muted", null, "–")
      : row.agree ? h("span.badge.ok", null, "✓ einig") : h("span.badge.warn", null, "≠ uneinig"))));
  root.append(card("Störungen im Vergleich", "neueste zuerst",
    table(["#", "Beginn", ...data.sources.map((s) => label(SOURCES, s)), "Übereinstimmung"], rows, "Bisher keine Störungen.")));
  return root;
}
