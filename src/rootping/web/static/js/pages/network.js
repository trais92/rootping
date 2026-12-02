// Seite "Netz und Geräte": alle Netzwerk-Kontexte (Gerät, eigene IP, Router,
// VPN) und die Ereignisse im gewählten Zeitraum.

import * as api from "../api.js";
import { card, h, table } from "../dom.js";
import { EVENTS, label, num, time } from "../format.js";
import { current, link, range } from "../state.js";

/** Details eines Ereignisses kurz, z. B. "vorher #1 → jetzt #2" oder "Lücke 2 h". */
function eventDetails(e) {
  const d = e.details || {};
  const parts = [];
  for (const [key, value] of Object.entries(d)) {
    if (value === null || value === undefined || value === "") continue;
    parts.push(`${key}: ${typeof value === "object" ? JSON.stringify(value) : value}`);
  }
  return parts.join(", ");
}

export async function render() {
  const params = current().params;
  const selected = Number(params.get("context")) || null;
  const [contexts, events, overview] = await Promise.all([
    api.contexts(), api.events(range(params)), api.overview(1),
  ]);
  const currentId = overview.context?.id ?? null;

  const root = h("div");
  root.append(h("div.page-head", null, h("div", null,
    h("h1", null, "Netz und Geräte"),
    h("p.lead", null,
      "Jede Messung gehört zu einem Netzwerk-Kontext: Gerät, eigene IP, Heimrouter, Netzwerkkarte und VPN. ",
      "Ändert sich einer dieser Werte (anderes WLAN, VPN an/aus, neue IP), beginnt ein neuer Kontext und ein Netzwechsel wird gespeichert."))));

  const rows = contexts.map((c) => h("tr", { class: c.id === selected ? "highlight" : null, id: `c${c.id}` },
    h("td.mono", null, `#${c.id}`, c.id === currentId ? h("span.badge.ok", { style: { marginLeft: "6px" } }, "● aktuell") : null),
    h("td", null, c.host || h("span.muted", null, "unbekannt")),
    h("td.mono", null, c.local_ip || "–"),
    h("td.mono", null, c.gateway),
    h("td", null, c.interface),
    h("td", null, c.vpn || h("span.muted", null, "keins")),
    h("td.nowrap", null, time(c.first_ts || c.first_seen, { year: true, seconds: false })),
    h("td.nowrap", null, time(c.last_ts, { year: true, seconds: false })),
    h("td.num", null, num(c.measurements, 0))));
  root.append(card("Netzwerk-Kontexte", "zuletzt genutzte zuerst",
    table(["Kontext", "Gerät", "Eigene IP", "Router", "Netzwerkkarte", "VPN", "Erste Messung", "Letzte Messung",
      { label: "Messungen", num: true }], rows, "Noch keine Kontexte gespeichert.")));

  const evRows = events.slice().reverse().map((e) => h("tr", null,
    h("td.nowrap.mono", null, time(e.ts)),
    h("td", null, label(EVENTS, e.type)),
    h("td.mono", null, e.context_id === null ? "–" : h("a", { href: link("netz", { context: e.context_id }) }, `#${e.context_id}`)),
    h("td.small", null, eventDetails(e))));
  root.append(card("Ereignisse", "im gewählten Zeitraum, neueste zuerst",
    table(["Zeit", "Ereignis", "Kontext", "Details"], evRows, "Keine Ereignisse in diesem Zeitraum.")));

  if (selected) requestAnimationFrame(() => document.getElementById(`c${selected}`)?.scrollIntoView({ block: "center" }));
  return root;
}
