# Störungslabor im Container: für Rechner ohne Linux, z. B. Windows mit Docker Desktop.
# Erklärung: docs/labor.md, Abschnitt „Mit Docker“; Entscheidung: ADR-016.
#
# Bauen (im Hauptordner des Repositorys):
#   docker build -f lab/Dockerfile -t rootping-lab .
# Starten (Beispiel; Ergebnisse landen im Ordner rootping-lab auf dem Rechner):
#   docker run --rm --privileged -v "${PWD}/rootping-lab:/root/rootping-lab" rootping-lab run all
#
# Der Container ist das Labor: Darin baut RootPing seine Namespaces wie unter
# Linux. --privileged braucht es, weil das Labor Netzwerk-Namespaces anlegt und
# netem setzt; das echte Netz des Rechners berührt es trotzdem nicht.

FROM python:3.14-slim

# iproute2 bringt ip und tc; mount und unshare sind schon da (util-linux).
RUN apt-get update \
    && apt-get install -y --no-install-recommends iproute2 git \
    && rm -rf /var/lib/apt/lists/*

# Gleiche uv-Version wie in CI (ci.yml).
RUN pip install --no-cache-dir uv==0.13.10

WORKDIR /app
COPY . .
RUN uv sync --locked --no-dev --python /usr/local/bin/python3.14

# Der Container ist schon vom Rechner getrennt: RootPing startet sich darin nicht
# noch einmal mit unshare neu (rootping/lab/runner.py, INSIDE_ENV).
ENV ROOTPING_LAB_INSIDE=1 \
    PATH="/app/.venv/bin:${PATH}"

ENTRYPOINT ["rootping", "lab"]
CMD ["check"]
