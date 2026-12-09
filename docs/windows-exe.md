# Windows-Exe

`rootping.exe` ist RootPing als einzelne Datei für Windows: kein Python, kein uv,
keine Installation, keine Adminrechte. Gedacht zum Ausprobieren auf einem
fremden Rechner und zum Vorführen.

## Benutzen

- **Doppelklick** startet `rootping start`: Messdienst und Weboberfläche in einem
  Fenster, der Browser öffnet sich mit `http://127.0.0.1:8765/`. Erste Werte
  erscheinen nach etwa 10 Sekunden. Beenden: Fenster schließen oder Strg+C.
- **Mit Argumenten** verhält sich die Exe wie der Befehl `rootping`, z. B. in
  PowerShell `.\rootping.exe check` oder `.\rootping.exe analyze --since 7d`.

Konfiguration, Datenbank und Logs liegen an denselben Orten wie bei der
Installation mit uv (`rootping check` zeigt die Pfade). Eine Exe und eine
uv-Installation teilen sich also die Messdaten.

Windows SmartScreen kennt die unsignierte Exe nicht und warnt beim ersten
Start („Der Computer wurde durch Windows geschützt“). Weiter geht es über
„Weitere Informationen“ → „Trotzdem ausführen“.

## Was `start` macht

`rootping start` (`src/rootping/launcher.py`) startet die Weboberfläche in
einem Hintergrund-Thread und den Messdienst im Haupt-Thread. Zwei Sonderfälle:

| Fall | Verhalten |
|---|---|
| Ein anderer Messdienst schreibt schon in die Datenbank (neueste Messung jünger als zwei Messtakte, mindestens 30 s) | Nur die Oberfläche starten, damit keine doppelten Runden entstehen |
| Port 8765 belegt (z. B. `rootping web` läuft schon) | Die nächsten Ports bis 8774 probieren |
| Ping nicht erlaubt (nur Linux, siehe [ping.md](ping.md)) | Nur die Oberfläche mit den vorhandenen Daten |

## Bauen

Die Exe baut der Workflow `.github/workflows/exe.yml` auf einem Windows-Runner
bei jedem Push auf `main`, bei Pull Requests mit Code-Änderungen und von Hand
(Actions → „Windows-Exe“ → „Run workflow“). Das Ergebnis hängt am Lauf als
Artefakt `rootping-windows`.

Lokal unter Windows:

```powershell
uv sync --no-dev
uv run --no-sync --with pyinstaller==6.22.3 pyinstaller --noconfirm --clean --onefile --console `
  --name rootping --icon packaging/rootping.ico `
  --collect-data rootping --collect-submodules rootping packaging/rootping_exe.py
.\dist\rootping.exe
```

- `packaging/rootping_exe.py`: Einstiegspunkt, ohne Argumente `start`; hält
  das Fenster nach einem Fehler offen, damit die Meldung lesbar bleibt.
- `--collect-data rootping`: Weboberfläche (`web/static/`) und Migrationen
  (`storage/migrations/*.sql`) sind Paketdaten und kommen so mit in die Exe.
- `--onefile`: Die Exe entpackt sich bei jedem Start in einen temporären Ordner.
  Der Start dauert dadurch ein bis zwei Sekunden länger.
- `packaging/rootping.ico`: das Logo der Weboberfläche (`favicon.svg`) als Icon.
