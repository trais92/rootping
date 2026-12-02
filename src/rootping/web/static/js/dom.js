// Kleine Hilfen zum Bauen von HTML-Elementen.
//
// Alle Texte gehen über textContent, nie über innerHTML. So kann kein Wert aus
// der Datenbank (z. B. ein Netzwerkkarten-Name) als HTML ausgeführt werden.

/**
 * Erzeugt ein Element.
 *
 * @param {string} tag  Tag-Name, optional mit Klassen: "td.num.nowrap".
 * @param {object|null} attrs  Attribute; "onclick" usw. werden als Ereignis
 *   gebunden, "style" als Objekt, "dataset" als Objekt, false/null/undefined weggelassen.
 * @param {...any} children  Text, Zahlen, Elemente oder (verschachtelte) Listen davon.
 * @returns {HTMLElement}
 */
export function h(tag, attrs = null, ...children) {
  const [name, ...classes] = tag.split(".");
  const el = document.createElement(name || "div");
  if (classes.length) el.className = classes.join(" ");
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === false || value === null || value === undefined) continue;
    if (key.startsWith("on") && typeof value === "function") {
      el.addEventListener(key.slice(2), value);
    } else if (key === "style" && typeof value === "object") {
      // setProperty versteht auch CSS-Variablen ("--layer-color").
      for (const [prop, v] of Object.entries(value)) {
        el.style.setProperty(prop.startsWith("--") ? prop : prop.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`), v);
      }
    } else if (key === "dataset") {
      Object.assign(el.dataset, value);
    } else if (key === "class") {
      el.className = [el.className, value].filter(Boolean).join(" ");
    } else if (value === true) {
      el.setAttribute(key, "");
    } else {
      el.setAttribute(key, String(value));
    }
  }
  append(el, children);
  return el;
}

/** Hängt Kinder an (Text, Elemente, Listen; null/false wird übersprungen). */
export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

/** Tabelle aus Kopfzeile und Zeilen; leere Tabellen zeigen einen Hinweis. */
export function table(headers, rows, emptyText = "Keine Einträge.") {
  const head = h("tr", null, headers.map((col) =>
    typeof col === "string" ? h("th", null, col) : h(`th${col.num ? ".num" : ""}`, null, col.label),
  ));
  const body = rows.length
    ? rows
    : [h("tr", null, h("td.empty", { colspan: headers.length }, emptyText))];
  return h("div.table-wrap", null, h("table", null, h("thead", null, head), h("tbody", null, body)));
}

/** Karte mit Überschrift, optionalem Untertitel und Inhalt. */
export function card(title, subtitle, ...content) {
  return h("section.card", null,
    title || subtitle ? h("div.card-head", null, title && h("h2", null, title), subtitle && h("span.muted", null, subtitle)) : null,
    content,
  );
}

/** Kennzahl-Kachel; mit href klickbar. */
export function tile(label, value, sub = null, href = null) {
  const el = h(`div.tile${href ? ".link" : ""}`, null,
    h("div.label", null, label), h("div.value", null, value), sub && h("div.sub", null, sub));
  if (href) el.addEventListener("click", () => { location.hash = href; });
  return el;
}

/** Schlüssel-Wert-Liste (dl). pairs: [[Begriff, Wert], ...]; leere Werte entfallen. */
export function kv(pairs) {
  return h("dl.kv", null, pairs.filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => [h("dt", null, k), h("dd", null, v)]));
}
