"""Eine kurze Einzelmessung für ``rootping lab check``, im Namespace des Clients.

Nutzt dieselben Funktionen wie der Messdienst (``rootping.net``) und gibt das
Ergebnis als eine Zeile aus, die ``rootping.lab.check`` liest:

- ``ping <ziel>``: Median von drei Echos in Millisekunden oder ``verloren``.
- ``dns <server>``: Antwortzeit in Millisekunden oder ``fehler <code>``.

Aufruf (vom Labor, nicht von Hand)::

    python -m rootping.lab.measure ping 10.20.1.10
"""

import asyncio
import statistics
import sys

from rootping.net import dns_query, icmp

ECHOES = 3
TIMEOUT_S = 2.0
QUERY = "example.com"


async def _ping(target: str) -> str:
    """Drei Echos, Median der Antworten."""
    rtts = [await icmp.echo(target, TIMEOUT_S) for _ in range(ECHOES)]
    received = [rtt for rtt in rtts if rtt is not None]
    return f"{statistics.median(received):.1f}" if received else "verloren"


async def _dns(server: str) -> str:
    """Eine DNS-Abfrage."""
    try:
        return f"{await dns_query.query(server, QUERY, TIMEOUT_S):.1f}"
    except dns_query.DnsQueryError as err:
        return f"fehler {err.code}"


def main(argv: list[str] | None = None) -> None:
    """Führt die Messung aus der Kommandozeile aus und schreibt das Ergebnis nach stdout."""
    kind, target = (argv if argv is not None else sys.argv[1:])[:2]
    result = asyncio.run(_ping(target) if kind == "ping" else _dns(target))
    sys.stdout.write(result + "\n")


if __name__ == "__main__":
    main()
