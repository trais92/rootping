// Zeitreihen-Diagramme mit uPlot (static/vendor, Lizenz MIT).
//
// Ein Diagramm zeigt immer genau eine Einheit (ms oder %), nie zwei y-Achsen.
// Dazu kommen drei Ebenen, die uPlot selbst nicht kennt und die hier über
// "hooks" gezeichnet werden:
//   - Störungen als rote Bänder (Beginn bis Ende),
//   - Ereignisse (Messlücke, Netzwechsel, Start/Stopp) als senkrechte Linien,
//   - Schwellen als gestrichelte waagrechte Linien mit Beschriftung.
// Ziehen mit der Maus wählt einen Zeitraum (onZoom), alle Diagramme einer
// Seite teilen sich das Fadenkreuz (gleicher syncKey).

import { num, time } from "./format.js";

/* global uPlot */


/** Liest eine CSS-Variable (uPlot braucht echte Farben, kein var(...)). */
export function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// Feste Farbe je Messreihe, solange die Seite offen ist: Farbe folgt der
// Messreihe, nicht ihrer Position im Diagramm.
const colorSlots = new Map();

/** Farbvariable einer Messreihe ("probe|target"), z. B. "--series-3". */
export function seriesVar(key) {
  if (!colorSlots.has(key)) colorSlots.set(key, (colorSlots.size % 8) + 1);
  return `--series-${colorSlots.get(key)}`;
}

/** Legt die Farb-Reihenfolge fest (einmal beim Start, sortiert nach Messreihe). */
export function seedColors(keys) {
  for (const key of keys) seriesVar(key);
}

/** Lücke, ab der eine Linie unterbrochen wird (Messdienst aus, Ruhezustand). */
function gapLimit(bucketSeconds) {
  return Math.max(3 * bucketSeconds, 95);
}

/**
 * Bringt mehrere Reihen mit eigenen Zeitachsen auf eine gemeinsame Achse.
 *
 * uPlot verbindet über `undefined` hinweg (Reihe hat dort einfach keinen
 * Punkt) und unterbricht bei `null` (echte Lücke). Echte Lücken werden hier
 * als `null` eingefügt, fehlende Abschnitte anderer Reihen bleiben `undefined`.
 *
 * @param {Array<{t: number[], v: (number|null)[]}>} lines
 * @param {number} bucketSeconds
 * @returns {Array<Array<number|null|undefined>>} [x, y1, y2, ...]
 */
export function align(lines, bucketSeconds) {
  const limit = gapLimit(bucketSeconds);
  const xs = new Set();
  const gaps = lines.map((line) => {
    const g = [];
    for (let i = 0; i < line.t.length; i++) {
      xs.add(line.t[i]);
      if (i > 0 && line.t[i] - line.t[i - 1] > limit) g.push(line.t[i - 1] + bucketSeconds);
    }
    g.forEach((x) => xs.add(x));
    return g;
  });
  const x = [...xs].sort((a, b) => a - b);
  const index = new Map(x.map((value, i) => [value, i]));
  const ys = lines.map((line, n) => {
    const y = new Array(x.length).fill(undefined);
    gaps[n].forEach((gx) => { y[index.get(gx)] = null; });
    line.t.forEach((t, i) => { y[index.get(t)] = line.v[i]; });
    return y;
  });
  return [x, ...ys];
}

function drawBands(u, bands) {
  if (!bands?.length) return;
  const { ctx, bbox } = u;
  const [xMin, xMax] = [u.scales.x.min, u.scales.x.max];
  ctx.save();
  for (const band of bands) {
    const start = Math.max(band.start, xMin);
    const end = Math.min(band.end ?? xMax, xMax);
    if (end < xMin || start > xMax) continue;
    const left = u.valToPos(start, "x", true);
    const right = Math.max(u.valToPos(end, "x", true), left + 2);
    ctx.fillStyle = cssVar("--band");
    ctx.fillRect(left, bbox.top, right - left, bbox.height);
    ctx.fillStyle = cssVar("--band-edge");
    ctx.fillRect(left, bbox.top, 2 * devicePixelRatio, bbox.height);
  }
  ctx.restore();
}

