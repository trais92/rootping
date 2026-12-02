// Seite "Settings": Schwellen und Regeln, mit denen bewertet wird (nur Anzeige).

import * as api from "../api.js";
import { card, h, kv, table } from "../dom.js";
import { PROBES, label, num } from "../format.js";

const METRIC_COLUMNS = [["latency_ms", "avg ms"], ["max_ms", "max ms"], ["loss_pct", "loss %"], ["jitter_ms", "jitter ms"]];

/** Wert lesbar: Listen mit Komma, Wahrheitswerte als yes/no. */
function show(value) {
  if (value === null || value === undefined) return "–";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "–";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : num(value, 3);
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/** Abschnitt der Konfiguration als Schlüssel-Wert-Liste (Schlüssel wie in config.toml). */
function section(obj) {
  return kv(Object.entries(obj).map(([key, value]) => [h("code", null, key), show(value)]));
}

export async function render() {
  const s = await api.settings();
  const root = h("div");
  root.append(h("div.page-head", null, h("div", null,
    h("h1", null, "Settings"),
    h("p.lead", null,
      "This is how RootPing currently rates. Change the values in the configuration file (config.toml, see docs/konfiguration.md). ",
      "Restart 'rootping web' after a change; the new thresholds then also apply to all older rounds."))));

  const thresholds = Object.entries(s.thresholds).filter(([key]) => key !== "ignore_errors");
  root.append(card("Thresholds", "[thresholds] · a round is anomalous when a value exceeds its threshold",
    table(["Probe", ...METRIC_COLUMNS.map(([, text]) => ({ label: text, num: true }))],
      thresholds.map(([probe, values]) => h("tr", null,
        h("td", null, label(PROBES, probe), " ", h("code.muted", null, probe)),
        ...METRIC_COLUMNS.map(([key]) => h("td.num", null, show(values[key])))))),
    h("p.small.muted", null, "Error codes that do not count as a fault (ignore_errors): ", show(s.thresholds.ignore_errors))));

  root.append(h("div.grid.two", null,
    card("Incident detection", "[incidents]", section(s.incidents)),
    card("Rule diagnosis", "[rules]", section(s.rules)),
    ...Object.entries(s.probes).map(([probe, values]) => card(label(PROBES, probe), `[probes.${probe}]`, section(values))),
    card("Web UI", "[web]", section(s.web)),
    card("Program", null, kv([["Version", s.version], ["Database", h("code", null, s.database)], ["Access", "read-only"]])),
  ));
  return root;
}
