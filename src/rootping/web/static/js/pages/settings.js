// Seite "Settings": KI-Anbieter und Schlüssel (speicherbar), dazu Schwellen und
// Regeln, mit denen bewertet wird (nur Anzeige, Änderung in config.toml).

import * as api from "../api.js";
import { card, h, kv, table } from "../dom.js";
import { PROBES, label, num } from "../format.js";

const METRIC_COLUMNS = [["latency_ms", "avg ms"], ["max_ms", "max ms"], ["loss_pct", "loss %"], ["jitter_ms", "jitter ms"]];

/** Wert lesbar: Listen mit Komma, Wahrheitswerte als yes/no. */
function show(value) {
  if (value === null || value === undefined) return "–";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "–";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : num(value, 3);
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/** Abschnitt der Konfiguration als Schlüssel-Wert-Liste (Schlüssel wie in config.toml). */
function section(obj) {
  return kv(Object.entries(obj).map(([key, value]) => [h("code", null, key), show(value)]));
}

/**
 * Kleines Info-Fenster: was ein API-Schlüssel ist und was eine KI-Diagnose kostet.
 * Zahlen: DeepSeek-Preise vom 17.12.2026, eine Diagnose braucht rund 60 000 Tokens
 * (docs/agent.md, Abschnitt „Kosten“).
 */
function costInfo() {
  const dialog = h("dialog.info-dialog", { "aria-labelledby": "cost-info-title" },
    h("h2", { id: "cost-info-title" }, "API keys and costs"),
    h("ul", null,
      h("li", null, h("b", null, "API key: "), "a password for the AI provider. Create an account there, top up a little credit, create a key and paste it here."),
      h("li", null, h("b", null, "Cost (DeepSeek): "), "about 1–2 cents per AI diagnosis, a lab run with 14 incidents about 20–30 cents."),
      h("li", null, h("b", null, "Limit: "), "at most $2 per day ([agent] daily_budget_usd in config.toml)."),
      h("li", null, h("b", null, "Free tiers "), "(Gemini, Groq) are selectable, but run out after one or two diagnoses."),
      h("li", null, "The rule diagnosis is always free and needs no key.")),
    h("form", { method: "dialog" }, h("button.primary", null, "OK")));
  const open = h("button.link-button", { type: "button" }, "ⓘ API keys & costs");
  open.addEventListener("click", () => dialog.showModal());
  return [open, dialog];
}

/**
 * Karte "AI agent": Anbieter aus einer Liste wählen, Schlüssel eingeben, speichern.
 * Der Server gibt den Schlüssel nie zurück, nur "hinterlegt" und die letzten Zeichen.
 */
function agentCard(state) {
  const select = h("select", { id: "agent-provider" }, state.providers.map((p) =>
    h("option", { value: p.name, selected: p.name === state.provider },
      `${p.label}${p.free ? " · free" : " · paid"}${p.model ? ` (${p.model})` : ""}`)));
  const input = h("input", { type: "password", id: "agent-key", autocomplete: "off", spellcheck: "false", placeholder: "paste API key" });
  const info = h("div.small");
  const status = h("p.small", { role: "status" });

  const chosen = () => state.providers.find((p) => p.name === select.value);
  const showInfo = () => {
    const p = chosen();
    input.disabled = !p.needs_key;
    input.value = "";
    input.placeholder = !p.needs_key ? "no key needed" : p.has_key ? `stored (${p.key_hint}), paste a new one to replace` : "paste API key";
    info.replaceChildren(
      p.needs_key
        ? h("span", null, p.has_key ? h("span.badge.ok", null, "✓ key stored") : h("span.badge.warn", null, "no key yet"), " ",
          h("a", { href: p.key_url, target: "_blank", rel: "noopener noreferrer" }, "Get a key →"))
        : h("span.muted", null, "Runs locally, nothing leaves this computer."));
  };
  select.addEventListener("change", showInfo);
  showInfo();

  const save = h("button.primary", { type: "submit" }, "Save");
  const form = h("form.agent-form", null,
    h("label", null, h("span", null, "Provider"), select),
    h("label", null, h("span", null, "API key"), input),
    save);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    save.disabled = true;
    try {
      const key = input.value.trim();
      const next = await api.saveAgent(select.value, key ? key : null);
      Object.assign(state, next);
      showInfo();
      status.replaceChildren(h("span.badge.ok", null, "✓ saved"), ` Using ${chosen().label}. Open an incident and press "Run AI diagnosis".`);
    } catch (err) {
      status.replaceChildren(h("span.error", null, err.message));
    } finally {
      save.disabled = false;
    }
  });

  return card("AI agent", "which AI model diagnoses incidents",
    form, h("div.agent-info", null, info, ...costInfo()), status,
    h("p.small.muted", null, "The key is stored only on this computer, in your user profile (agent-keys.json next to config.toml), never in the project. ",
      "An environment variable such as DEEPSEEK_API_KEY also works and takes precedence."));
}

export async function render() {
  const [s, agentState] = await Promise.all([api.settings(), api.agent()]);
  const root = h("div");
  root.append(h("div.page-head", null, h("div", null,
    h("h1", null, "Settings"),
    h("p.lead", null,
      "This is how RootPing currently rates. Change the values in the configuration file (config.toml, see docs/konfiguration.md). ",
      "Restart 'rootping web' after a change; the new thresholds then also apply to all older rounds."))));

  root.append(agentCard(agentState));

  const thresholds = Object.entries(s.thresholds).filter(([key]) => key !== "ignore_errors");
  root.append(card("Thresholds", "[thresholds] · a round is anomalous when a value exceeds its threshold",
    table(["Probe", ...METRIC_COLUMNS.map(([, text]) => ({ label: text, num: true }))],
      thresholds.map(([probe, values]) => h("tr", null,
        h("td", null, label(PROBES, probe), " ", h("code.muted", null, probe)),
        ...METRIC_COLUMNS.map(([key]) => h("td.num", null, show(values[key])))))),
    h("p.small.muted", null, "Error codes that do not count as a fault (ignore_errors): ", show(s.thresholds.ignore_errors))));

  root.append(h("div.grid.two", null,
    card("Incident detection", "[incidents]", section(s.incidents)),
    card("Rule diagnosis", "[rules]", section(s.rules)),
    ...Object.entries(s.probes).map(([probe, values]) => card(label(PROBES, probe), `[probes.${probe}]`, section(values))),
    card("Web UI", "[web]", section(s.web)),
    card("Program", null, kv([["Version", s.version], ["Database", h("code", null, s.database)], ["Access", "read-only (except the AI agent settings)"]])),
  ));
  return root;
}
