// Seite "Rounds": jede gespeicherte Runde einzeln, mit Filtern und Blättern.
// Hierhin führen die Klicks aus Übersicht und Störungen ("die Werte dahinter").

import * as api from "../api.js";
import { h } from "../dom.js";
import { PROBES, label, time, violationText } from "../format.js";
import { current, range, update } from "../state.js";
import { measurementTable } from "./measurement-table.js";

const SIZES = [50, 100, 250, 500];
const CSV_MAX = 20000;
const CSV_COLUMNS = ["id", "ts", "probe", "target", "ok", "latency_ms", "max_ms", "loss_pct", "jitter_ms", "error", "context_id", "assessment", "violations"];

/** Ein CSV-Feld: Semikolon als Trenner, Komma als Dezimalzeichen (öffnet sich so direkt in Excel). */
function csvField(value) {
  if (value === null || value === undefined) return "";
  const text = typeof value === "number" ? String(Math.round(value * 1000) / 1000).replace(".", ",") : String(value);
  return /[;"\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

/**
 * Lädt alle Runden des aktuellen Filters (höchstens CSV_MAX, neueste zuerst) seitenweise
 * und bietet sie als CSV-Datei an. Zeiten bleiben im Speicherformat (UTC).
 */
async function downloadCsv(filter, button) {
  button.disabled = true;
  const rows = [CSV_COLUMNS.join(";")];
  try {
    for (let offset = 0; offset < CSV_MAX; offset += 1000) {
      const page = await api.measurements({ ...filter, limit: 1000, offset });
      for (const m of page.items) {
        rows.push(CSV_COLUMNS.map((c) => csvField(c === "violations" ? m.violations.map(violationText).join(", ") : m[c])).join(";"));
      }
      button.textContent = `loading … ${rows.length - 1}`;
      if (offset + 1000 >= page.total) break;
    }
    const blob = new Blob([`\ufeff${rows.join("\r\n")}\r\n`], { type: "text/csv;charset=utf-8" });
    const a = h("a", { href: URL.createObjectURL(blob), download: `rootping-rounds-${new Date().toISOString().slice(0, 19).replaceAll(":", "-")}.csv` });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } finally {
    button.disabled = false;
    button.textContent = "Download CSV";
  }
}

export async function render() {
  const params = current().params;
  const probe = params.get("probe") || "";
  const target = params.get("target") || "";
  const anomalous = params.get("anomalous") === "1";
  const limit = Number(params.get("limit") || 100);
  const offset = Number(params.get("offset") || 0);
  const highlight = Number(params.get("highlight")) || null;

  const filter = { ...range(params), probe, target, anomalous };
  const [data, overview] = await Promise.all([
    api.measurements({ ...filter, limit, offset }),
    api.overview(24 * 60),
  ]);

  // Auswahl der Messreihen aus den letzten 24 h (plus die gewählte, falls älter).
  const streams = overview.streams.map((s) => [s.probe, s.target]);
  if (probe && target && !streams.some(([p, t]) => p === probe && t === target)) streams.push([probe, target]);

  const root = h("div");
  root.append(h("div.page-head", null, h("div", null,
    h("h1", null, "Rounds"),
    h("p.lead", null,
      `${time(data.start)} to ${time(data.end)}. One row is one round: for ping 10 echoes (average, peak, loss, jitter), for DNS one query. `,
      "The state is computed with the current thresholds."))));

  const streamValue = probe ? `${probe}|${target}` : "";
  root.append(h("div.filters", null,
    h("label", null, "Stream", h("select", {
      onchange: (e) => {
        const [p = "", t = ""] = e.target.value.split("|");
        update({ probe: p, target: t, offset: null });
      },
    },
    h("option", { value: "" }, "all"),
    Object.keys(PROBES).map((p) => h("option", { value: `${p}|`, selected: streamValue === `${p}|` }, `${label(PROBES, p)} (all targets)`)),
    streams.map(([p, t]) => h("option", { value: `${p}|${t}`, selected: streamValue === `${p}|${t}` }, `${label(PROBES, p)} · ${t}`)))),
    h("label", null, h("input", {
      type: "checkbox", checked: anomalous, onchange: (e) => update({ anomalous: e.target.checked, offset: null }),
    }), "anomalous only"),
    h("label", null, "per page", h("select", { onchange: (e) => update({ limit: e.target.value, offset: null }) },
      SIZES.map((n) => h("option", { value: n, selected: n === limit }, String(n))))),
    h("span.muted.small", null, `${data.total} matching rounds`),
    h("button", {
      type: "button",
      title: `all matching rounds as a table (at most ${CSV_MAX}, times in UTC; semicolon-separated, decimal comma)`,
      disabled: !data.total,
      onclick: (e) => downloadCsv(filter, e.currentTarget),
    }, "Download CSV"),
  ));

  root.append(h("section.card", null, measurementTable(data.items, { highlight })));
  if (data.total > limit) {
    root.append(h("div.pager", null,
      h("button", { type: "button", disabled: offset === 0, onclick: () => update({ offset: Math.max(0, offset - limit) }) }, "← Newer"),
      h("span", null, `${offset + 1}–${Math.min(offset + limit, data.total)} of ${data.total}`),
      h("button", { type: "button", disabled: offset + limit >= data.total, onclick: () => update({ offset: offset + limit }) }, "Older →")));
  }
  return root;
}
