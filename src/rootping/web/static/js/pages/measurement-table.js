// Tabelle einzelner Messrunden (Seite "Messrunden" und Detail einer Störung).

import { h, table } from "../dom.js";
import { PROBES, assessmentBadge, label, ms, pct, time } from "../format.js";
import { link } from "../state.js";

/**
 * @param {object[]} items  Runden aus /api/measurements.
 * @param {object} [options]
 * @param {number|null} [options.highlight]  ID einer Runde, die hervorgehoben wird (Beleg).
 * @param {string} [options.empty]  Text für eine leere Tabelle.
 */
export function measurementTable(items, options = {}) {
  const rows = items.map((m) => {
    const why = m.violations.map((v) => v.text).join(", ");
    const classes = [m.assessment === "anomalous" ? "anomalous" : "", m.id === options.highlight ? "highlight" : ""]
      .filter(Boolean).join(" ");
    return h("tr", { id: `m${m.id}`, class: classes || null },
      h("td.nowrap.mono", null, time(m.ts)),
      h("td", null, label(PROBES, m.probe)),
      h("td.mono", null, m.target),
      h("td", null, assessmentBadge(m.assessment)),
      h("td.num", null, ms(m.latency_ms)),
      h("td.num", null, ms(m.max_ms)),
      h("td.num", null, pct(m.loss_pct)),
      h("td.num", null, ms(m.jitter_ms)),
      h("td.mono", null, m.error || ""),
      h("td", null, why ? h("span.why", null, why) : ""),
      h("td.num.mono", null, m.context_id === null ? "–" : h("a", { href: link("netz", { context: m.context_id }) }, `#${m.context_id}`)),
      h("td.num.mono.muted", null, m.id));
  });
  return table(
    ["Zeit", "Messart", "Ziel", "Zustand", { label: "ø", num: true }, { label: "max", num: true },
      { label: "Verlust", num: true }, { label: "Jitter", num: true }, "Fehler", "Warum auffällig",
      { label: "Netz", num: true }, { label: "Runde", num: true }],
    rows, options.empty || "Keine Runden in diesem Zeitraum.");
}
