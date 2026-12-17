// Seite "Incident #N": Eckdaten, Verlauf im Diagnose-Fenster, Diagnosen der
// Quellen nebeneinander (Regeln | KI-Agent) und die Runden dahinter.
//
// Belege einer Diagnose verweisen auf Runden (measurement_id); ein Klick
// springt zur Runde in der Tabelle unten und hebt sie hervor.

import * as api from "../api.js";
import { card, h, kv, table } from "../dom.js";
import {
  END_REASONS, EVENTS, LAYERS, PROBES, RULES, SOURCES, STATES, clock, duration, incidentBadge, label, layerBadge,
  localizeTimes, ms, num, pct, share, stream, time, violationText,
} from "../format.js";
import { link, update } from "../state.js";
import { measurementTable } from "./measurement-table.js";
import { contextList } from "./overview.js";
import { seriesCharts } from "./series-charts.js";

const MAX_ROWS = 1000;

/**
 * Zeitleiste des Diagnose-Fensters: eine Spur je Messreihe, jede Runde als Strich
 * an ihrer Zeitposition (rot = auffällig). Senkrechte Marken zeigen Beginn,
 * Erkennung und Ende der Störung. So sieht man auf einen Blick, welche Messreihe
 * zuerst kippte und ob Router und Internet gemeinsam betroffen waren.
 * Klick auf einen Strich springt zur Runde in der Tabelle.
 */
function swimlanes(items, detail) {
  const t0 = Date.parse(detail.window_start);
  const t1 = Date.parse(detail.window_end);
  const pos = (iso) => `${Math.min(100, Math.max(0, ((Date.parse(iso) - t0) / Math.max(1, t1 - t0)) * 100))}%`;
  const lanes = new Map();
  for (const m of items) {
    const key = `${m.probe}|${m.target}`;
    if (!lanes.has(key)) lanes.set(key, []);
    lanes.get(key).push(m);
  }
  const inc = detail.incident;
  const marks = [
    ["start", inc.start_ts],
    ["detected", inc.trigger?.detected_ts],
    ["end", inc.end_ts],
  ].filter(([, ts]) => ts && Date.parse(ts) >= t0 && Date.parse(ts) <= t1);
  const markEls = () => marks.map(([name, ts]) => h("div.sl-mark", { style: { left: pos(ts) }, title: `${name} ${time(ts)}` }));
  const rows = [...lanes.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([, list]) => h("div.sl-row", null,
    h("div.sl-label", null, stream(list[0].probe, list[0].target)),
    h("div.sl-track", null, markEls(), list.map((m) => h(`a.sl-tick.${m.assessment}`, {
      href: "#",
      style: { left: pos(m.ts) },
      title: `${time(m.ts)} · ${(STATES[m.assessment] ?? STATES.unknown)[1].split(":")[0]}${m.violations.length ? `: ${m.violations.map(violationText).join(", ")}` : ""}`,
      onclick: (ev) => { ev.preventDefault(); update({ highlight: m.id, all: 1 }); },
    })))));
  const axis = h("div.sl-row.sl-axis", null, h("div.sl-label"), h("div.sl-track", null,
    h("span", { style: { left: "0" } }, time(detail.window_start)),
    h("span", { style: { right: "0" } }, time(detail.window_end))));
  const legend = marks.length
    ? h("p.small.muted", { style: { margin: "4px 0 0" } }, `Dashed: ${marks.map(([name, ts]) => `${name} ${clock(ts)}`).join(" · ")}`)
    : null;
  return h("div.swimlanes", null, rows, axis, legend);
}

/** Kernaussage je Ergebnis, groß über der Diagnose. */
const HEADLINES = {
  heimnetz: "Problem in your home network",
  provider: "Problem at your provider or internet line",
  ziel: "Problem at a single target",
  dns: "DNS problem",
  keine_stoerung: "No real fault, only a short blip",
  unklar: "Cause unclear",
};

/** Die drei Ebenen von unten nach oben; die Regeln prüfen in dieser Reihenfolge. */
const LEVELS = [
  { key: "heimnetz", probe: "ping_gateway", name: "Router", hint: "your own network up to the router" },
  { key: "internet", probe: "ping_internet", name: "Internet", hint: "behind the router: line, provider, targets" },
  { key: "dns", probe: "dns_lookup", name: "DNS", hint: "name resolution (websites, game login)" },
];

