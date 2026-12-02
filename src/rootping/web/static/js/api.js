// Zugriff auf die Schnittstelle /api/... des RootPing-Servers (nur GET).
//
// Jede Funktion entspricht einem Werkzeug in rootping.tools; die Felder der
// Antworten sind dort als Pydantic-Modelle beschrieben (tools/models.py).

/** Fehler der Schnittstelle mit der Meldung des Servers. */
export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

/**
 * Holt JSON von /api/<path>.
 * @param {string} path  z. B. "incidents"
 * @param {object} params  URL-Parameter; leere Werte entfallen.
 */
export async function get(path, params = {}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "" && value !== false) {
      query.set(key, value === true ? "1" : String(value));
    }
  }
  const url = `/api/${path}${query.toString() ? `?${query}` : ""}`;
  const response = await fetch(url, { headers: { Accept: "application/json" } });
  const data = await response.json().catch(() => ({ error: `response ${response.status}` }));
  if (!response.ok) throw new ApiError(response.status, data.error || `error ${response.status}`);
  return data;
}

export const overview = (lookback = 60) => get("overview", { lookback });
export const series = (range, points) => get("series", { ...range, points });
export const measurements = (params) => get("measurements", params);
export const incidents = (limit = 50, offset = 0) => get("incidents", { limit, offset });
export const incident = (id) => get(`incidents/${encodeURIComponent(id)}`);
export const contexts = () => get("contexts");
export const events = (range) => get("events", range);
export const compare = (recent = 100) => get("compare", { recent });
export const settings = () => get("settings");
export const stats = (range) => get("stats", range);
export const heatmap = (range, probes) => get("heatmap", { ...range, probes });
