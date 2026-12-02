// Seite "Messrunden": jede gespeicherte Runde einzeln, mit Filtern und Blättern.
// Hierhin führen die Klicks aus Übersicht und Störungen ("die Werte dahinter").

import * as api from "../api.js";
import { h } from "../dom.js";
import { PROBES, label, time } from "../format.js";
import { current, range, update } from "../state.js";
import { measurementTable } from "./measurement-table.js";

const SIZES = [50, 100, 250, 500];

export async function render() {
  const params = current().params;
  const probe = params.get("probe") || "";
  const target = params.get("target") || "";
  const anomalous = params.get("anomalous") === "1";
  const limit = Number(params.get("limit") || 100);
  const offset = Number(params.get("offset") || 0);
  const highlight = Number(params.get("highlight")) || null;

  const [data, overview] = await Promise.all([
    api.measurements({ ...range(params), probe, target, anomalous, limit, offset }),
    api.overview(24 * 60),
  ]);

  // Auswahl der Messreihen aus den letzten 24 h (plus die gewählte, falls älter).
  const streams = overview.streams.map((s) => [s.probe, s.target]);
  if (probe && target && !streams.some(([p, t]) => p === probe && t === target)) streams.push([probe, target]);

  const root = h("div");
  root.append(h("div.page-head", null, h("div", null,
    h("h1", null, "Messrunden"),
    h("p.lead", null,
      `${time(data.start)} bis ${time(data.end)}. Eine Zeile ist eine Runde: bei Ping 10 Echos (Mittel, Spitze, Verlust, Jitter), bei DNS eine Abfrage. `,
      "„Auffällig“ ist mit den aktuellen Schwellen berechnet."))));

  const streamValue = probe ? `${probe}|${target}` : "";
  root.append(h("div.filters", null,
    h("label", null, "Messreihe", h("select", {
      onchange: (e) => {
        const [p = "", t = ""] = e.target.value.split("|");
        update({ probe: p, target: t, offset: null });
      },
    },
    h("option", { value: "" }, "alle"),
    Object.keys(PROBES).map((p) => h("option", { value: `${p}|`, selected: streamValue === `${p}|` }, `${label(PROBES, p)} (alle Ziele)`)),
    streams.map(([p, t]) => h("option", { value: `${p}|${t}`, selected: streamValue === `${p}|${t}` }, `${label(PROBES, p)} · ${t}`)))),
    h("label", null, h("input", {
      type: "checkbox", checked: anomalous, onchange: (e) => update({ anomalous: e.target.checked, offset: null }),
    }), "nur auffällige"),
    h("label", null, "pro Seite", h("select", { onchange: (e) => update({ limit: e.target.value, offset: null }) },
      SIZES.map((n) => h("option", { value: n, selected: n === limit }, String(n))))),
    h("span.muted.small", null, `${data.total} passende Runden`),
  ));

  root.append(h("section.card", null, measurementTable(data.items, { highlight })));
  if (data.total > limit) {
    root.append(h("div.pager", null,
      h("button", { type: "button", disabled: offset === 0, onclick: () => update({ offset: Math.max(0, offset - limit) }) }, "← Neuere"),
      h("span", null, `${offset + 1}–${Math.min(offset + limit, data.total)} von ${data.total}`),
      h("button", { type: "button", disabled: offset + limit >= data.total, onclick: () => update({ offset: offset + limit }) }, "Ältere →")));
  }
  return root;
}
