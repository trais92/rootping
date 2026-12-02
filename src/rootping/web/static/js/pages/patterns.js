// Seite "Kennzahlen": Wie gut war die Leitung, und wann hakt es?
//
// Oben Perzentile und Lag-Spitzen je Messreihe (für Online-Spiele zählen p95,
// p99 und Spitzen mehr als der Mittelwert), darunter eine Heatmap nach
// Wochentag und Uhrzeit. Längere Zeiträume als 31 Tage werden gekürzt.

import * as api from "../api.js";
import { card, h, table, tile } from "../dom.js";
import { PROBES, label, ms, num, pct, share, time } from "../format.js";
import { current, link, range, update } from "../state.js";

const DAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];

/** Hintergrund einer Heatmap-Zelle: ein Farbton, hell (wenig) bis kräftig (viel auffällig). */
function cellColor(ratio) {
  // Wurzel: kleine Anteile (1–5 %) sollen schon sichtbar sein.
  const strength = Math.round(12 + 88 * Math.sqrt(Math.min(1, ratio)));
  return `color-mix(in oklab, var(--bad) ${strength}%, var(--surface))`;
}

/** Heatmap Wochentag × Stunde als Raster; Zellen ohne Messung bleiben leer. */
function heatmap(data) {
  const grid = h("div.heatmap", { role: "table", "aria-label": "Auffällige Runden nach Wochentag und Stunde" });
  grid.append(h("div.hm-corner"), ...Array.from({ length: 24 }, (_, hour) => h("div.hm-hour", null, hour % 3 === 0 ? String(hour) : "")));
  const totalsRounds = new Array(24).fill(0);
  const totalsBad = new Array(24).fill(0);
  data.rounds.forEach((row, day) => {
    grid.append(h("div.hm-day", null, DAYS[day]));
    row.forEach((n, hour) => {
      const bad = data.anomalous[day][hour];
      totalsRounds[hour] += n;
      totalsBad[hour] += bad;
      grid.append(cell(n, bad, `${DAYS[day]} ${hour}–${hour + 1} Uhr`));
    });
  });
  grid.append(h("div.hm-day", { title: "alle Tage zusammen" }, "Σ"));
  totalsRounds.forEach((n, hour) => grid.append(cell(n, totalsBad[hour], `alle Tage, ${hour}–${hour + 1} Uhr`, true)));
  return grid;
}

function cell(rounds, bad, where, total = false) {
  if (!rounds) return h(`div.hm-cell.none${total ? ".total" : ""}`, { title: `${where}: keine Messung` });
  const ratio = bad / rounds;
  return h(`div.hm-cell${total ? ".total" : ""}`, {
    title: `${where}: ${bad} von ${rounds} Runden auffällig (${share(bad, rounds)})`,
    style: { background: bad ? cellColor(ratio) : "var(--ok-soft)" },
  }, ratio >= 0.1 ? String(Math.round(ratio * 100)) : "");
}

function legend() {
  const steps = [0, 0.01, 0.05, 0.2, 0.5, 1];
  return h("div.hm-legend", null,
    h("span.muted.small", null, "Anteil auffälliger Runden:"),
    h("span.hm-swatch", { style: { background: "var(--ok-soft)" } }), h("span.small", null, "0 %"),
    steps.slice(1).map((s) => [h("span.hm-swatch", { style: { background: cellColor(s) } }), h("span.small", null, `${num(s * 100, 0)} %`)]),
    h("span.hm-swatch.none"), h("span.small", null, "nicht gemessen"));
}

/** Link in den Verlauf: 10 Minuten um einen Zeitpunkt. */
function aroundLink(iso) {
  const t = Date.parse(iso);
  return link("verlauf", { since: null, start: new Date(t - 5 * 60000).toISOString(), end: new Date(t + 5 * 60000).toISOString() });
}