/** Zu welcher Ebene ein Ergebnis gehört (provider und ziel liegen beide bei "Internet"). */
const LEVEL_OF = { heimnetz: "heimnetz", provider: "internet", ziel: "internet", dns: "dns" };

/**
 * Fasst die Runden im Diagnose-Fenster je Messreihe zusammen, wie die Regeln:
 * nur bewertbare Runden (ohne "unbekannt"), nur aus dem Netz der Störung.
 */
function summarize(items, contextId) {
  const streams = new Map();
  for (const m of items) {
    if (m.assessment === "unknown" || (contextId && m.context_id !== contextId)) continue;
    const key = `${m.probe}|${m.target}`;
    if (!streams.has(key)) {
      streams.set(key, { probe: m.probe, target: m.target, rounds: 0, anomalous: 0, avg: null, max: null, loss: null, jitter: null, errors: 0 });
    }
    const s = streams.get(key);
    s.rounds += 1;
    if (m.assessment === "anomalous") s.anomalous += 1;
    const top = (a, b) => (b === null || b === undefined ? a : a === null ? b : Math.max(a, b));
    s.avg = top(s.avg, m.latency_ms);
    s.max = top(s.max, m.max_ms);
    s.loss = top(s.loss, m.loss_pct);
    s.jitter = top(s.jitter, m.jitter_ms);
    if (m.error) s.errors += 1;
  }
  return [...streams.values()].sort((a, b) => LEVELS.findIndex((l) => l.probe === a.probe) - LEVELS.findIndex((l) => l.probe === b.probe) || a.target.localeCompare(b.target));
}

/** Zustand einer Messreihe nach den Grenzen aus [rules]: gestört, mitbetroffen oder sauber. */
function streamState(s, rules) {
  const share = s.rounds ? s.anomalous / s.rounds : 0;
  if (share >= rules.layer_share) return ["bad", "▲", `disturbed: at least ${num(rules.layer_share * 100, 0)} % of rounds anomalous`];
  if (share >= rules.clean_share) return ["warn", "~", `slightly affected: ${num(rules.clean_share * 100, 0)}–${num(rules.layer_share * 100, 0)} % of rounds anomalous`];
  return ["ok", "✓", `clean: under ${num(rules.clean_share * 100, 0)} % of rounds anomalous`];
}

/**
 * "What the measurements show": die Ebenen Router → Internet → DNS mit Symbol
 * und darunter eine Tabelle je Messreihe. Gilt für alle Quellen gleich, weil sie
 * dieselben Runden sehen.
 */
function measurementsView(streams, rules, diagnosedLayers) {
  const rank = { ok: 0, warn: 1, bad: 2 };
  const levels = LEVELS.map((level) => {
    const list = streams.filter((s) => s.probe === level.probe);
    let worst = null;
    for (const s of list) {
      const state = streamState(s, rules);
      if (!worst || rank[state[0]] > rank[worst[0]]) worst = state;
    }
    const [kind, symbol, meaning] = worst ?? ["neutral", "–", "not measured"];
    const bad = list.reduce((n, s) => n + s.anomalous, 0);
    const total = list.reduce((n, s) => n + s.rounds, 0);
    const named = diagnosedLayers.includes(level.key);
    return h(`div.level${named ? ".named" : ""}`, { title: `${level.hint} · ${meaning}` },
      h(`span.badge.icon.${kind}`, { "aria-label": meaning.split(":")[0] }, symbol),
      h("div", null, h("strong", null, level.name), h("div.small.muted", null, total ? `${bad} of ${total} rounds anomalous` : "not measured")),
      named ? h("span.small.level-tag", null, "cause") : null);
  });
  const path = h("div.levels", null, levels.flatMap((el, i) => (i ? [h("span.level-arrow", { "aria-hidden": "true" }, "→"), el] : [el])));

  const rows = streams.map((s) => {
    const [kind, symbol, meaning] = streamState(s, rules);
    return h("tr", null,
      h("td", null, h(`span.badge.icon.${kind}`, { title: meaning, "aria-label": meaning.split(":")[0] }, symbol)),
      h("td", null, stream(s.probe, s.target)),
      h("td.num", null, `${s.anomalous} / ${s.rounds}`),
      h("td.num", null, share(s.anomalous, s.rounds)),
      h("td.num", null, ms(s.avg)),
      h("td.num", null, ms(s.max)),
      h("td.num", null, pct(s.loss)),
      h("td.num", null, ms(s.jitter)),
      h("td.num", null, s.errors ? String(s.errors) : "–"));
  });
  return [
    path,
    table(["", "Stream", { label: "anomalous", num: true }, { label: "share", num: true },
      { label: "worst avg", num: true }, { label: "worst max", num: true },
      { label: "worst loss", num: true }, { label: "worst jitter", num: true }, { label: "errors", num: true }],
    rows, "No rated rounds in the window."),
    h("p.legend.small.muted", null,
      h("span", null, h("span.badge.icon.bad", null, "▲"), ` disturbed (≥ ${num(rules.layer_share * 100, 0)} %)`),
      h("span", null, h("span.badge.icon.warn", null, "~"), ` slightly affected (${num(rules.clean_share * 100, 0)}–${num(rules.layer_share * 100, 0)} %)`),
      h("span", null, h("span.badge.icon.ok", null, "✓"), ` clean (< ${num(rules.clean_share * 100, 0)} %)`),
      h("span", null, "The rules check from the bottom up: router first, then internet, then DNS. The first disturbed level is the cause.")),
  ];
}

