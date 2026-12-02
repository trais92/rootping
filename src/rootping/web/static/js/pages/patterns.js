// Seite "Stats": Wie gut war die Leitung, und wann hakt es?
//
// Oben Perzentile und Lag-Spitzen je Messreihe (für Online-Spiele zählen p95,
// p99 und Spitzen mehr als der Mittelwert), darunter eine Heatmap nach
// Wochentag und Uhrzeit. Längere Zeiträume als 31 Tage werden gekürzt.

import * as api from "../api.js";
import { card, h, table, tile } from "../dom.js";
import { PROBES, label, ms, num, pct, share, time } from "../format.js";
import { current, link, range, update } from "../state.js";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** Hintergrund einer Heatmap-Zelle: ein Farbton, hell (wenig) bis kräftig (viel auffällig). */
function cellColor(ratio) {
  // Wurzel: kleine Anteile (1–5 %) sollen schon sichtbar sein.
  const strength = Math.round(12 + 88 * Math.sqrt(Math.min(1, ratio)));
  return `color-mix(in oklab, var(--bad) ${strength}%, var(--surface))`;
}

/** Heatmap Wochentag × Stunde als Raster; Zellen ohne Messung bleiben leer. */
function heatmap(data) {
  const grid = h("div.heatmap", { role: "table", "aria-label": "Anomalous rounds by weekday and hour" });
  grid.append(h("div.hm-corner"), ...Array.from({ length: 24 }, (_, hour) => h("div.hm-hour", null, hour % 3 === 0 ? String(hour) : "")));
  const totalsRounds = new Array(24).fill(0);
  const totalsBad = new Array(24).fill(0);
  data.rounds.forEach((row, day) => {
    grid.append(h("div.hm-day", null, DAYS[day]));
    row.forEach((n, hour) => {
      const bad = data.anomalous[day][hour];
      totalsRounds[hour] += n;
      totalsBad[hour] += bad;
      grid.append(cell(n, bad, `${DAYS[day]} ${hour}:00–${hour + 1}:00`));
    });
  });
  grid.append(h("div.hm-day", { title: "all days combined" }, "Σ"));
  totalsRounds.forEach((n, hour) => grid.append(cell(n, totalsBad[hour], `all days, ${hour}:00–${hour + 1}:00`, true)));
  return grid;
}

function cell(rounds, bad, where, total = false) {
  if (!rounds) return h(`div.hm-cell.none${total ? ".total" : ""}`, { title: `${where}: not measured` });
  const ratio = bad / rounds;
  return h(`div.hm-cell${total ? ".total" : ""}`, {
    title: `${where}: ${bad} of ${rounds} rounds anomalous (${share(bad, rounds)})`,
    style: { background: bad ? cellColor(ratio) : "var(--ok-soft)" },
  }, ratio >= 0.1 ? String(Math.round(ratio * 100)) : "");
}

function legend() {
  const steps = [0, 0.01, 0.05, 0.2, 0.5, 1];
  return h("div.hm-legend", null,
    h("span.muted.small", null, "Share of anomalous rounds:"),
    h("span.hm-swatch", { style: { background: "var(--ok-soft)" } }), h("span.small", null, "0 %"),
    steps.slice(1).map((s) => [h("span.hm-swatch", { style: { background: cellColor(s) } }), h("span.small", null, `${num(s * 100, 0)} %`)]),
    h("span.hm-swatch.none"), h("span.small", null, "not measured"));
}

/** Link in den Verlauf: 10 Minuten um einen Zeitpunkt. */
function aroundLink(iso) {
  const t = Date.parse(iso);
  return link("history", { since: null, start: new Date(t - 5 * 60000).toISOString(), end: new Date(t + 5 * 60000).toISOString() });
}

