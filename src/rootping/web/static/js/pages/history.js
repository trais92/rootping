// Seite "History": alle Kennzahlen über den gewählten Zeitraum, mit Schwellen,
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
      h("h1", null, "History"),
      h("p.lead", null,
        `${time(data.start)} to ${time(data.end)} · one point = ${duration(data.bucket_seconds)}. `,
        "Drag across a chart to zoom in. Red bands are incidents, dashed lines are events.")),
    zoomed && h("button", { type: "button", onclick: () => history.back() }, "← Back"),
  ));
  if (!data.series.length) {
    root.append(h("div.banner.info", null, "No measurements in this time range. Pick a longer range at the top."));
    return root;
  }
  if (data.incidents.length) {
    root.append(h("p.small.muted", null,
      `${data.incidents.length} incident(s) in this range: `,
      data.incidents.map((i, n) => [n ? ", " : "", h("a", { href: `#/incident/${i.id}` }, `#${i.id}`)])));
  }
  root.append(...seriesCharts(data, { syncKey: "history", onZoom: setWindow }));
  return root;
}
