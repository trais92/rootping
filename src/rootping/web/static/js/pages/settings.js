// Seite "Einstellungen": Schwellen und Regeln, mit denen bewertet wird (nur Anzeige).

import * as api from "../api.js";
import { card, h, kv, table } from "../dom.js";
import { PROBES, label, num } from "../format.js";

const METRIC_COLUMNS = [["latency_ms", "ø ms"], ["max_ms", "max ms"], ["loss_pct", "Verlust %"], ["jitter_ms", "Jitter ms"]];

/** Wert lesbar: Listen mit Komma, Wahrheitswerte als ja/nein. */
function show(value) {
  if (value === null || value === undefined) return "–";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "–";
  if (typeof value === "boolean") return value ? "ja" : "nein";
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
    h("h1", null, "Einstellungen"),
    h("p.lead", null,
      "So bewertet RootPing gerade. Ändern lassen sich die Werte in der Konfigurationsdatei (config.toml, siehe docs/konfiguration.md). ",
      "Nach einer Änderung 'rootping web' neu starten; die neuen Schwellen gelten dann auch für alle alten Messungen."))));

  const thresholds = Object.entries(s.thresholds).filter(([key]) => key !== "ignore_errors");
  root.append(card("Schwellen", "[thresholds] · eine Runde ist auffällig, wenn ein Wert größer ist als seine Schwelle",
    table(["Messart", ...METRIC_COLUMNS.map(([, text]) => ({ label: text, num: true }))],
      thresholds.map(([probe, values]) => h("tr", null,
        h("td", null, label(PROBES, probe), " ", h("code.muted", null, probe)),
        ...METRIC_COLUMNS.map(([key]) => h("td.num", null, show(values[key])))))),
    h("p.small.muted", null, "Fehlercodes, die nicht als Störung zählen (ignore_errors): ", show(s.thresholds.ignore_errors))));

  root.append(h("div.grid.two", null,
    card("Störungserkennung", "[incidents]", section(s.incidents)),
    card("Regel-Diagnose", "[rules]", section(s.rules)),
    ...Object.entries(s.probes).map(([probe, values]) => card(label(PROBES, probe), `[probes.${probe}]`, section(values))),
    card("Weboberfläche", "[web]", section(s.web)),
    card("Programm", null, kv([["Version", s.version], ["Datenbank", h("code", null, s.database)], ["Zugriff", "nur lesend"]])),
  ));
  return root;
}
