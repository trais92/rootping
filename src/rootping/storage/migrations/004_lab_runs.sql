-- Migration 004: Laborläufe (lab_runs) für das Störungslabor (Sprint 4).
-- Beschreibung aller Spalten: docs/datenmodell.md, Ablauf: docs/labor.md
-- Nur eine neue Tabelle und eine neue, leere Spalte: vorhandene Daten bleiben unverändert.

-- Ein Laborlauf: welches Szenario lief, wann die Störung wirkte und welche
-- Ursache erwartet wird (Ground Truth). Im Labor schreibt jeder Lauf in eine
-- eigene Datenbank; in der normalen Mess-Datenbank bleibt die Tabelle leer.
CREATE TABLE lab_runs (
    id             INTEGER PRIMARY KEY,
    scenario       TEXT NOT NULL,                                      -- z. B. provider_verlust
    expected_layer TEXT NOT NULL,                                      -- erwartete Hauptursache
    expected_other TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(expected_other)),
    start_ts       TEXT NOT NULL,                                      -- Beginn der Störungsphase
    end_ts         TEXT NOT NULL,                                      -- Ende der Störungsphase
    params         TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(params)) -- Störungen, Phasen, Version
) STRICT;

-- Zu welchem Laborlauf eine Störung gehört (leer außerhalb des Labors).
ALTER TABLE incidents ADD COLUMN lab_run_id INTEGER REFERENCES lab_runs (id);