/** Empfehlung der Regeln je Ergebnis als Schritte (wie RECOMMENDATIONS in analysis/rules.py). */
const RULE_STEPS = {
  heimnetz: [
    "Move closer to the router or test with a LAN cable.",
    "Check cables and restart the router.",
    "The problem is in front of the internet line, so the provider cannot help.",
  ],
  provider: [
    "Check the provider's status page for known outages.",
    "Reconnect or restart the router.",
    "If it persists, contact the provider and show these measurements.",
  ],
  provider_vpn: [
    "A VPN is active: switch the VPN server, or turn the VPN off briefly and compare.",
    "Good without VPN: the VPN is the cause. Still bad: it is the provider.",
    "If it persists, contact the provider and show these measurements.",
  ],
  ziel: ["Your own line is fine, nothing to fix at home.", "Wait, or pick another server or target."],
  dns: ["Check the affected DNS server (router, Pi-hole).", "Temporarily use another DNS server."],
  keine_stoerung: ["Nothing to do: it was only a short blip."],
  unklar: ["Keep watching.", "A traceroute or the agent's diagnosis can bring more clarity."],
};

/**
 * Ursache und Schritte einer Regel-Diagnose, erzeugt aus Ergebnis und Messreihen.
 * So erscheinen auch ältere Diagnosen (mit deutschem Text in der Datenbank)
 * einheitlich auf Englisch; der gespeicherte Text bleibt unverändert.
 */
function ruleExplanation(layer, streams, rules, vpn) {
  const disturbed = (probe) => streams.filter((s) => s.probe === probe && s.rounds && s.anomalous / s.rounds >= rules.layer_share);
  const percent = `${num(rules.layer_share * 100, 0)} %`;
  switch (layer) {
    case "heimnetz":
      return ["The connection to your router is disturbed. Internet and DNS run through the router, so the home network is the cause.", RULE_STEPS.heimnetz];
    case "provider": {
      const internet = streams.filter((s) => s.probe === "ping_internet");
      const all = internet.length && disturbed("ping_internet").length === internet.length;
      const which = all ? "All internet targets are disturbed" : "Some internet targets are disturbed and the others are affected too";
      const behind = vpn ? `at the provider or the VPN (${vpn})` : "at your internet line or provider";
      return [`${which}, while the router is fine. The problem is behind the router, ${behind}.`, vpn ? RULE_STEPS.provider_vpn : RULE_STEPS.provider];
    }
    case "ziel": {
      const bad = disturbed("ping_internet").map((s) => s.target);
      const names = bad.length ? bad.join(" and ") : "one target";
      return [`Only ${names} ${bad.length > 1 ? "are" : "is"} disturbed; the other internet targets and the router are fine. The problem is at that target or on the way there, not on your line.`, RULE_STEPS.ziel];
    }
    case "dns":
      return ["DNS is slow or failing, while the pings are fine. Websites may load slowly; games that are already connected are not affected.", RULE_STEPS.dns];
    case "keine_stoerung":
      return [`Only a short blip: no stream was anomalous in at least ${percent} of its rounds, and no anomalous round followed the triggering one.`, RULE_STEPS.keine_stoerung];
    default:
      return [`There are anomalous rounds, but no stream was anomalous in at least ${percent} of its rounds. The measurements are not enough for a clear cause.`, RULE_STEPS.unklar];
  }
}

