// Die Verlaufsdiagramme: welche Kennzahl in welchem Diagramm steht.
//
// Genutzt von "Verlauf", "Übersicht" und der Detailseite einer Störung.
// Ein neues Diagramm = ein neuer Eintrag in CHARTS.

import { align, overlays, seriesVar, timeChart } from "../charts.js";
import { h } from "../dom.js";
import { PROBES, label } from "../format.js";

const PING = ["ping_gateway", "ping_internet"];

/**
 * Diagramme in fester Reihenfolge.
 * - probes: welche Messreihen hineingehören
 * - lines: Kennzahl(en) aus /api/series je Messreihe; mehrere = gleiche Farbe, gestrichelt
 * - thresholds: [Probe, Kennzahl der Schwelle, Beschriftung]
 */
export const CHARTS = [
  {
    id: "gateway",
    title: "Router: Antwortzeit",
    note: "Linie = Mittel je Abschnitt, gestrichelt = höchste Einzel-Antwort. Im eigenen Netz sind schon 10 ms ungewöhnlich.",
    probes: ["ping_gateway"],
    lines: [["latency_avg", "ø"], ["max_ms", "Spitze"]],
    unit: "ms",
    thresholds: [["ping_gateway", "latency_ms", "Schwelle ø"], ["ping_gateway", "max_ms", "Schwelle Spitze"]],
  },
  {
    id: "internet",
    title: "Internet: mittlere Antwortzeit",
    note: "Je Ziel das Mittel der Runden im Abschnitt. Die Schwelle ist auf Online-Spiele ausgelegt.",
    probes: ["ping_internet"],
    lines: [["latency_avg", "ø"]],
    unit: "ms",
    thresholds: [["ping_internet", "latency_ms", "Schwelle ø"]],
  },
  {
    id: "spikes",
    title: "Spitzen: höchste Einzel-Antwortzeit",
    note: "Kurze Ausreißer, die im Mittel untergehen (Ruckler im Spiel).",
    probes: PING,
    lines: [["max_ms", "max"]],
    unit: "ms",
    thresholds: [["ping_internet", "max_ms", "Schwelle max"]],
  },
  {
    id: "loss",
    title: "Paketverlust",
    note: "Mittlerer Verlust je Abschnitt. Jeder Verlust über 0 % gilt als auffällig.",
    probes: PING,
    lines: [["loss_avg", "Verlust"]],
    unit: "%",
    thresholds: [],
  },
  {
    id: "jitter",
    title: "Jitter: Schwankung der Antwortzeit",
    note: "Mittlere Abweichung aufeinanderfolgender Antworten.",
    probes: PING,
    lines: [["jitter_avg", "Jitter"]],
    unit: "ms",
    thresholds: [["ping_internet", "jitter_ms", "Schwelle"]],
  },
  {
    id: "dns",
    title: "DNS: Antwortzeit je Server",
    note: "Eine Abfrage pro Runde und Server. Fehlgeschlagene Abfragen stehen im letzten Diagramm.",
    probes: ["dns_lookup"],
    lines: [["latency_avg", "ø"]],
    unit: "ms",
    thresholds: [["dns_lookup", "latency_ms", "Schwelle"]],
  },
  {
    id: "failed",
    title: "Fehlgeschlagene Runden",
    note: "Runden ohne Antwort oder mit Fehler (z. B. Timeout, SERVFAIL), je Abschnitt.",
    probes: ["ping_gateway", "ping_internet", "dns_lookup"],
    lines: [["failed", "Fehler"]],
    unit: "",
    bars: true,
    thresholds: [],
  },
];

/** Schwellen eines Diagramms aus /api/series (doppelte Werte nur einmal). */
function thresholdsFor(spec, thresholds) {
  const seen = new Set();
  const out = [];
  for (const [probe, metric, text] of spec.thresholds) {
    const value = thresholds?.[probe]?.[metric];
    if (value === null || value === undefined || seen.has(value)) continue;
    seen.add(value);
    out.push({ label: text, value });
  }
  return out;
}

/**
 * Baut die Diagramme für ein Ergebnis von /api/series.
 *
 * @param {object} data  Antwort von /api/series.
 * @param {object} options
 * @param {string[]} [options.only]  Nur diese Diagramm-IDs.
 * @param {number} [options.height]
 * @param {(a: number, b: number) => void} [options.onZoom]
 * @param {string} [options.syncKey]
 * @param {boolean} [options.compact]  Ohne Erklärtexte.
 * @returns {HTMLElement[]} je Diagramm eine Karte (leere Diagramme entfallen)
 */
export function seriesCharts(data, options = {}) {
  const { bands, events } = overlays(data.incidents, data.events);
  const xRange = [Date.parse(data.start) / 1000, Date.parse(data.end) / 1000];
  const cards = [];
  for (const spec of CHARTS) {
    if (options.only && !options.only.includes(spec.id)) continue;
    const streams = data.series.filter((s) => spec.probes.includes(s.probe));
    if (!streams.length) continue;
    const lines = [];
    const series = [];
    for (const s of streams) {
      const colorVar = seriesVar(`${s.probe}|${s.target}`);
      spec.lines.forEach(([key, text], i) => {
        lines.push({ t: s.t, v: s[key] });
        const name = `${label(PROBES, s.probe)} ${s.target}`;
        series.push({
          label: spec.lines.length > 1 ? `${name} (${text})` : name,
          colorVar,
          dash: i > 0 ? [5, 4] : undefined,
          bars: spec.bars,
        });
      });
    }
    const box = h("div.chart");
    const el = h("section.card", null,
      h("div.card-head", null, h("h2", null, spec.title)),
      box,
      !options.compact && h("div.chart-note", null, spec.note),
    );
    cards.push(el);
    // Erst zeichnen, wenn die Karte im Dokument ist (Breite bekannt).
    requestAnimationFrame(() => timeChart(box, {
      data: align(lines, data.bucket_seconds),
      series,
      unit: spec.unit,
      bands,
      events,
      thresholds: thresholdsFor(spec, data.thresholds),
      xRange,
      height: options.height,
      syncKey: options.syncKey,
      onZoom: options.onZoom,
    }));
  }
  return cards;
}