export async function render() {
  const params = current().params;
  const probeFilter = params.get("probes") || "ping_internet";
  const r = range(params);
  const [stats, map] = await Promise.all([api.stats(r), api.heatmap(r, probeFilter)]);

  const root = h("div");
  root.append(h("div.page-head", null, h("div", null,
    h("h1", null, "Stats & patterns"),
    h("p.lead", null,
      `${time(stats.start)} to ${time(stats.end)}. `,
      "The average says little about lag. More telling are p95 and p99 (the value exceeded by 5 % or 1 % of rounds) and lag spikes: rounds in which at least one reply was above the peak threshold."))));
  if (stats.clipped) {
    root.append(h("div.banner.info", null, "The range is longer than 31 days; stats and heatmap show the last 31 days."));
  }
  if (!stats.streams.length) {
    root.append(h("div.banner.info", null, "No measurements in this time range."));
    return root;
  }

  const hours = Math.max(1 / 60, (Date.parse(stats.end) - Date.parse(stats.start)) / 3600000);
  const internet = stats.streams.filter((s) => s.probe === "ping_internet");
  const tiles = internet.map((s) => tile(
    `Gaming-ready · ${s.target}`,
    s.clean_share === null ? "–" : `${num(s.clean_share * 100)} %`,
    `of the time within thresholds · p95 ${ms(s.latency_p95)}`,
    link("rounds", { probe: s.probe, target: s.target, anomalous: 1 }),
  ));
  const spikes = internet.reduce((n, s) => n + s.spikes, 0);
  tiles.push(tile("Lag spikes (internet)", num(spikes, 0), `≈ ${num(spikes / hours)} per hour`, link("history")));
  root.append(h("div.tiles", null, tiles));

  const rows = stats.streams.map((s) => {
    const rated = s.rounds - s.unknown;
    return h("tr.click", { onclick: () => { location.hash = link("rounds", { probe: s.probe, target: s.target }); } },
      h("td", null, label(PROBES, s.probe), " ", h("span.mono.muted", null, s.target)),
      h("td.num", null, num(s.rounds, 0)),
      h("td.num", null, s.clean_share === null ? "–" : `${num(s.clean_share * 100)} %`),
      h("td.num", null, ms(s.latency_p50)),
      h("td.num", null, ms(s.latency_p95)),
      h("td.num", null, ms(s.latency_p99)),
      h("td.num", null, ms(s.peak_p95)),
      h("td.num", null, s.peak_max === null ? "–" : h("a", {
        href: aroundLink(s.peak_ts), title: `at ${time(s.peak_ts)}, click shows the history around it`,
        onclick: (e) => e.stopPropagation(),
      }, ms(s.peak_max))),
      h("td.num", null, s.peak_p95 === null ? "–" : `${num(s.spikes, 0)} (${num(s.spikes / hours)}/h)`),
      h("td.num", null, s.loss_avg === null ? "–" : `${num(s.loss_rounds, 0)} · avg ${pct(s.loss_avg)}`),
      h("td.num", null, ms(s.jitter_p95)),
      h("td.num", null, `${num(s.failed, 0)}`),
      h("td.num", null, share(s.anomalous, rated)));
  });
  const th = (text, title) => ({ label: h("span", { title }, text), num: true });
  root.append(card("Stats per stream", "click shows the rounds · values per round (ping: summary of 10 echoes)",
    table(["Stream", th("Rounds", "number of rounds in the range"),
      th("clean", "share of rounds within all thresholds"),
      th("p50", "typical average latency of a round (median)"),
      th("p95", "95 % of rounds were faster"),
      th("p99", "99 % of rounds were faster"),
      th("Peak p95", "95th percentile of the slowest single reply per round"),
      th("Peak max", "slowest single reply in the range"),
      th("Lag spikes", "rounds with a single reply above the max_ms threshold"),
      th("Loss", "rounds with loss · average loss"),
      th("Jitter p95", "95th percentile of jitter"),
      th("Errors", "rounds without reply or with an error"),
      th("anomalous", "share of anomalous rounds")], rows)));

  const choices = [
    ["ping_internet", "Ping internet"],
    ["ping_gateway", "Ping router"],
    ["dns_lookup", "DNS"],
    ["ping_gateway,ping_internet,dns_lookup", "all probes"],
  ];
  const offset = map.utc_offset_minutes;
  root.append(card("When does it lag?", `anomalous rounds by weekday and hour, local time (UTC${offset >= 0 ? "+" : "−"}${num(Math.abs(offset) / 60)})`,
    h("div.filters", null, h("label", null, "Probe",
      h("select", { onchange: (e) => update({ probes: e.target.value }) },
        choices.map(([v, text]) => h("option", { value: v, selected: v === probeFilter }, text)))),
    h("span.small.muted", null, "Number in a cell = share anomalous in %, from 10 %. Hover a cell for details.")),
    heatmap(map), legend(),
    h("p.small.muted", null,
      "Patterns hint at causes: clustered in the evening suggests provider congestion, during the day on weekdays rather interference at home (e.g. neighbouring Wi-Fi, microwave), always at the same minute scheduled tasks (backups, updates).")));
  return root;
}
