"""Einstiegspunkt der Windows-Exe (``rootping.exe``, gebaut mit PyInstaller).

Ohne Argumente (Doppelklick) startet die Exe ``rootping start``: Messdienst
und Weboberfläche zusammen, der Browser öffnet sich. Mit Argumenten verhält
sie sich wie der Befehl ``rootping`` (z. B. ``rootping.exe check``).

Beim Doppelklick schließt Windows das Fenster sofort, wenn das Programm endet.
Damit eine Fehlermeldung lesbar bleibt, wartet die Exe dann auf Enter.

Bauen: ``docs/windows-exe.md``.
"""

import sys

from rootping.cli import app


def main() -> None:
    """Startet die CLI; ohne Argumente mit ``start``."""
    # In eine Datei oder Pipe umgeleitet, schreibt Windows in der ANSI-Codepage;
    # Zeichen wie „→“ würden dann abstürzen. Lieber ersetzen als abbrechen.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")
    double_click = len(sys.argv) == 1
    if double_click:
        sys.argv.append("start")
    code = 0
    try:
        app(prog_name="rootping")
    except SystemExit as exit_:
        code = exit_.code if isinstance(exit_.code, int) else 1
    except Exception as err:  # letzte Rettung, damit das Fenster offen bleibt
        sys.stderr.write(f"Unerwarteter Fehler: {err!r}\n")
        code = 1
    if double_click and code != 0:
        input("\nRootPing wurde beendet. Fenster schließen mit Enter.")
    sys.exit(code)


if __name__ == "__main__":
    main()
