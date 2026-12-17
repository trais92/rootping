r"""Anbieter und Schlüssel aus der Weboberfläche (Seite „Settings“) speichern.

Wer RootPing als Exe ausprobiert, soll keinen Befehl tippen müssen, um einen
Schlüssel zu hinterlegen. Die Seite „Settings“ schreibt darum Anbieter und
Schlüssel in eine kleine Datei im Benutzerprofil, neben ``config.toml``:

- Windows: ``%LOCALAPPDATA%\rootping\agent-keys.json``
- Linux: ``~/.config/rootping/agent-keys.json`` (nur für den eigenen Benutzer lesbar)

Die Datei liegt nie im Repository. Beim Start (:func:`apply`) kommen die
Schlüssel in die Umgebungsvariablen des Prozesses, also genau dorthin, wo die
Anbieter sie ohnehin suchen (``docs/agent.md``). Eine schon gesetzte
Umgebungsvariable gewinnt; so bleibt ``setx GEMINI_API_KEY …`` wie bisher gültig.

Die Weboberfläche bekommt Schlüssel nie zurück, nur „hinterlegt ja/nein“ und
die letzten vier Zeichen (:func:`describe`).
"""

import json
import logging
import os
from pathlib import Path
from typing import Any

import platformdirs

from rootping.agent.settings import PRESETS, AgentSettings

log = logging.getLogger(__name__)

FILE_NAME = "agent-keys.json"
MAX_KEY_LENGTH = 400


def default_path() -> Path:
    """Gibt den Pfad der Schlüsseldatei zurück (Ordner von ``config.toml``)."""
    return Path(platformdirs.user_config_dir("rootping", appauthor=False)) / FILE_NAME


def load(path: Path | None = None) -> dict[str, Any]:
    """Liest die Datei; fehlt sie oder ist sie kaputt, gibt es ein leeres Ergebnis.

    Returns:
        ``{"provider": str | None, "keys": {Umgebungsvariable: Schlüssel}}``.
    """
    path = path or default_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"provider": None, "keys": {}}
    except (OSError, ValueError) as err:
        log.warning("Schlüsseldatei %s nicht lesbar: %s", path, err)
        return {"provider": None, "keys": {}}
    provider = data.get("provider")
    keys = data.get("keys") if isinstance(data.get("keys"), dict) else {}
    return {
        "provider": provider if provider in PRESETS else None,
        "keys": {str(k): str(v) for k, v in keys.items() if isinstance(v, str) and v},
    }


def save(provider: str, key: str | None, path: Path | None = None) -> None:
    """Merkt sich den Anbieter und (falls angegeben) seinen Schlüssel.

    Args:
        provider: Name aus ``PRESETS``.
        key: Neuer Schlüssel; ``None`` = bisherigen behalten, ``""`` = löschen.
        path: Andere Datei (Tests).

    Raises:
        ValueError: Unbekannter Anbieter oder unplausibler Schlüssel.
    """
    if provider not in PRESETS:
        raise ValueError(f"Unbekannter Anbieter {provider!r}.")
    path = path or default_path()
    data = load(path)
    data["provider"] = provider
    env = PRESETS[provider].api_key_env
    if key is not None and env:
        key = key.strip()
        if len(key) > MAX_KEY_LENGTH or any(c.isspace() for c in key):
            raise ValueError("Der Schlüssel sieht nicht gültig aus (Leerzeichen oder zu lang).")
        if key:
            data["keys"][env] = key
            os.environ[env] = key
        else:
            data["keys"].pop(env, None)
            os.environ.pop(env, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    if os.name != "nt":
        tmp.chmod(0o600)
    tmp.replace(path)


def apply(agent: AgentSettings, path: Path | None = None) -> AgentSettings:
    """Übernimmt gespeicherte Schlüssel in die Umgebung und den gespeicherten Anbieter.

    Args:
        agent: ``[agent]`` aus der Konfiguration.
        path: Andere Datei (Tests).

    Returns:
        ``agent``, bei gespeichertem Anbieter mit diesem (und dessen Standardmodell).
    """
    data = load(path)
    for env, key in data["keys"].items():
        os.environ.setdefault(env, key)
    provider = data["provider"]
    if provider and provider != agent.provider:
        return agent.model_copy(
            update={"provider": provider, "model": "", "base_url": "", "api_key_env": ""}
        )
    return agent


def describe(agent: AgentSettings) -> dict[str, Any]:
    """Zustand für die Seite „Settings“: Anbieter zur Auswahl, ohne Schlüssel im Klartext."""
    providers = []
    for name, preset in PRESETS.items():
        key = os.environ.get(preset.api_key_env, "") if preset.api_key_env else ""
        providers.append(
            {
                "name": name,
                "label": preset.label,
                "free": preset.free,
                "model": preset.model,
                "key_url": preset.key_url,
                "key_env": preset.api_key_env,
                "needs_key": bool(preset.api_key_env),
                "has_key": bool(key),
                "key_hint": f"…{key[-4:]}" if len(key) >= 8 else ("set" if key else ""),
            }
        )
    try:
        model = agent.resolved_model()
    except ValueError:
        model = ""
    return {"provider": agent.provider, "model": model, "providers": providers}