/** Ein Messwert; rot, wenn er seine Schwelle überschreitet (Schwelle im Tooltip). */
function valueCell(m, metric, text) {
  const v = m.violations.find((x) => x.metric === metric);
  if (!v) return h("td.num", null, text);
  return h("td.num.over", { title: `above the threshold of ${num(v.threshold)} ${metric === "loss_pct" ? "%" : "ms"}` }, text);
}

/** Schlimmste Runden als kompakte Tabelle, zeitlich sortiert; überschrittene Werte sind rot markiert. */
function worstRoundsTable(ids, roundsById, goTo) {
  const rows = ids.map((id) => roundsById.get(id)).filter(Boolean)
    .sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts))
    .map((m) => h("tr", null,
    h("td.nowrap", null, clock(m.ts)),
    h("td.stream-cell", null, h("div", null, label(PROBES, m.probe)), h("div.small.muted", null, m.target)),
    valueCell(m, "latency_ms", ms(m.latency_ms)),
    valueCell(m, "max_ms", ms(m.max_ms)),
    valueCell(m, "loss_pct", pct(m.loss_pct)),
    valueCell(m, "jitter_ms", ms(m.jitter_ms)),
    m.error ? h("td.over.mono", null, m.error) : h("td.muted", null, "–"),
    h("td.num", null, h("a", { href: "#", onclick: goTo(m.id) }, `#${m.id}`))));
  if (!rows.length) return null;
  return [
    h("div.table-wrap.compact", null, h("table", null,
      h("thead", null, h("tr", null, ["Time", "Stream"].map((t) => h("th", null, t)),
        ["avg", "max", "loss", "jitter"].map((t) => h("th.num", null, t)), h("th", null, "error"), h("th.num", null, "round"))),
      h("tbody", null, rows))),
    h("p.small.muted", { style: { margin: "4px 0 0" } }, "Red = above its threshold (hover for the value). Click a round number to see it in the table below."),
  ];
}

/** Letzte Fehlermeldung des Agenten je Störung (überlebt das Neuzeichnen der Seite). */
const agentErrors = new Map();

/**
 * Platzhalter der KI-Diagnose mit Knopf "Run AI diagnosis".
 * Der Agent braucht 10 bis 60 Sekunden; solange pausiert die Live-Aktualisierung
 * (body[data-busy]), danach wird die Seite neu gezeichnet.
 */
function agentPlaceholder(title, incidentId) {
  const status = h("p.small.muted", null, "Checks the incident layer by layer with an AI model (provider and key: Settings).");
  const button = h("button.primary", { type: "button" }, agentErrors.has(incidentId) ? "Try again" : "Run AI diagnosis");
  const showError = (message) => status.replaceChildren(h("span.error", null, message), " ",
    h("a", { href: link("settings") }, "Settings →"));
  if (agentErrors.has(incidentId)) showError(agentErrors.get(incidentId));
  button.addEventListener("click", async () => {
    button.disabled = true;
    document.body.dataset.busy = "1";
    button.replaceChildren(h("span.spinner"), " AI agent is investigating …");
    status.textContent = "Reading the measurements and measuring live. This can take up to a minute.";
    try {
      await api.runAgent(incidentId);
      agentErrors.delete(incidentId);
      delete document.body.dataset.busy;
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    } catch (err) {
      agentErrors.set(incidentId, err.message); // bleibt nach der Live-Aktualisierung sichtbar
      delete document.body.dataset.busy;
      button.disabled = false;
      button.replaceChildren("Try again");
      showError(err.message);
    }
  });
  return h("section.card.diagnosis.missing", null, h("h3", null, title),
    h("p.muted", null, "No AI diagnosis for this incident yet."), button, status);
}

/**
 * Karte einer Diagnose; ohne Diagnose ein Platzhalter, der sagt, was fehlt.
 * Regeln: Text und Schritte kommen aus ruleExplanation, Belege als Tabelle der
 * schlimmsten Runden. Andere Quellen (KI): gespeicherter Text wie geliefert.
 */
