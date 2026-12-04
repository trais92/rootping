"""Last für das Szenario ``bufferbloat``: ein Upload vom Client zu einer Senke.

Ein dauerhafter TCP-Upload füllt die Warteschlange einer langsamen Leitung,
und jedes andere Paket (z. B. ein Ping) muss hinten anstehen. Genau das passiert
zu Hause, wenn ein Cloud-Backup oder ein Stream den Upload auslastet. TCP passt
sein Tempo an die Leitung an und hält die Warteschlange dabei voll; ein
UDP-Strom würde stattdessen vor allem Pakete verwerfen.

Aufruf (vom Labor, nicht von Hand)::

    python -m rootping.lab.traffic sink --listen 10.20.1.10 --port 5001
    python -m rootping.lab.traffic upload --to 10.20.1.10 --port 5001
"""

import argparse
import logging
import socket
import time

log = logging.getLogger(__name__)

CHUNK_BYTES = 64 * 1024
RETRY_S = 1.0
"""Wartezeit vor einem neuen Verbindungsversuch, falls die Senke (noch) nicht erreichbar ist."""


def sink(listen: str, port: int) -> None:
    """Nimmt Verbindungen an und verwirft alle Daten (läuft bis zum Abbruch)."""
    with socket.create_server((listen, port)) as server:
        log.info("Senke läuft auf %s:%d", listen, port)
        while True:
            conn, _ = server.accept()
            with conn:
                while conn.recv(CHUNK_BYTES):
                    pass


def upload(to: str, port: int) -> None:
    """Sendet ohne Pause Daten an die Senke; nach einem Abbruch wird neu verbunden."""
    data = b"\0" * CHUNK_BYTES
    while True:
        try:
            with socket.create_connection((to, port), timeout=10) as conn:
                log.info("Upload zu %s:%d läuft", to, port)
                while True:
                    conn.sendall(data)
        except OSError as err:
            log.info("Upload unterbrochen (%s), neuer Versuch", err)
            time.sleep(RETRY_S)


def main(argv: list[str] | None = None) -> None:
    """Startet Senke oder Upload mit den Argumenten der Kommandozeile."""
    parser = argparse.ArgumentParser(description="Last für das RootPing-Labor")
    sub = parser.add_subparsers(dest="mode", required=True)
    p_sink = sub.add_parser("sink", help="Daten annehmen und verwerfen")
    p_sink.add_argument("--listen", required=True)
    p_sink.add_argument("--port", type=int, required=True)
    p_up = sub.add_parser("upload", help="ohne Pause Daten senden")
    p_up.add_argument("--to", required=True)
    p_up.add_argument("--port", type=int, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        if args.mode == "sink":
            sink(args.listen, args.port)
        else:
            upload(args.to, args.port)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
