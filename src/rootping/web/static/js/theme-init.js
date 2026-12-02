// Setzt das gewählte Design (hell/dunkel) vor dem ersten Zeichnen.
// Ohne Wahl gilt die Systemeinstellung (siehe app.css).
try {
  const theme = localStorage.getItem("rootping-theme");
  if (theme === "light" || theme === "dark") {
    document.documentElement.dataset.theme = theme;
  }
} catch {
  // Speicher nicht verfügbar (z. B. privater Modus): Systemeinstellung gilt.
}