function diagnosisCard(source, diagnosis, view) {
  const title = label(SOURCES, source);
  if (!diagnosis && source === "agent") return agentPlaceholder(title, view.incidentId);
  if (!diagnosis) {
    const text = "No diagnosis from this source for this incident yet (e.g. because it has only just started).";
    return h("section.card.diagnosis.missing", null, h("h3", null, title), h("p.muted", null, text));
  }
  const d = diagnosis;
  const goTo = (id) => (ev) => { ev.preventDefault(); update({ highlight: id, all: 1 }); };
  const isRules = source === "rules";
  const [cause, steps] = isRules
    ? ruleExplanation(d.layer, view.streams, view.rules, view.vpn)
    : [d.cause, String(d.recommendation || "").split("\n").map((t) => t.trim()).filter(Boolean)];
  const cited = d.evidence.map((e) => e.measurement_id).filter(Boolean);
  // KI: Befunde als Liste (Text des Modells, Zeiten in Ortszeit), darunter die genannten
  // Runden in derselben Tabelle wie bei den Regeln.
  const evidence = isRules
    ? worstRoundsTable(cited, view.roundsById, goTo)
    : d.evidence.length ? [
      h("ul.findings", null, d.evidence.map((e) => h("li", null,
        h("span", null, localizeTimes(e.note)),
        e.measurement_id ? h("a.round-ref", { href: "#", onclick: goTo(e.measurement_id) }, `#${e.measurement_id}`) : null))),
      cited.length ? [h("h3", null, "Rounds cited"), worstRoundsTable(cited, view.roundsById, goTo)] : null,
    ] : null;
  const confidenceNote = isRules
    ? "Share of anomalous rounds in the stream that decided the cause. It shows how clear the signal was, not a probability."
    : "As stated by the source.";
  const meta = [`took ${num(d.duration_ms, 0)} ms`, `created ${time(d.created_ts)}`];
  if (d.model) meta.push(`model ${d.model}`);
  if (d.tokens_in !== null || d.tokens_out !== null) meta.push(`tokens ${d.tokens_in ?? "?"} → ${d.tokens_out ?? "?"}`);
  if (d.cost_usd !== null) meta.push(`cost ${num(d.cost_usd, 4)} $`);
  const calls = d.details?.tool_calls;
  if (Array.isArray(calls)) meta.push(`${calls.length} tool call${calls.length === 1 ? "" : "s"}`);
  return h("section.card.diagnosis", null,
    h("div.card-head", null, h("h3", { style: { margin: 0 } }, title), layerBadge(d.layer),
      d.other_layers.length ? h("span.small.muted", null, `also: ${d.other_layers.map((l) => label(LAYERS, l)).join(", ")}`) : null),
    h("p.headline", null, HEADLINES[d.layer] ?? label(LAYERS, d.layer)),
    h("p.cause-text", null, cause),
    h("h3", null, "What to do"),
    h("ol.steps", null, (steps.length ? steps : ["–"]).map((t) => h("li", null, t))),
    h("h3", null, "Confidence"),
    d.confidence === null
      ? h("p.small.muted", null, "Not given: there is no single decisive stream.")
      : h("div", null,
        h("span.meter", null, h("div", { style: { width: `${Math.round(d.confidence * 100)}%` } })),
        h("strong", null, ` ${num(d.confidence * 100, 0)} %`),
        h("p.small.muted", { style: { margin: "4px 0 0" } }, confidenceNote)),
    evidence ? [h("h3", null, isRules ? "Worst rounds" : "Evidence"), evidence] : null,
    h("p.small.muted", { style: { margin: "12px 0 0" } }, meta.join(" · ")));
}

