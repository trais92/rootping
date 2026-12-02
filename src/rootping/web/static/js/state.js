// Adresse (URL-Hash) als einziger Zustand der Oberfläche.
//
// Beispiel: #/verlauf?since=24h oder #/stoerung/12. Weil alles im Hash steht,
// funktionieren Zurück-Taste, Lesezeichen und Neuladen ohne Extra-Code.
// Der Zeitraum (since bzw. start/end) gilt für alle Seiten und bleibt beim
// Seitenwechsel erhalten.

export const RANGES = [
  ["15m", "15 min"],
  ["1h", "1 h"],
  ["6h", "6 h"],
  ["24h", "24 h"],
  ["7d", "7 T"],
  ["30d", "30 T"],
  ["all", "Alles"],
];

export const DEFAULT_RANGE = "24h";

/** Liest den aktuellen Hash: Seite, ID und Parameter. */
export function current() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [path, query = ""] = raw.split("?");
  const [page = "", id = null] = path.split("/");
  return { page: page || "uebersicht", id, params: new URLSearchParams(query) };
}

/** Zeitraum aus den Parametern: {since} oder {start, end}. */
export function range(params = current().params) {
  if (params.get("start")) {
    return { start: params.get("start"), end: params.get("end") || null };
  }
  return { since: params.get("since") || DEFAULT_RANGE };
}

/** Parameter, die beim Seitenwechsel mitgehen (nur der Zeitraum). */
function keepRange(params) {
  const kept = new URLSearchParams();
  for (const key of ["since", "start", "end"]) {
    if (params.get(key)) kept.set(key, params.get(key));
  }
  return kept;
}

/**
 * Baut einen Link innerhalb der Oberfläche; der Zeitraum bleibt erhalten.
 * @param {string} page  z. B. "messrunden" oder "stoerung/12"
 * @param {object} extra  zusätzliche Parameter (null entfernt einen Parameter)
 */
export function link(page, extra = {}) {
  const params = keepRange(current().params);
  for (const [key, value] of Object.entries(extra)) {
    if (value === null || value === undefined || value === false) params.delete(key);
    else params.set(key, value === true ? "1" : String(value));
  }
  const query = params.toString();
  return `#/${page}${query ? `?${query}` : ""}`;
}

/** Ändert Parameter der aktuellen Seite (z. B. Filter) und lädt sie neu. */
export function update(changes) {
  const { page, id, params } = current();
  for (const [key, value] of Object.entries(changes)) {
    if (value === null || value === undefined || value === false || value === "") params.delete(key);
    else params.set(key, value === true ? "1" : String(value));
  }
  const query = params.toString();
  location.hash = `#/${page}${id ? `/${id}` : ""}${query ? `?${query}` : ""}`;
}

/** Setzt einen festen Zeitraum (z. B. nach dem Vergrößern im Diagramm). */
export function setWindow(startMs, endMs) {
  update({
    since: null,
    start: new Date(startMs).toISOString(),
    end: new Date(endMs).toISOString(),
    offset: null,
  });
}

/** Setzt einen gleitenden Zeitraum ("24h", "all"). */
export function setSince(since) {
  update({ since, start: null, end: null, offset: null });
}
