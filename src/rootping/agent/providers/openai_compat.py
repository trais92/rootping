"""OpenAI-kompatible Anbieter: DeepSeek, Gemini, Mistral, Groq, OpenRouter, Ollama (ADR-018).

Diese Dienste bieten dieselbe Schnittstelle „Chat Completions“ an
(``POST {base_url}/chat/completions``). RootPing spricht sie direkt mit der
Standardbibliothek an (``urllib.request``), ohne zusätzliches SDK: Es braucht
nur eine Anfrage, Werkzeuge und eine JSON-Antwort. Ein Proxy aus
``HTTPS_PROXY`` wird wie üblich benutzt.

Unterschiede zu Claude, die dieses Modul ausgleicht:

- Werkzeuge stehen unter ``tools[].function`` mit ``parameters``; erlaubtes
  ``null`` wird als ``anyOf`` geschrieben, weil nicht jeder Dienst eine Liste
  von Typen versteht. ``strict`` entfällt.
- Werkzeug-Eingaben kommen als JSON-Text. Unlesbares JSON geht als Fehler an
  das Modell zurück, statt die Diagnose abzubrechen.
- Das Schema der Antwort steht immer auch im System-Prompt, denn nicht jedes
  Modell kann ``response_format = json_schema``, und manche Dienste (z. B.
  Groq) erlauben es nicht zusammen mit Werkzeugen. Lehnt ein Dienst die
  Anfrage deshalb ab (HTTP 400), fragt das Modul einmal ohne
  ``response_format`` nach. Geprüft wird die Antwort in jedem Fall mit Pydantic.
- Gratis-Stufen haben enge Limits. Bei HTTP 429 (oder 503) wartet das Modul
  so lange, wie der Dienst in ``Retry-After`` sagt (sonst 10, 20, 40 … s) und
  versucht es bis zu :data:`MAX_RETRIES` Mal erneut.
"""

import json
import os
import platform
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rootping.agent.providers.base import ProviderError, TokenUsage, ToolResult, ToolUse, Turn
from rootping.agent.settings import AgentSettings, ProviderPreset

MAX_RETRIES = 4
"""So oft wird eine Anfrage nach „zu viele Anfragen“ wiederholt."""

MAX_TIMEOUT_RETRIES = 2
"""So oft wird eine Anfrage nach einer Zeitüberschreitung wiederholt."""

MAX_WAIT_SECONDS = 120.0
"""Höchstens so lange wird vor einer Wiederholung gewartet."""

ANSWER_INSTRUCTION = (
    "\n\n## Answer schema\n\nWhen you give your final diagnosis, reply with exactly one "
    "JSON object (no Markdown, no other text) that matches this JSON schema:\n\n{schema}"
)
"""Zusatz zum System-Prompt: das Schema der Antwort als Text."""

_EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}
"""``[agent] effort`` → ``reasoning_effort`` (mehr als ``high`` kennen diese Dienste nicht)."""


@dataclass(frozen=True)
class HttpResponse:
    """Antwort einer HTTP-Anfrage.

    Attributes:
        status: HTTP-Status.
        headers: Kopfzeilen, Namen klein geschrieben.
        body: Inhalt als Text.
    """

    status: int
    headers: dict[str, str]
    body: str


Transport = Callable[[str, bytes, dict[str, str], float], HttpResponse]
"""Schickt ``POST url`` mit Inhalt, Kopfzeilen und Zeitlimit (Tests ersetzen es)."""


def urllib_post(url: str, data: bytes, headers: dict[str, str], timeout: float) -> HttpResponse:
    """:data:`Transport` mit ``urllib.request``; HTTP-Fehler werden zur normalen Antwort.

    Raises:
        OSError: Keine Verbindung (``urllib.error.URLError`` ist ein ``OSError``).
    """
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return HttpResponse(
                response.status,
                {k.lower(): v for k, v in response.headers.items()},
                response.read().decode("utf-8", "replace"),
            )
    except urllib.error.HTTPError as err:
        return HttpResponse(
            err.code,
            {k.lower(): v for k, v in err.headers.items()},
            err.read().decode("utf-8", "replace"),
        )


_STOPS = {
    "tool_calls": "tool_use",
    "stop": "end",
    "length": "max_tokens",
    "content_filter": "refusal",
}