export async function render(ctx) {
  const id = ctx.route.id;
  const params = ctx.route.params;
  const detail = await api.incident(id);
  const inc = detail.incident;
  const windowRange = { start: detail.window_start, end: detail.window_end };
  const span = (Date.parse(detail.window_end) - Date.parse(detail.window_start)) / 1000;
  const onlyAnomalous = params.get("all") !== "1";
  const [chartData, rounds, all] = await Promise.all([
    api.series(windowRange, Math.min(2000, Math.max(50, Math.ceil(span / 10)))),
    api.measurements({ ...windowRange, anomalous: onlyAnomalous, limit: MAX_ROWS }),
    api.measurements({ ...windowRange, limit: MAX_ROWS }),
  ]);
  const highlight = Number(params.get("highlight")) || null;

  const root = h("div");
  root.append(h("p.small", null, h("a", { href: link("incidents") }, "← All incidents")));
  root.append(h("div.page-head", null,
    h("h1", null, `Incident #${inc.id}`), incidentBadge(inc)));

  const t = inc.trigger || {};
  root.append(h("div.grid.two", null,
    card("Key facts", null, kv([
      ["Start", time(inc.start_ts, { year: true })],
      ["End", inc.end_ts ? time(inc.end_ts, { year: true }) : "ongoing"],
      ["Duration", duration(inc.duration_s)],
      ["End reason", inc.end_reason ? label(END_REASONS, inc.end_reason) : "–"],
      ["Triggered by", t.probe ? stream(t.probe, t.target) : "–"],
      ["Rule", label(RULES, t.rule)],
      ["Detected", t.detected_ts ? time(t.detected_ts) : "–"],
      ["Triggering values", (t.violations || []).map(violationText).join(", ") || "–"],
      ["Diagnosis window", `${time(detail.window_start)} to ${time(detail.window_end)}`],
    ])),
    card("Device & network", null, contextList(detail.context),
      detail.events.length ? [h("h3", { style: { marginTop: "12px" } }, "Events in the window"),
        h("ul.small", null, detail.events.map((e) => h("li", null, `${time(e.ts)} ${label(EVENTS, e.type)}`)))] : null),
  ));

  const rules = ctx.settings?.rules ?? { layer_share: 0.25, clean_share: 0.1 };
  const latest = (source) => inc.diagnoses.filter((d) => d.source === source).pop();
  const named = [...new Set(inc.diagnoses.map((d) => LEVEL_OF[d.layer]).filter(Boolean))];
  // Dasselbe Fenster wie die Regeln: window_before_seconds vor dem Beginn bis window_after_seconds nach der Erkennung.
  const from = Date.parse(inc.start_ts) - (rules.window_before_seconds ?? 30) * 1000;
  const to = Date.parse(inc.trigger?.detected_ts ?? inc.start_ts) + (rules.window_after_seconds ?? 60) * 1000;
  const ruleRounds = all.items.filter((m) => Date.parse(m.ts) >= from && Date.parse(m.ts) <= to);
  const streams = summarize(ruleRounds, detail.context?.id ?? null);
  const view = { incidentId: id, streams, rules, vpn: detail.context?.vpn || "", roundsById: new Map(all.items.map((m) => [m.id, m])) };
  root.append(card("What the measurements show",
    `the rounds the rules looked at: ${clock(new Date(from).toISOString())} to ${clock(new Date(to).toISOString())} (${num(rules.window_before_seconds ?? 30, 0)} s before the start to ${num(rules.window_after_seconds ?? 60, 0)} s after detection)`,
    measurementsView(streams, rules, latest("rules") ? [LEVEL_OF[latest("rules").layer]].filter(Boolean) : named)));

  root.append(h("h2", { style: { margin: "6px 0 10px" } }, "Diagnoses"));
  const sources = ["rules", "agent"];
  for (const d of inc.diagnoses) if (!sources.includes(d.source)) sources.push(d.source);
  root.append(h("div.diagnoses", null, sources.map((source) => {
    const found = inc.diagnoses.filter((d) => d.source === source);
    return diagnosisCard(source, found[found.length - 1], view);
  })));

  root.append(card("Timeline", `one tick per round, red = anomalous${all.total > MAX_ROWS ? ` · newest ${MAX_ROWS} of ${all.total} rounds` : ""} · click shows the round`,
    all.items.length ? swimlanes(all.items, detail) : h("p.muted", null, "No rounds in the window.")));

  root.append(h("h2", { style: { margin: "6px 0 10px" } }, "Measurements in the diagnosis window"));
  root.append(h("div.grid.two", null,
    seriesCharts(chartData, { only: ["gateway", "internet", "loss", "dns", "failed"], height: 180, compact: true, syncKey: `incident-${id}` })));

  root.append(card("Rounds in the diagnosis window",
    `${rounds.total} ${onlyAnomalous ? "anomalous " : ""}rounds${rounds.total > MAX_ROWS ? `, newest ${MAX_ROWS} shown` : ""}`,
    h("div.filters", null, h("label", null,
      h("input", { type: "checkbox", checked: !onlyAnomalous, onchange: (e) => update({ all: e.target.checked ? 1 : null }) }),
      "also show clean rounds")),
    measurementTable(rounds.items, { highlight, empty: "No anomalous rounds in the window." })));

  if (highlight) {
    requestAnimationFrame(() => document.getElementById(`m${highlight}`)?.scrollIntoView({ block: "center" }));
  }
  return root;
}
