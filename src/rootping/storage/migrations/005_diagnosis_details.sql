-- Migration 005: Spalte details für Diagnosen des KI-Agenten (Sprint 5).
-- Beschreibung: docs/datenmodell.md, Inhalt: docs/agent.md („Was gespeichert wird“).
-- Nur eine neue Spalte mit Standardwert: vorhandene Diagnosen bleiben unverändert.

-- Wie eine Agent-Diagnose entstand: Werkzeugaufrufe, Tokens nach Art (Cache),
-- Gründlichkeit, Version von Prompt und SDK. Bei den Regeln bleibt sie '{}'.
ALTER TABLE diagnoses ADD COLUMN details TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(details));
