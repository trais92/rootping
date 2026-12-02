// Lesbare Texte und Zahlen: alle deutschen Bezeichnungen an einer Stelle.
//
// Neue Messart, Schicht oder Quelle? Hier einen Eintrag ergänzen. Fehlt einer,
// erscheint der technische Name, nichts bricht.

import { h } from "./dom.js";

export const PROBES = {
  ping_gateway: "Ping Router",
  ping_internet: "Ping Internet",
  dns_lookup: "DNS",
};

export const LAYERS = {
  heimnetz: "Heimnetz",
  provider: "Provider / Anschluss",
  ziel: "Einzelnes Ziel",
  dns: "DNS",
  keine_stoerung: "Keine Störung",
  unklar: "Unklar",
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
  rules: "Regeln",
  agent: "KI-Agent",
};

export const END_REASONS = {
  resolved: "wieder unauffällig",
  gap: "Messlücke",
  network_change: "Netzwechsel",
  service_stop: "Messdienst beendet",
};

export const RULES = {
  anhaltend: "anhaltend auffällig",
  gehaeuft: "gehäuft auffällig",
};

export const EVENTS = {
  gap: "Messlücke",
  network_change: "Netzwechsel",
  service_start: "Messdienst gestartet",
  service_stop: "Messdienst beendet",
};

export const METRICS = {
  latency_ms: "ø Antwortzeit",
  max_ms: "Spitze (max)",
  loss_pct: "Verlust",
  jitter_ms: "Jitter",
  error: "Fehler",
};

export const label = (map, key) => map[key] ?? key ?? "–";

/** Zahl mit höchstens einer Nachkommastelle (12.0 → 12) oder "–". */
export function num(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return Number(value).toLocaleString("de-DE", { maximumFractionDigits: digits });
}

export const ms = (v) => (v === null || v === undefined ? "–" : `${num(v)} ms`);
export const pct = (v) => (v === null || v === undefined ? "–" : `${num(v)} %`);
export const share = (part, whole) => (whole ? `${num((100 * part) / whole)} %` : "–");

/** Zeitpunkt in Ortszeit, z. B. "02.12. 14:03:20"; mit Jahr: "02.12.2026 14:03". */
export function time(iso, { year = false, seconds = true } = {}) {
  if (!iso) return "–";
  const d = new Date(iso);
  const opts = { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" };
  if (seconds) opts.second = "2-digit";
  if (year) opts.year = "numeric";
  return d.toLocaleString("de-DE", opts).replace(",", "");
}

const ISO_IN_TEXT = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})/g;

/**
 * Ersetzt Zeitstempel im Text (Speicherformat, UTC) durch Ortszeit.
 * Beispiel: "um 2026-11-26T11:56:00.123Z: …" → "um 26.11. 12:56:00: …".
 * Gedacht für Belege der Diagnosen, die als fertiger Text gespeichert sind.
 */
export function localizeTimes(text) {
  return String(text ?? "").replace(ISO_IN_TEXT, (iso) => time(iso));
}

/** Dauer lesbar, z. B. "45 s", "3 min 30 s", "2 h 05 min", "3 T 4 h". */
export function duration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${String(s % 60).padStart(2, "0")} s`;
  const hrs = Math.floor(m / 60);
  if (hrs < 48) return `${hrs} h ${String(m % 60).padStart(2, "0")} min`;
  return `${Math.floor(hrs / 24)} T ${hrs % 24} h`;
}

/** "vor 8 s" relativ zu jetzt. */
export const ago = (iso) => (iso ? `vor ${duration((Date.now() - new Date(iso)) / 1000)}` : "–");

/** Messreihe lesbar: "Ping Internet · 1.1.1.1". */
export const stream = (probe, target) => `${label(PROBES, probe)} · ${target}`;

/** Zustand einer Runde als Abzeichen mit Symbol (nie nur Farbe). */
export function assessmentBadge(assessment) {
  if (assessment === "clean") return h("span.badge.ok", null, "✓ OK");
  if (assessment === "anomalous") return h("span.badge.bad", null, "▲ auffällig");
  return h("span.badge.neutral", null, "? unbekannt");
}

/** Schicht einer Diagnose als Abzeichen mit Farbmarke. */
export function layerBadge(layer) {
  if (!layer) return h("span.muted", null, "–");
  return h("span.badge.layer", { style: { "--layer-color": LAYER_COLORS[layer] ?? "var(--ink-3)" } },
    label(LAYERS, layer));
}

/** Status einer Störung als Abzeichen. */
export function incidentBadge(incident) {
  if (incident.is_open) return h("span.badge.bad", null, "● läuft");
  return h("span.badge.neutral", null, `■ ${label(END_REASONS, incident.end_reason)}`);
}

/** Auslöser einer Störung in einer Zeile. */
export function triggerText(trigger) {
  if (!trigger) return "–";
  return `${stream(trigger.probe, trigger.target)}, ${label(RULES, trigger.rule)}`;
}

/** Werte einer Messrunde kurz: "ø 14,2 ms · max 31 ms · Verlust 0 %". */
export function values(m) {
  const parts = [`ø ${ms(m.latency_ms)}`];
  if (m.max_ms !== null) parts.push(`max ${ms(m.max_ms)}`);
  if (m.loss_pct !== null) parts.push(`Verlust ${pct(m.loss_pct)}`);
  if (m.jitter_ms !== null) parts.push(`Jitter ${ms(m.jitter_ms)}`);
  if (m.error) parts.push(`Fehler ${m.error}`);
  return parts.join(" · ");
}

/** Gründe "Verlust 12×, Fehler timeout 1×" aus einem Zähler. */
export function reasons(counter) {
  return Object.entries(counter || {})
    .map(([key, n]) => `${key.startsWith("error:") ? `Fehler ${key.slice(6)}` : label(METRICS, key)} ${n}×`)
    .join(", ");
}

/** Gespeicherte Verletzung ({metric, value, threshold}) lesbar: "Verlust 20 % > 0 %". */
export function violationText(v) {
  if (v.metric === "error") return `Fehler ${v.value}`;
  const unit = v.metric === "loss_pct" ? "%" : "ms";
  const short = { latency_ms: "ø", max_ms: "max", loss_pct: "Verlust", jitter_ms: "Jitter" }[v.metric] ?? v.metric;
  const limit = v.threshold === null || v.threshold === undefined ? "" : ` > ${num(v.threshold)} ${unit}`;
  return `${short} ${num(v.value)} ${unit}${limit}`;
}