def portable_schema(schema: Any) -> Any:
    """Schreibt ``"type": ["x", "null"]`` als ``anyOf`` um und entfernt ``null`` aus ``enum``.

    Strikte Claude-Werkzeuge erlauben ``null`` über eine Typliste; manche
    OpenAI-kompatiblen Dienste (z. B. Gemini) lehnen das ab.
    """
    if isinstance(schema, list):
        return [portable_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out = {key: portable_schema(value) for key, value in schema.items()}
    kind = out.get("type")
    if isinstance(kind, list) and "null" in kind:
        rest = [k for k in kind if k != "null"]
        inner = {k: v for k, v in out.items() if k not in ("type", "description")}
        inner["type"] = rest[0] if len(rest) == 1 else rest
        if "enum" in inner:
            inner["enum"] = [v for v in inner["enum"] if v is not None]
        result: dict[str, Any] = {"anyOf": [inner, {"type": "null"}]}
        if "description" in out:
            result["description"] = out["description"]
        return result
    return out


def tool_definitions(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Werkzeuge aus ``Toolbox.definitions`` im Format von Chat Completions."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": portable_schema(t["input_schema"]),
            },
        }
        for t in tools
    ]


@dataclass
class OpenAICompatibleProvider:
    """Ein Dienst mit Chat-Completions-Schnittstelle.

    Attributes:
        name: Kurzname wie in ``[agent] provider``.
        preset: Feste Angaben zum Anbieter.
        settings: Abschnitt ``[agent]``.
        transport: Schickt die HTTP-Anfragen (Tests ersetzen es).
        sleep: Warten vor einer Wiederholung (Tests ersetzen es).
    """

    name: str
    preset: ProviderPreset
    settings: AgentSettings
    transport: Transport = urllib_post
    sleep: Callable[[float], None] = time.sleep

    @property
    def sdk(self) -> str:
        """Schnittstelle und Python-Version (es gibt kein SDK des Anbieters)."""
        return f"chat-completions urllib (Python {platform.python_version()})"

    @property
    def base_url(self) -> str:
        """Adresse der Schnittstelle (``[agent] base_url`` oder die des Anbieters)."""
        return (self.settings.base_url or self.preset.base_url).rstrip("/")

    @property
    def key_env(self) -> str:
        """Umgebungsvariable mit dem Schlüssel; leer = kein Schlüssel nötig."""
        return self.settings.api_key_env or self.preset.api_key_env

    def check_key(self) -> str | None:
        """Gibt den Schlüssel zurück (``None``, wenn keiner nötig ist).

        Raises:
            ProviderError: Die Umgebungsvariable ist nicht gesetzt; mit Abhilfe.
        """
        if not self.key_env:
            return None
        key = os.environ.get(self.key_env, "").strip()
        if not key:
            raise ProviderError(
                f"Kein Schlüssel für {self.preset.label}: Umgebungsvariable {self.key_env} "
                f"setzen. Einen Schlüssel gibt es unter {self.preset.key_url} "
                "(docs/agent.md, Anbieter)."
            )
        return key

    def start(
        self,
        *,
        model: str,
        system: str,
        first_message: str,
        tools: list[dict[str, Any]],
        answer_schema: dict[str, Any],
    ) -> OpenAICompatibleChat:
        """Beginnt ein Gespräch (siehe :class:`~rootping.agent.providers.base.Provider`)."""
        key = self.check_key()
        headers = {"Content-Type": "application/json", "User-Agent": "rootping"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        system_text = system + ANSWER_INSTRUCTION.format(
            schema=json.dumps(answer_schema, separators=(",", ":"))
        )
        request: dict[str, Any] = {
            "model": model,
            "max_tokens": self.settings.effective_max_tokens,
            "tools": tool_definitions(tools),
        }
        if self.preset.effort:
            request["reasoning_effort"] = _EFFORT[self.settings.effort]
        response_format = self.settings.response_format if self.preset.json_with_tools else "none"
        match response_format:
            case "json_schema":
                request["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "diagnosis", "schema": answer_schema},
                }
            case "json_object":
                request["response_format"] = {"type": "json_object"}
            case "none":
                pass
        return OpenAICompatibleChat(
            transport=self.transport,
            timeout=self.settings.timeout_seconds,
            url=f"{self.base_url}/chat/completions",
            headers=headers,
            request=request,
            messages=[
                {"role": "system", "content": system_text},
                {"role": "user", "content": first_message},
            ],
            label=self.preset.label,
            sleep=self.sleep,
        )


@dataclass
class OpenAICompatibleChat:
    """Ein Gespräch über Chat Completions.

    Attributes:
        transport: Schickt die HTTP-Anfragen.
        timeout: Zeitlimit pro Anfrage in Sekunden.
        url: Volle Adresse von ``/chat/completions``.
        headers: Kopfzeilen (Schlüssel).
        request: Feste Teile jeder Anfrage.
        messages: Verlauf im Format von Chat Completions.
        label: Name des Anbieters für Meldungen.
        sleep: Warten vor einer Wiederholung.
        waited_seconds: Wie lange insgesamt wegen Limits gewartet wurde.
        json_mode_dropped: Ob der Dienst ``response_format`` abgelehnt hat und
            ohne weitergefragt wird.
    """

    transport: Transport
    timeout: float
    url: str
    headers: dict[str, str]
    request: dict[str, Any]
    messages: list[dict[str, Any]]
    label: str
    sleep: Callable[[float], None] = time.sleep
    waited_seconds: float = field(default=0.0)
    json_mode_dropped: bool = field(default=False)

    def send(self, *, force_answer: bool) -> Turn:
        """Stellt die nächste Anfrage; ``force_answer`` setzt ``tool_choice = none``."""
        body = {**self.request, "messages": self.messages}
        if force_answer:
            body["tool_choice"] = "none"
        data = self._post(body)
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as err:
            raise ProviderError(f"Unerwartete Antwort von {self.label}: {data!r:.300}") from err
        calls = message.get("tool_calls") or []
        finish = choice.get("finish_reason")
        # Manche Dienste melden "stop", obwohl sie Werkzeuge aufrufen: entscheidend
        # ist, ob tool_calls da sind.
        stop = "tool_use" if calls else _STOPS.get(finish or "stop", "other")
        if calls:
            self.messages.append(
                {"role": "assistant", "content": message.get("content"), "tool_calls": calls}
            )
        return Turn(
            stop=stop,  # type: ignore[arg-type]  # Werte aus _STOPS
            tool_uses=[_tool_use(call) for call in calls],
            text=_text(message.get("content")),
            usage=_usage(data.get("usage") or {}),
            served_model=data.get("model"),
            detail=None if stop != "other" else str(finish),
        )

    def add_results(self, results: list[ToolResult], note: str | None) -> None:
        """Je Ergebnis eine Nachricht mit Rolle ``tool``, der Hinweis als eigene Nachricht."""
        for r in results:
            text = f"ERROR: {r.text}" if r.is_error else r.text
            self.messages.append({"role": "tool", "tool_call_id": r.tool_use.id, "content": text})
        if note:
            self.messages.append({"role": "user", "content": note})

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        """Schickt die Anfrage; wartet bei 429/503 und versucht es erneut."""
        data = json.dumps(body).encode()
        timeouts = limited = 0
        while True:  # endet: jede Wiederholung zählt gegen ein eigenes Höchstmaß
            try:
                response = self.transport(self.url, data, self.headers, self.timeout)
            except OSError as err:
                # Zeitüberschreitung oder abgebrochene Verbindung (überlasteter Dienst,
                # Router, Virenscanner): mit kurzer Pause bis zu zweimal neu versuchen.
                if _transient(err) and timeouts < MAX_TIMEOUT_RETRIES:
                    timeouts += 1
                    self.sleep(2.0 * timeouts)
                    continue
                raise ProviderError(
                    f"Keine Verbindung zu {self.label} ({self.url}): {err}"
                ) from err
            if response.status in (429, 503) and limited < MAX_RETRIES:
                wait = _retry_after(response, limited)
                limited += 1
                self.waited_seconds += wait
                self.sleep(wait)
                continue
            if response.status == 400 and "response_format" in body:  # höchstens einmal
                # Manche Dienste (z. B. Groq) erlauben JSON-Modus nicht zusammen mit
                # Werkzeugen. Dann ohne response_format weiter, für den Rest des
                # Gesprächs: Das Schema steht ohnehin im System-Prompt.
                self.request.pop("response_format", None)
                self.json_mode_dropped = True
                body = {k: v for k, v in body.items() if k != "response_format"}
                data = json.dumps(body).encode()
                continue
            if response.status >= 400:
                raise ProviderError(_status_text(self.label, response))
            try:
                parsed = json.loads(response.body)
            except ValueError as err:
                raise ProviderError(f"Antwort von {self.label} ist kein JSON.") from err
            if not isinstance(parsed, dict):
                raise ProviderError(f"Antwort von {self.label} ist kein JSON-Objekt.")
            return parsed


def _transient(err: OSError) -> bool:
    """Ob ein Verbindungsfehler vorübergehend sein kann (Zeitüberschreitung, Abbruch)."""
    reason = getattr(err, "reason", err)
    if isinstance(reason, (TimeoutError, ConnectionResetError, ConnectionAbortedError)):
        return True
    text = str(err).lower()
    return any(
        marker in text
        for marker in ("timed out", "10054", "10053", "forcibly closed", "connection reset")
    )


def _retry_after(response: HttpResponse, attempt: int) -> float:
    """Wartezeit aus ``Retry-After`` (Sekunden), sonst 10, 20, 40 … s; höchstens 120 s."""
    header = response.headers.get("retry-after", "")
    try:
        wait = float(header)
    except ValueError:
        wait = 10.0 * 2**attempt
    return max(1.0, min(wait, MAX_WAIT_SECONDS))


def _status_text(label: str, response: HttpResponse) -> str:
    """Verständliche Meldung zu einem HTTP-Fehler des Dienstes."""
    message = _error_message(response.body)
    match response.status:
        case 401 | 403:
            hint = "Schlüssel prüfen"
        case 402:
            hint = "kein Guthaben oder Tarif ohne API-Zugang beim Anbieter"
        case 404:
            hint = "Modellname oder base_url prüfen"
        case 429:
            hint = "Limit der Gratis-Stufe erreicht, später erneut versuchen"
        case 400:
            hint = 'der Dienst lehnt die Anfrage ab; ggf. [agent] response_format = "json_object"'
        case _:
            hint = "später erneut versuchen"
    return f"Fehler von {label} ({response.status}, {hint}): {message}"


def _error_message(body: str) -> str:
    """Fehlertext aus der Antwort; manche Dienste (Gemini) schicken eine Liste von Fehlern."""
    try:
        parsed: Any = json.loads(body)
    except ValueError:
        return body.strip()[:1000]
    if isinstance(parsed, list) and parsed:
        parsed = parsed[0]
    error = parsed.get("error", parsed) if isinstance(parsed, dict) else parsed
    message = error.get("message", error) if isinstance(error, dict) else error
    return " ".join(str(message).split())[:1000]


def _tool_use(call: dict[str, Any]) -> ToolUse:
    """Werkzeugaufruf aus der Antwort; unlesbare Eingaben werden als Fehler vermerkt."""
    function = call.get("function") or {}
    call_id, name = call.get("id", ""), function.get("name", "")
    raw = function.get("arguments") or "{}"
    try:
        arguments = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError as err:
        return ToolUse(call_id, name, {}, f"invalid JSON: {err}")
    if not isinstance(arguments, dict):
        return ToolUse(call_id, name, {}, "arguments must be a JSON object")
    return ToolUse(call_id, name, arguments)


def _text(content: Any) -> str:
    """Text der Antwort; manche Dienste schicken eine Liste von Teilen statt eines Strings.

    Ein Codeblock (```json … ```) um das JSON wird entfernt.
    """
    if isinstance(content, list):
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    text = str(content or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0].strip()
    return text


def _usage(usage: dict[str, Any]) -> TokenUsage:
    """Tokens; aus dem Cache gelesene Eingabe (falls gemeldet) getrennt gezählt."""
    prompt = int(usage.get("prompt_tokens") or 0)
    details = usage.get("prompt_tokens_details") or {}
    cached = int(details.get("cached_tokens") or 0) if isinstance(details, dict) else 0
    # DeepSeek meldet den Cache-Anteil in einem eigenen Feld.
    cached = cached or int(usage.get("prompt_cache_hit_tokens") or 0)
    return TokenUsage(
        input=max(prompt - cached, 0),
        cache_read=cached,
        output=int(usage.get("completion_tokens") or 0),
    )
