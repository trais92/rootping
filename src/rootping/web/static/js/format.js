// Lesbare Texte und Zahlen: alle Bezeichnungen der Oberfläche (Englisch) an einer Stelle.
//
// Neue Messart, Schicht oder Quelle? Hier einen Eintrag ergänzen. Fehlt einer,
// erscheint der technische Name, nichts bricht.

import { h } from "./dom.js";

export const PROBES = {
  ping_gateway: "Ping router",
  ping_internet: "Ping internet",
  dns_lookup: "DNS",
};

export const LAYERS = {
  heimnetz: "Home network",
  provider: "Provider / line",
  ziel: "Single target",
  dns: "DNS",
  keine_stoerung: "No fault",
  unklar: "Unclear",
};

/** Feste Farbe je Schicht (aus der Reihenfolge der Messreihen-Farben). */
export const LAYER_COLORS = {
  heimnetz: "var(--series-2)",
  provider: "var(--series-7)",
  ziel: "var(--series-3)",
  dns: "var(--series-4)",
  keine_stoerung: "var(--ink-3)",
  unklar: "var(--series-5)",
};

export const SOURCES = {
  rules: "Rules",
  agent: "AI agent",
};

export const END_REASONS = {
  resolved: "cleared",
  gap: "measurement gap",
  network_change: "network change",
  service_stop: "service stopped",
};

export const RULES = {
  anhaltend: "persistently anomalous",
  gehaeuft: "frequently anomalous",
};

export const EVENTS = {
  gap: "Measurement gap",
  network_change: "Network change",
  service_start: "Service started",
  service_stop: "Service stopped",
};

export const METRICS = {
  latency_ms: "avg latency",
  max_ms: "peak (max)",
  loss_pct: "loss",
  jitter_ms: "jitter",
  error: "error",
};

export const label = (map, key) => map[key] ?? key ?? "–";

/** Zahl mit höchstens einer Nachkommastelle (12.0 → 12) oder "–". */
export function num(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return Number(value).toLocaleString("en-GB", { maximumFractionDigits: digits });
}

export const ms = (v) => (v === null || v === undefined ? "–" : `${num(v)} ms`);
export const pct = (v) => (v === null || v === undefined ? "–" : `${num(v)} %`);
export const share = (part, whole) => (whole ? `${num((100 * part) / whole)} %` : "–");

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const pad = (n) => String(n).padStart(2, "0");

/** Zeitpunkt in Ortszeit (24 h), z. B. "02 Dec 14:03:20"; mit Jahr: "02 Dec 2026 14:03". */
export function time(iso, { year = false, seconds = true } = {}) {
  if (!iso) return "–";
  const d = new Date(iso);
  const date = `${pad(d.getDate())} ${MONTHS[d.getMonth()]}${year ? ` ${d.getFullYear()}` : ""}`;
  const clock = `${pad(d.getHours())}:${pad(d.getMinutes())}${seconds ? `:${pad(d.getSeconds())}` : ""}`;
  return `${date} ${clock}`;
}

/** Nur die Uhrzeit in Ortszeit, z. B. "14:03:20". */
export function clock(iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

const ISO_IN_TEXT = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})/g;

/**
 * Ersetzt Zeitstempel im Text (Speicherformat, UTC) durch Ortszeit.
 * Beispiel: "um 2026-11-26T11:56:00.123Z: …" → "um 26 Nov 12:56:00: …".
 * Gedacht für Belege der Diagnosen, die als fertiger Text gespeichert sind.
 */
export function localizeTimes(text) {
  return String(text ?? "").replace(ISO_IN_TEXT, (iso) => time(iso))
    // Nur Uhrzeit in UTC ("09:56:10Z", "09:56 UTC"): als heutige Ortszeit zeigen.
    .replace(UTC_CLOCK_IN_TEXT, (_, hh, mm, ss) => {
      const d = new Date();
      d.setUTCHours(Number(hh), Number(mm), Number(ss ?? 0), 0);
      return ss === undefined ? clock(d.toISOString()).slice(0, 5) : clock(d.toISOString());
    });
}

const UTC_CLOCK_IN_TEXT = /\b(\d{2}):(\d{2})(?::(\d{2}))?(?:Z| ?UTC)\b/g;