function drawEvents(u, events) {
  if (!events?.length) return;
  const { ctx, bbox } = u;
  ctx.save();
  ctx.strokeStyle = cssVar("--ink-3");
  ctx.fillStyle = cssVar("--ink-2");
  ctx.lineWidth = devicePixelRatio;
  ctx.setLineDash([3 * devicePixelRatio, 3 * devicePixelRatio]);
  ctx.font = `${11 * devicePixelRatio}px system-ui, sans-serif`;
  let lastLabel = -Infinity;
  for (const ev of events) {
    if (ev.t < u.scales.x.min || ev.t > u.scales.x.max) continue;
    const x = Math.round(u.valToPos(ev.t, "x", true));
    ctx.beginPath();
    ctx.moveTo(x, bbox.top);
    ctx.lineTo(x, bbox.top + bbox.height);
    ctx.stroke();
    // Beschriftung nur, wenn Platz ist (sonst überlagern sich die Texte).
    const width = ctx.measureText(ev.short).width + 8 * devicePixelRatio;
    if (x - lastLabel < width) continue;
    ctx.fillText(ev.short, x + 3 * devicePixelRatio, bbox.top + 11 * devicePixelRatio);
    lastLabel = x;
  }
  ctx.restore();
}

function drawThresholds(u, thresholds, unit) {
  if (!thresholds?.length) return;
  const { ctx, bbox } = u;
  ctx.save();
  ctx.lineWidth = devicePixelRatio;
  ctx.setLineDash([6 * devicePixelRatio, 4 * devicePixelRatio]);
  ctx.font = `${11 * devicePixelRatio}px system-ui, sans-serif`;
  ctx.textAlign = "right";
  for (const th of thresholds) {
    if (th.value > u.scales.y.max) continue;
    const y = Math.round(u.valToPos(th.value, "y", true));
    ctx.strokeStyle = cssVar("--bad");
    ctx.beginPath();
    ctx.moveTo(bbox.left, y);
    ctx.lineTo(bbox.left + bbox.width, y);
    ctx.stroke();
    ctx.fillStyle = cssVar("--ink-2");
    ctx.fillText(`${th.label} ${num(th.value)} ${unit}`, bbox.left + bbox.width - 4 * devicePixelRatio, y - 4 * devicePixelRatio);
  }
  ctx.restore();
}

const two = (n) => String(n).padStart(2, "0");

/**
 * Beschriftung der Zeitachse (24 h): Uhrzeit, bei Tageswechsel mit Datum ("02 Dec").
 * uPlot übergibt die Tick-Positionen (Unix-Sekunden) und den Abstand dazwischen.
 */
function timeTicks(u, splits, axisIdx, space, incr) {
  let lastDay = null;
  return splits.map((v) => {
    const d = new Date(v * 1000);
    const day = `${two(d.getDate())} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getMonth()]}`;
    const clock = incr < 60 ? `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`
      : `${two(d.getHours())}:${two(d.getMinutes())}`;
    const text = incr >= 86400 ? day : lastDay === day ? clock : `${clock}\n${day}`;
    lastDay = day;
    return text;
  });
}

/**
 * Zeichnet ein Zeitreihen-Diagramm.
 *
 * @param {HTMLElement} el  Behälter (bekommt die volle Breite).
 * @param {object} o
 * @param {Array<Array>} o.data  Ergebnis von align(): [x, y1, y2, ...].
 * @param {Array<{label: string, colorVar: string, bars?: boolean, dash?: number[]}>} o.series
 * @param {string} o.unit  "ms", "%" oder "" (Anzahl).
 * @param {Array<{start: number, end: number|null}>} [o.bands]  Störungen (Unix-Sekunden).
 * @param {Array<{t: number, short: string}>} [o.events]  Ereignisse.
 * @param {Array<{label: string, value: number}>} [o.thresholds]  Schwellen.
 * @param {[number, number]} [o.xRange]  Sichtbarer Zeitraum (Unix-Sekunden).
 * @param {number} [o.height]
 * @param {string} [o.syncKey]  Gemeinsames Fadenkreuz.
 * @param {(startMs: number, endMs: number) => void} [o.onZoom]
 * @returns {object} die uPlot-Instanz
 */
