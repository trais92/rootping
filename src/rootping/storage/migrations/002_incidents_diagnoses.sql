-- Migration 002: Störungen (incidents) und Diagnosen (diagnoses) für Sprint 2.
-- Beschreibung aller Spalten: docs/datenmodell.md, Ablauf: docs/erkennung.md
-- Nur neue Tabellen und ein zusätzlicher Index: vorhandene Messungen bleiben unverändert.

-- Eine erkannte Störung. Pro Netzwerk-Kontext ist höchstens eine gleichzeitig offen.
-- Die Spalte lab_run_id aus dem Datenmodell kommt erst mit dem Störungslabor
-- (eigene Migration), weil es die Tabelle lab_runs noch nicht gibt.
CREATE TABLE incidents (
    id         INTEGER PRIMARY KEY,
    start_ts   TEXT NOT NULL,                             -- erste auffällige Runde des Auslösers
    end_ts     TEXT,                                      -- leer, solange die Störung andauert
    end_reason TEXT,                                      -- resolved, gap, network_change, service_stop
    trigger    TEXT NOT NULL CHECK (json_valid(trigger)), -- was die Erkennung ausgelöst hat
    context_id INTEGER REFERENCES network_contexts (id),  -- leer = ohne Netz
    CHECK ((end_ts IS NULL) = (end_reason IS NULL))
) STRICT;

CREATE INDEX idx_incidents_start ON incidents (start_ts);

-- Zeitfenster über alle Messarten (Diagnose, rootping status): ohne diesen Index
-- müsste SQLite jedes Mal die ganze Tabelle lesen.
CREATE INDEX idx_measurements_ts ON measurements (ts);

-- Diagnose zu einer Störung. Regeln (source = 'rules') und später der
-- Claude-Agent (source = 'agent') schreiben in dieselbe Tabelle, damit der
-- Vergleich eine einzige Abfrage ist (docs/datenmodell.md, Entscheidung 3).
-- Erlaubte Werte für source und layer prüft der Python-Code (Enums).
CREATE TABLE diagnoses (
    id             INTEGER PRIMARY KEY,
    incident_id    INTEGER NOT NULL REFERENCES incidents (id),
    source         TEXT NOT NULL,                         -- rules oder agent
    layer          TEXT NOT NULL,                         -- heimnetz, provider, ziel, dns, keine_stoerung, unklar
    other_layers   TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(other_layers)),
    cause          TEXT NOT NULL,                         -- Ursache in einem Satz
    confidence     REAL CHECK (confidence BETWEEN 0 AND 1),
    evidence       TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(evidence)),
    recommendation TEXT NOT NULL,
    model          TEXT,                                  -- nur Agent
    tokens_in      INTEGER,                               -- nur Agent
    tokens_out     INTEGER,                               -- nur Agent
    cost_usd       REAL,                                  -- nur Agent
    duration_ms    INTEGER NOT NULL,
    created_ts     TEXT NOT NULL
) STRICT;

CREATE INDEX idx_diagnoses_incident ON diagnoses (incident_id);
