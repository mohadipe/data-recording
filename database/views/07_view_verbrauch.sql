-- ==============================================================================
-- View 7: verbrauch_view
-- Schema: verbrauch
-- Zweck: Berechnet den Periodenverbrauch je Zähler und Einheit.
--        Partitioniert zwingend nach (zaehler_id, einheit) und sortiert nach
--        (datum, id), damit Dual-Wärmemengenzähler (KWH und M3) niemals
--        gegenseitig verrechnet werden.
-- ==============================================================================

USE verbrauch;

CREATE OR REPLACE VIEW verbrauch.verbrauch_view AS
SELECT
    m.id AS id,
    m.zaehler_id AS zaehler_id,
    m.datum AS datum,
    m.wert AS wert,
    m.einheit AS einheit,
    z.geraete_nr AS geraete_nr,
    (
        m.wert - LAG(m.wert, 1, 0) OVER (
            PARTITION BY m.zaehler_id, m.einheit
            ORDER BY m.datum, m.id
        )
    ) AS verbrauch
FROM verbrauch.messwerte m
JOIN verbrauch.zaehler z ON m.zaehler_id = z.id;