export function timeChart(el, o) {
  const unit = o.unit ?? "ms";
  const fmt = (v) => (v === null || v === undefined ? "–" : `${num(v)}${unit ? ` ${unit}` : ""}`);
  // Nur die niedrigste Schwelle erzwingt die Höhe der y-Achse; höhere werden
  // gezeichnet, wenn die Werte ohnehin so hoch reichen. Sonst würden kleine
  // Werte unter einer weit entfernten Schwelle plattgedrückt.
  const thresholdMin = Math.min(Infinity, ...(o.thresholds || []).map((t) => t.value));
  const thresholdTop = Number.isFinite(thresholdMin) ? thresholdMin : 0;
  const opts = {
    width: Math.max(300, el.clientWidth || 600),
    height: o.height ?? 220,
    cursor: {
      sync: o.syncKey ? { key: o.syncKey } : undefined,
      drag: { x: Boolean(o.onZoom), y: false, setScale: false },
    },
    scales: {
      x: { time: true, ...(o.xRange ? { range: () => o.xRange } : {}) },
      y: {
        range: (u, min, max) => {
          const top = Math.max(max ?? 0, thresholdTop);
          return [0, top > 0 ? top * 1.08 : 1];
        },
      },
    },
    axes: [
      {
        stroke: cssVar("--ink-2"),
        grid: { stroke: cssVar("--grid"), width: 1 },
        ticks: { stroke: cssVar("--axis"), width: 1 },
        values: timeTicks,
      },
      {
        stroke: cssVar("--ink-2"),
        grid: { stroke: cssVar("--grid"), width: 1 },
        ticks: { stroke: cssVar("--axis"), width: 1 },
        size: 62,
        // Anzahlen (ohne Einheit) nur in ganzen Schritten beschriften.
        incrs: unit ? undefined : [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000],
        values: (u, vals) => vals.map((v) => `${num(v)}${unit ? ` ${unit}` : ""}`),
      },
    ],
    series: [
      { label: "Time", value: (u, v) => (v ? time(new Date(v * 1000).toISOString()) : "–") },
      ...o.series.map((s) => {
        const color = cssVar(s.colorVar);
        return {
          label: s.label,
          stroke: color,
          width: s.bars ? 0 : 2,
          dash: s.dash,
          fill: s.bars ? color : undefined,
          paths: s.bars ? uPlot.paths.bars({ size: [0.8, 40] }) : undefined,
          spanGaps: false,
          points: { show: s.bars ? false : undefined, size: 5 },
          value: (u, v) => fmt(v),
        };
      }),
    ],
    hooks: {
      drawClear: [(u) => drawBands(u, o.bands)],
      draw: [(u) => { drawThresholds(u, o.thresholds, unit); drawEvents(u, o.events); }],
      setSelect: [(u) => {
        if (!o.onZoom || u.select.width < 8) return;
        const start = u.posToVal(u.select.left, "x");
        const end = u.posToVal(u.select.left + u.select.width, "x");
        u.setSelect({ width: 0, height: 0 }, false);
        o.onZoom(start * 1000, end * 1000);
      }],
    },
  };
  el.textContent = "";
  const chart = new uPlot(opts, o.data, el);
  // Breite mitziehen, wenn sich das Fenster ändert.
  const observer = new ResizeObserver(() => {
    if (!el.isConnected) { observer.disconnect(); chart.destroy(); return; }
    const width = Math.max(300, el.clientWidth);
    if (Math.abs(width - chart.width) > 4) chart.setSize({ width, height: chart.height });
  });
  observer.observe(el);
  return chart;
}

/** Kurzzeichen für Ereignisse im Diagramm. */
export const EVENT_SHORT = {
  gap: "gap",
  network_change: "network",
  service_start: "start",
  service_stop: "stop",
};

/** Wandelt Störungen und Ereignisse der API in Bänder und Marken (Unix-Sekunden). */
export function overlays(incidents, events) {
  return {
    bands: (incidents || []).map((i) => ({
      start: Date.parse(i.start_ts) / 1000,
      end: i.end_ts ? Date.parse(i.end_ts) / 1000 : null,
    })),
    events: (events || []).map((e) => ({ t: Date.parse(e.ts) / 1000, short: EVENT_SHORT[e.type] ?? e.type })),
  };
}
