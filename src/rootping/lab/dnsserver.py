"""Kleiner DNS-Server für das Labor: beantwortet Anfragen selbst oder leitet sie weiter.

Läuft im Labor zweimal (``docs/labor.md``):

- im Namespace ``dns`` als „öffentlicher“ DNS-Server, der jede A-Anfrage mit
  einer festen Adresse beantwortet (``--answer``),
- im Namespace ``router`` als DNS-Weiterleitung wie in einem Heimrouter
  (``--forward``): Anfrage an den DNS-Server weitergeben, Antwort zurückgeben.
  Kommt von dort keine Antwort, antwortet auch die Weiterleitung nicht; der
  Client sieht dann ein Timeout, wie bei einem echten Router.

Gebaut auf ``dnspython`` (ohnehin eine Abhängigkeit von RootPing), damit das
Labor keine weiteren Programme wie ``dnsmasq`` braucht.

Aufruf (vom Labor, nicht von Hand)::

    python -m rootping.lab.dnsserver --listen 10.20.3.53 --answer 10.20.1.10
    python -m rootping.lab.dnsserver --listen 10.10.1.1 --forward 10.20.3.53
"""

import argparse
import logging
import socketserver
from collections.abc import Callable

import dns.exception
import dns.message
import dns.query
import dns.rdata
import dns.rdataclass
import dns.rdatatype

log = logging.getLogger(__name__)

PORT = 53
FORWARD_TIMEOUT_S = 2.0
"""So lange wartet die Weiterleitung auf den DNS-Server."""

Upstream = Callable[[dns.message.Message, str, float], dns.message.Message]
"""Signatur von ``dns.query.udp`` (Anfrage, Server, Timeout); Tests setzen eine Fälschung ein."""


def _udp(query: dns.message.Message, server: str, timeout: float) -> dns.message.Message:
    """Schickt eine Anfrage per UDP an ``server`` (Port 53) und gibt die Antwort zurück."""
    return dns.query.udp(query, server, timeout=timeout, port=PORT)


def answer(wire: bytes, address: str) -> bytes:
    """Beantwortet eine Anfrage selbst: jede A-Anfrage mit ``address``, TTL 0.

    TTL 0, damit kein Zwischenspeicher die Antwort aufhebt und jede Messung den
    Server wirklich fragt.

    Args:
        wire: Die Anfrage im DNS-Format.
        address: IPv4-Adresse für die Antwort.

    Returns:
        Die Antwort im DNS-Format.
    """
    query = dns.message.from_wire(wire)
    response = dns.message.make_response(query)
    for question in query.question:
        if question.rdtype == dns.rdatatype.A:
            rrset = response.find_rrset(
                response.answer,
                question.name,
                dns.rdataclass.IN,
                dns.rdatatype.A,
                create=True,
            )
            rrset.add(dns.rdata.from_text(dns.rdataclass.IN, dns.rdatatype.A, address), ttl=0)
    return response.to_wire()


def forward(
    wire: bytes, upstream: str, timeout: float = FORWARD_TIMEOUT_S, send: Upstream = _udp
) -> bytes | None:
    """Leitet eine Anfrage an ``upstream`` weiter.

    Args:
        wire: Die Anfrage im DNS-Format.
        upstream: IPv4-Adresse des DNS-Servers.
        timeout: Wartezeit auf die Antwort in Sekunden.
        send: Funktion, die die Anfrage schickt (Standard: UDP).

    Returns:
        Die Antwort im DNS-Format oder ``None``, wenn keine kam (dann wird nicht geantwortet).
    """
    query = dns.message.from_wire(wire)
    try:
        response = send(query, upstream, timeout)
    except (dns.exception.DNSException, OSError) as err:
        log.info("Weiterleitung an %s ohne Antwort: %s", upstream, err)
        return None
    response.id = query.id
    return response.to_wire()


def make_server(listen: str, handle: Callable[[bytes], bytes | None]) -> socketserver.UDPServer:
    """Erzeugt einen UDP-Server auf ``listen``:53, der jede Anfrage mit ``handle`` beantwortet.

    Jede Anfrage läuft in einem eigenen Thread, damit eine langsame Weiterleitung
    die nächste Anfrage nicht aufhält.

    Args:
        listen: IPv4-Adresse, auf der der Server lauscht.
        handle: Bekommt die Anfrage, gibt die Antwort zurück oder ``None`` (keine Antwort).
    """

    class Handler(socketserver.BaseRequestHandler):
        """Beantwortet ein einzelnes UDP-Paket."""

        def handle(self) -> None:
            """Liest die Anfrage, ruft ``handle`` auf und schickt die Antwort zurück."""
            data, sock = self.request
            try:
                reply = handle(data)
            except dns.exception.DNSException as err:
                log.info("Ungültige Anfrage verworfen: %s", err)
                return
            if reply is not None:
                sock.sendto(reply, self.client_address)

    socketserver.ThreadingUDPServer.daemon_threads = True
    return socketserver.ThreadingUDPServer((listen, PORT), Handler)


def main(argv: list[str] | None = None) -> None:
    """Startet den Server mit den Argumenten der Kommandozeile und läuft bis zum Abbruch."""
    parser = argparse.ArgumentParser(description="DNS-Server für das RootPing-Labor")
    parser.add_argument("--listen", required=True, help="eigene IPv4-Adresse")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--answer", help="jede A-Anfrage mit dieser Adresse beantworten")
    mode.add_argument("--forward", help="Anfragen an diesen DNS-Server weiterleiten")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    if args.answer:
        address: str = args.answer
        server = make_server(args.listen, lambda wire: answer(wire, address))
    else:
        upstream: str = args.forward
        server = make_server(args.listen, lambda wire: forward(wire, upstream))
    log.info("DNS-Server läuft auf %s:%d", args.listen, PORT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
