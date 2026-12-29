-- ==============================================================================
-- Migration 08: Paperless-ngx Depot-Sync (Bestandsquelle & Import-Log)
-- Schema: wertpapiere
-- Zweck: Erweitert 'wkn_bestand_datum' auf 6 Nachkommastellen und fügt die
--        Spalte 'quelle' hinzu. Legt 'paperless_import_log' für idempotente
--        Beleg-Erkennung (Consorsbank / Scalable Capital) an.
-- ==============================================================================

USE wertpapiere;

-- 1. Bestands-Präzision erweitern und Quelle ergänzen
ALTER TABLE wertpapiere.wkn_bestand_datum
    MODIFY COLUMN anteile DECIMAL(14, 6) NOT NULL,
    ADD COLUMN quelle VARCHAR(30) NOT NULL DEFAULT 'manual' AFTER anteile;

-- 2. Tracking-Tabelle für bereits verarbeitete Paperless-Belege anlegen
CREATE TABLE IF NOT EXISTS wertpapiere.paperless_import_log (
    id INT NOT NULL AUTO_INCREMENT,
    paperless_doc_id INT NOT NULL,
    entry_key VARCHAR(255) NOT NULL,
    doc_type VARCHAR(50) NOT NULL,
    wkn_id INT NULL,
    identifier VARCHAR(50) NULL,
    datum DATE NOT NULL,
    delta_anteile DECIMAL(14, 6) NULL,
    bestand_anteile DECIMAL(14, 6) NULL,
    invest_betrag DECIMAL(12, 2) NULL,
    status VARCHAR(30) NOT NULL,
    hinweis VARCHAR(500) NULL,
    imported_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_paperless_import_doc_entry (paperless_doc_id, entry_key),
    KEY idx_paperless_import_doc_id (paperless_doc_id),
    KEY idx_paperless_import_wkn_id (wkn_id),
    KEY idx_paperless_import_datum (datum),
    CONSTRAINT fk_paperless_import_etf FOREIGN KEY (wkn_id) REFERENCES wertpapiere.etf (id) ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