/** Dauer lesbar, z. B. "45 s", "3 min 30 s", "2 h 05 min", "3 d 4 h". */
export function duration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${String(s % 60).padStart(2, "0")} s`;
  const hrs = Math.floor(m / 60);
  if (hrs < 48) return `${hrs} h ${String(m % 60).padStart(2, "0")} min`;
  return `${Math.floor(hrs / 24)} d ${hrs % 24} h`;
}

/** "8 s ago" relativ zu jetzt. */
export const ago = (iso) => (iso ? `${duration((Date.now() - new Date(iso)) / 1000)} ago` : "–");

/** Messreihe lesbar: "Ping internet · 1.1.1.1". */
export const stream = (probe, target) => `${label(PROBES, probe)} · ${target}`;

/** Zustände einer Runde: Symbol und Bedeutung (Tooltip, Legende). */
export const STATES = {
  clean: ["✓", "clean: all values within thresholds"],
  anomalous: ["▲", "anomalous: at least one threshold exceeded"],
  unknown: ["?", "unknown: not rated (e.g. blocked or probe error)"],
};

/**
 * Zustand einer Runde als Symbol (✓ ▲ ?) mit Farbe; die Bedeutung steht im
 * Tooltip und in der Legende (stateLegend), nie nur Farbe.
 */
export function assessmentBadge(assessment) {
  const [symbol, meaning] = STATES[assessment] ?? STATES.unknown;
  const kind = assessment === "clean" ? "ok" : assessment === "anomalous" ? "bad" : "neutral";
  return h(`span.badge.icon.${kind}`, { title: meaning, "aria-label": meaning.split(":")[0] }, symbol);
}

/** Kurze Legende der Symbole, z. B. unter einer Tabelle. */
export function stateLegend() {
  return h("p.legend.small.muted", null, Object.entries(STATES).map(([key, [, meaning]]) =>
    h("span", null, assessmentBadge(key), " ", meaning.split(":")[0])));
}

/** Schicht einer Diagnose als Abzeichen mit Farbmarke. */
export function layerBadge(layer) {
  if (!layer) return h("span.muted", null, "–");
  return h("span.badge.layer", { style: { "--layer-color": LAYER_COLORS[layer] ?? "var(--ink-3)" } },
    label(LAYERS, layer));
}

/** Status einer Störung: offen als rotes Symbol, beendet mit Endgrund. */
export function incidentBadge(incident) {
  if (incident.is_open) return h("span.badge.icon.bad", { title: "ongoing", "aria-label": "ongoing" }, "●");
  return h("span.muted", { title: "end reason" }, label(END_REASONS, incident.end_reason));
}

/** Auslöser einer Störung in einer Zeile. */
export function triggerText(trigger) {
  if (!trigger) return "–";
  return `${stream(trigger.probe, trigger.target)}, ${label(RULES, trigger.rule)}`;
}

/** Werte einer Messrunde kurz: "avg 14.2 ms · max 31 ms · loss 0 %". */
export function values(m) {
  const parts = [`avg ${ms(m.latency_ms)}`];
  if (m.max_ms !== null) parts.push(`max ${ms(m.max_ms)}`);
  if (m.loss_pct !== null) parts.push(`loss ${pct(m.loss_pct)}`);
  if (m.jitter_ms !== null) parts.push(`jitter ${ms(m.jitter_ms)}`);
  if (m.error) parts.push(`error ${m.error}`);
  return parts.join(" · ");
}

/** Gründe "loss 12×, error timeout 1×" aus einem Zähler. */
export function reasons(counter) {
  return Object.entries(counter || {})
    .map(([key, n]) => `${key.startsWith("error:") ? `error ${key.slice(6)}` : label(METRICS, key)} ${n}×`)
    .join(", ");
}

/** Verletzung ({metric, value, threshold}) lesbar: "loss 20 % > 0 %". */
export function violationText(v) {
  if (v.metric === "error") return `error ${v.value}`;
  const unit = v.metric === "loss_pct" ? "%" : "ms";
  const short = { latency_ms: "avg", max_ms: "max", loss_pct: "loss", jitter_ms: "jitter" }[v.metric] ?? v.metric;
  const limit = v.threshold === null || v.threshold === undefined ? "" : ` > ${num(v.threshold)} ${unit}`;
  return `${short} ${num(v.value)} ${unit}${limit}`;
}
