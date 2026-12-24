-- ==============================================================================
-- View 2 (Bonus Tagesaggregation): view_waermepumpe_tages_cop
-- Schema: verbrauch
-- Zweck: Aggregiert die stündlichen eBUS-Messwerte der Wärmepumpe auf Tagesbasis.
--        Nutzt LEAD()-Stützstellen am Tagesübergang für lückenlose Zählerdeltas.
--        Berechnet die erzeugte Gesamtwärme als (Umweltertrag + Stromverbrauch).
--        Ermöglicht detaillierte Zeitreihen in Superset für COP und Außentemperatur.
-- ==============================================================================

USE verbrauch;

CREATE OR REPLACE VIEW verbrauch.view_waermepumpe_tages_cop AS
WITH tag_raw AS (
    SELECT
        CAST(zeitstempel AS DATE) AS datum,
        YEAR(zeitstempel) AS jahr,
        MONTH(zeitstempel) AS monat_nr,
        DAYOFMONTH(zeitstempel) AS tag_nr,
        COUNT(*) AS anzahl_messungen,
        ROUND(AVG(aussentemperatur), 2) AS aussentemperatur_avg,
        ROUND(MIN(aussentemperatur), 2) AS aussentemperatur_min,
        ROUND(MAX(aussentemperatur), 2) AS aussentemperatur_max,
        ROUND(AVG(vorlauf_temp), 2) AS vorlauf_temp_avg,
        ROUND(AVG(ruecklauf_temp), 2) AS ruecklauf_temp_avg,
        MIN(ertrag_heizen_kwh) AS min_ertrag_heizen,
        MAX(ertrag_heizen_kwh) AS max_ertrag_heizen,
        MIN(strom_heizen_kwh) AS min_strom_heizen,
        MAX(strom_heizen_kwh) AS max_strom_heizen,
        MIN(ertrag_warmwasser_kwh) AS min_ertrag_warmwasser,
        MAX(ertrag_warmwasser_kwh) AS max_ertrag_warmwasser,
        MIN(strom_warmwasser_kwh) AS min_strom_warmwasser,
        MAX(strom_warmwasser_kwh) AS max_strom_warmwasser,
        MIN(ertrag_gesamt_kwh) AS min_ertrag_gesamt,
        MAX(ertrag_gesamt_kwh) AS max_ertrag_gesamt,
        MIN(strom_gesamt_kwh) AS min_strom_gesamt,
        MAX(strom_gesamt_kwh) AS max_strom_gesamt,
        ROUND(AVG(cop_aktuell), 2) AS cop_aktuell_avg
    FROM verbrauch.waermepumpe_stundenwert
    GROUP BY
        CAST(zeitstempel AS DATE),
        YEAR(zeitstempel),
        MONTH(zeitstempel),
        DAYOFMONTH(zeitstempel)
),
tag_with_next AS (
    SELECT
        r.*,
        LEAD(r.datum) OVER (ORDER BY r.datum) AS next_datum,
        LEAD(r.min_ertrag_heizen) OVER (ORDER BY r.datum) AS next_min_ertrag_heizen,
        LEAD(r.min_strom_heizen) OVER (ORDER BY r.datum) AS next_min_strom_heizen,
        LEAD(r.min_ertrag_warmwasser) OVER (ORDER BY r.datum) AS next_min_ertrag_warmwasser,
        LEAD(r.min_strom_warmwasser) OVER (ORDER BY r.datum) AS next_min_strom_warmwasser,
        LEAD(r.min_ertrag_gesamt) OVER (ORDER BY r.datum) AS next_min_ertrag_gesamt,
        LEAD(r.min_strom_gesamt) OVER (ORDER BY r.datum) AS next_min_strom_gesamt
    FROM tag_raw r
),
tag_deltas AS (
    SELECT
        datum,
        jahr,
        monat_nr,
        tag_nr,
        anzahl_messungen,
        aussentemperatur_avg,
        aussentemperatur_min,
        aussentemperatur_max,
        vorlauf_temp_avg,
        ruecklauf_temp_avg,
        CASE
            WHEN min_ertrag_heizen IS NULL THEN 0
            WHEN next_datum = datum + INTERVAL 1 DAY AND next_min_ertrag_heizen IS NOT NULL
                THEN GREATEST(GREATEST(max_ertrag_heizen, next_min_ertrag_heizen) - min_ertrag_heizen, 0)
            ELSE GREATEST(max_ertrag_heizen - min_ertrag_heizen, 0)
        END AS umweltertrag_heizen_kwh,
        CASE
            WHEN min_strom_heizen IS NULL THEN 0
            WHEN next_datum = datum + INTERVAL 1 DAY AND next_min_strom_heizen IS NOT NULL
                THEN GREATEST(GREATEST(max_strom_heizen, next_min_strom_heizen) - min_strom_heizen, 0)
            ELSE GREATEST(max_strom_heizen - min_strom_heizen, 0)
        END AS strom_heizen_kwh,
        CASE
            WHEN min_ertrag_warmwasser IS NULL THEN 0
            WHEN next_datum = datum + INTERVAL 1 DAY AND next_min_ertrag_warmwasser IS NOT NULL
                THEN GREATEST(GREATEST(max_ertrag_warmwasser, next_min_ertrag_warmwasser) - min_ertrag_warmwasser, 0)
            ELSE GREATEST(max_ertrag_warmwasser - min_ertrag_warmwasser, 0)
        END AS umweltertrag_warmwasser_kwh,
        CASE
            WHEN min_strom_warmwasser IS NULL THEN 0
            WHEN next_datum = datum + INTERVAL 1 DAY AND next_min_strom_warmwasser IS NOT NULL
                THEN GREATEST(GREATEST(max_strom_warmwasser, next_min_strom_warmwasser) - min_strom_warmwasser, 0)
            ELSE GREATEST(max_strom_warmwasser - min_strom_warmwasser, 0)
        END AS strom_warmwasser_kwh,
        CASE
            WHEN min_ertrag_gesamt IS NULL THEN NULL
            WHEN next_datum = datum + INTERVAL 1 DAY AND next_min_ertrag_gesamt IS NOT NULL
                THEN GREATEST(GREATEST(max_ertrag_gesamt, next_min_ertrag_gesamt) - min_ertrag_gesamt, 0)
            ELSE GREATEST(max_ertrag_gesamt - min_ertrag_gesamt, 0)
        END AS umweltertrag_gesamt_raw_kwh,
        CASE
            WHEN min_strom_gesamt IS NULL THEN NULL
            WHEN next_datum = datum + INTERVAL 1 DAY AND next_min_strom_gesamt IS NOT NULL
                THEN GREATEST(GREATEST(max_strom_gesamt, next_min_strom_gesamt) - min_strom_gesamt, 0)
            ELSE GREATEST(max_strom_gesamt - min_strom_gesamt, 0)
        END AS strom_gesamt_raw_kwh,
        cop_aktuell_avg
    FROM tag_with_next
),
tag_base AS (
    SELECT
        datum,
        jahr,
        monat_nr,
        tag_nr,
        anzahl_messungen,
        aussentemperatur_avg,
        aussentemperatur_min,
        aussentemperatur_max,
        vorlauf_temp_avg,
        ruecklauf_temp_avg,
        -- Erzeugte Gesamtwärme = Umweltertrag + elektrische Antriebsenergie
        ROUND(umweltertrag_heizen_kwh + strom_heizen_kwh, 2) AS waerme_heizen_kwh,
        ROUND(strom_heizen_kwh, 2) AS strom_heizen_kwh,
        ROUND(umweltertrag_warmwasser_kwh + strom_warmwasser_kwh, 2) AS waerme_warmwasser_kwh,
        ROUND(strom_warmwasser_kwh, 2) AS strom_warmwasser_kwh,
        ROUND(
            COALESCE(umweltertrag_gesamt_raw_kwh, umweltertrag_heizen_kwh + umweltertrag_warmwasser_kwh)
            + COALESCE(strom_gesamt_raw_kwh, strom_heizen_kwh + strom_warmwasser_kwh),
            2
        ) AS waerme_gesamt_kwh,
        ROUND(COALESCE(strom_gesamt_raw_kwh, strom_heizen_kwh + strom_warmwasser_kwh), 2) AS strom_gesamt_kwh,
        cop_aktuell_avg
    FROM tag_deltas
)
SELECT
    datum,
    jahr,
    monat_nr,
    tag_nr,
    anzahl_messungen,
    aussentemperatur_avg,
    aussentemperatur_min,
    aussentemperatur_max,
    vorlauf_temp_avg,
    ruecklauf_temp_avg,
    waerme_heizen_kwh,
    strom_heizen_kwh,
    waerme_warmwasser_kwh,
    strom_warmwasser_kwh,
    waerme_gesamt_kwh,
    strom_gesamt_kwh,
    ROUND(waerme_heizen_kwh / NULLIF(strom_heizen_kwh, 0), 2) AS cop_heizen,
    ROUND(waerme_warmwasser_kwh / NULLIF(strom_warmwasser_kwh, 0), 2) AS cop_warmwasser,
    ROUND(waerme_gesamt_kwh / NULLIF(strom_gesamt_kwh, 0), 2) AS cop_gesamt,
    cop_aktuell_avg
FROM tag_base;
