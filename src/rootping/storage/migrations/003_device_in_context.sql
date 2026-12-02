-- Migration 003: Gerät und eigene IP gehören zum Netzwerk-Kontext (Wunsch von Kai, 01.12.2026).
-- Beschreibung: docs/datenmodell.md (network_contexts) und docs/netzwerk.md.
--
-- SQLite kann eine UNIQUE-Bedingung nicht ändern. Deshalb wird die Tabelle nach
-- dem offiziellen Verfahren neu aufgebaut (neue Tabelle, Daten kopieren, alte
-- löschen, umbenennen). Die Verweise aus measurements, events und incidents
-- bleiben gültig, weil die IDs gleich bleiben. storage schaltet dafür die
-- Fremdschlüssel-Prüfung kurz ab und prüft danach alle Verweise
-- (PRAGMA foreign_key_check), bevor die Migration gilt.
-- Alte Zeilen bekommen host = '' und local_ip = '' (unbekannt).

CREATE TABLE network_contexts_new (
    id         INTEGER PRIMARY KEY,
    gateway    TEXT NOT NULL,                             -- Heimrouter, auch bei aktivem VPN
    interface  TEXT NOT NULL,                             -- Netzwerkkarte zum Heimrouter
    vpn        TEXT NOT NULL DEFAULT '',                  -- VPN-Adapter oder leer
    host       TEXT NOT NULL DEFAULT '',                  -- Rechnername, z. B. LAPTOP-ABC
    local_ip   TEXT NOT NULL DEFAULT '',                  -- eigene IPv4-Adresse zum Router
    first_seen TEXT NOT NULL,
    UNIQUE (gateway, interface, vpn, host, local_ip)
) STRICT;

INSERT INTO network_contexts_new (id, gateway, interface, vpn, first_seen)
    SELECT id, gateway, interface, vpn, first_seen FROM network_contexts;

DROP TABLE network_contexts;
ALTER TABLE network_contexts_new RENAME TO network_contexts;