export async function render() {
  const params = current().params;
  const probeFilter = params.get("probes") || "ping_internet";
  const r = range(params);
  const [stats, map] = await Promise.all([api.stats(r), api.heatmap(r, probeFilter)]);

  const root = h("div");
  root.append(h("div.page-head", null, h("div", null,
    h("h1", null, "Kennzahlen und Muster"),
    h("p.lead", null,
      `${time(stats.start)} bis ${time(stats.end)}. `,
      "Der Mittelwert verrät wenig über Ruckler. Aussagekräftiger sind p95 und p99 (der Wert, den 5 % bzw. 1 % der Runden überschreiten) und die Lag-Spitzen: Runden, in denen mindestens eine Antwort über der Spitzen-Schwelle lag."))));
  if (stats.clipped) {
    root.append(h("div.banner.info", null, "Der Zeitraum ist länger als 31 Tage; Kennzahlen und Heatmap zeigen die letzten 31 Tage."));
  }
  if (!stats.streams.length) {
    root.append(h("div.banner.info", null, "In diesem Zeitraum gibt es keine Messungen."));
    return root;
  }

  const hours = Math.max(1 / 60, (Date.parse(stats.end) - Date.parse(stats.start)) / 3600000);
  const internet = stats.streams.filter((s) => s.probe === "ping_internet");
  const tiles = internet.map((s) => tile(
    `Spieltauglich · ${s.target}`,
    s.clean_share === null ? "–" : `${num(s.clean_share * 100)} %`,
    `der Zeit ohne Schwellen-Überschreitung · p95 ${ms(s.latency_p95)}`,
    link("messrunden", { probe: s.probe, target: s.target, anomalous: 1 }),
  ));
  const spikes = internet.reduce((n, s) => n + s.spikes, 0);
  tiles.push(tile("Lag-Spitzen (Internet)", num(spikes, 0), `≈ ${num(spikes / hours)} pro Stunde`, link("verlauf")));
  root.append(h("div.tiles", null, tiles));

  const rows = stats.streams.map((s) => {
    const rated = s.rounds - s.unknown;
    return h("tr.click", { onclick: () => { location.hash = link("messrunden", { probe: s.probe, target: s.target }); } },
      h("td", null, label(PROBES, s.probe), " ", h("span.mono.muted", null, s.target)),
      h("td.num", null, num(s.rounds, 0)),
      h("td.num", null, s.clean_share === null ? "–" : `${num(s.clean_share * 100)} %`),
      h("td.num", null, ms(s.latency_p50)),
      h("td.num", null, ms(s.latency_p95)),
      h("td.num", null, ms(s.latency_p99)),
      h("td.num", null, ms(s.peak_p95)),
      h("td.num", null, s.peak_max === null ? "–" : h("a", {
        href: aroundLink(s.peak_ts), title: `am ${time(s.peak_ts)}, Klick zeigt den Verlauf drumherum`,
        onclick: (e) => e.stopPropagation(),
      }, ms(s.peak_max))),
      h("td.num", null, s.peak_p95 === null ? "–" : `${num(s.spikes, 0)} (${num(s.spikes / hours)}/h)`),
      h("td.num", null, s.loss_avg === null ? "–" : `${num(s.loss_rounds, 0)} · ø ${pct(s.loss_avg)}`),
      h("td.num", null, ms(s.jitter_p95)),
      h("td.num", null, `${num(s.failed, 0)}`),
      h("td.num", null, share(s.anomalous, rated)));
  });
  const th = (text, title) => ({ label: h("span", { title }, text), num: true });
  root.append(card("Kennzahlen je Messreihe", "Klick zeigt die Runden · Werte der Runden (Ping: Zusammenfassung von 10 Echos)",
    table(["Messreihe", th("Runden", "Anzahl Runden im Zeitraum"),
      th("sauber", "Anteil der Runden ohne Schwellen-Überschreitung"),
      th("p50", "typische mittlere Antwortzeit einer Runde (Median)"),
      th("p95", "95 % der Runden waren schneller"),
      th("p99", "99 % der Runden waren schneller"),
      th("Spitze p95", "95. Perzentil der langsamsten Einzel-Antwort je Runde"),
      th("Spitze max", "langsamste Einzel-Antwort im Zeitraum"),
      th("Lag-Spitzen", "Runden mit einer Einzel-Antwort über der Schwelle max_ms"),
      th("Verlust", "Runden mit Verlust · mittlerer Verlust"),
      th("Jitter p95", "95. Perzentil der Schwankung"),
      th("Fehler", "Runden ohne Antwort oder mit Fehler"),
      th("auffällig", "Anteil auffälliger Runden")], rows)));

  const choices = [
    ["ping_internet", "Ping Internet"],
    ["ping_gateway", "Ping Router"],
    ["dns_lookup", "DNS"],
    ["ping_gateway,ping_internet,dns_lookup", "alle Messarten"],
  ];
  const offset = map.utc_offset_minutes;
  root.append(card("Wann hakt es?", `auffällige Runden nach Wochentag und Stunde, Ortszeit (UTC${offset >= 0 ? "+" : "−"}${num(Math.abs(offset) / 60)})`,
    h("div.filters", null, h("label", null, "Messart",
      h("select", { onchange: (e) => update({ probes: e.target.value }) },
        choices.map(([v, text]) => h("option", { value: v, selected: v === probeFilter }, text)))),
    h("span.small.muted", null, "Zahl in der Zelle = Anteil auffällig in %, ab 10 %. Zeiger auf eine Zelle zeigt die Details.")),
    heatmap(map), legend(),
    h("p.small.muted", null,
      "Muster deuten auf Ursachen: abends gehäuft spricht für Auslastung beim Provider, tagsüber an Werktagen eher für Störquellen im Haus (z. B. WLAN-Nachbarn, Mikrowelle), immer zur selben Minute für geplante Aufgaben (Backups, Updates).")));
  return root;
}
