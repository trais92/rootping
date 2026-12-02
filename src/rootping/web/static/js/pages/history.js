// Seite "Verlauf": alle Kennzahlen über den gewählten Zeitraum, mit Schwellen,
// Störungen (rote Bänder) und Ereignissen (gestrichelte Linien).

import * as api from "../api.js";
import { h } from "../dom.js";
import { duration, time } from "../format.js";
import { range, setWindow } from "../state.js";
import { seriesCharts } from "./series-charts.js";

export async function render(ctx) {
  const data = await api.series(range(), ctx.settings.web.max_points);
  const root = h("div");
  const zoomed = Boolean(ctx.route.params.get("start"));
  root.append(h("div.page-head", null,
    h("div", null,
      h("h1", null, "Verlauf"),
      h("p.lead", null,
        `${time(data.start)} bis ${time(data.end)} · ein Punkt = ${duration(data.bucket_seconds)}. `,
        "Mit der Maus einen Bereich ziehen vergrößert ihn; rote Bänder sind Störungen, gestrichelte Linien Ereignisse.")),
    zoomed && h("button", { type: "button", onclick: () => history.back() }, "← Zurück"),
  ));
  if (!data.series.length) {
    root.append(h("div.banner.info", null, "In diesem Zeitraum gibt es keine Messungen. Oben einen längeren Zeitraum wählen."));
    return root;
  }
  if (data.incidents.length) {
    root.append(h("p.small.muted", null,
      `${data.incidents.length} Störung(en) im Zeitraum: `,
      data.incidents.map((i, n) => [n ? ", " : "", h("a", { href: `#/stoerung/${i.id}` }, `#${i.id}`)])));
  }
  root.append(...seriesCharts(data, { syncKey: "history", onZoom: setWindow }));
  return root;
}
