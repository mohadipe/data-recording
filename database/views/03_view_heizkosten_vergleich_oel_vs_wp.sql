-- ==============================================================================
-- View 3: view_heizkosten_vergleich_oel_vs_wp
-- Schema: verbrauch
-- Zweck: Berechnet monatlich den wirtschaftlichen Vergleich zwischen Wärmepumpe und Öl:
--        • Nutzt LEAD()-Stützstellen am Monatsübergang für lückenlose Zählerdeltas
--        • Erzeugte Gesamtwärme = Umweltertrag + Stromverbrauch
--        • Tatsächliche Wärmepumpen-Stromkosten (Stromverbrauch * hinterlegter Stromtarif)
--        • Hypothetische Heizölkosten: (Erzeugte Wärme / (10 kWh/L * 0.88)) * regionaler Heizölpreis
--        • Netto-Ersparnis in Euro und Prozent
-- ==============================================================================

USE verbrauch;

CREATE OR REPLACE VIEW verbrauch.view_heizkosten_vergleich_oel_vs_wp AS
WITH wp_monat_raw AS (
    SELECT
        CAST(DATE_FORMAT(zeitstempel, '%Y-%m-01') AS DATE) AS monat,
        YEAR(zeitstempel) AS jahr,
        MONTH(zeitstempel) AS monat_nr,
        DATE_FORMAT(zeitstempel, '%Y-%m') AS monat_name,
        MIN(ertrag_heizen_kwh) AS min_ertrag_heizen,
        MAX(ertrag_heizen_kwh) AS max_ertrag_heizen,
        MIN(ertrag_warmwasser_kwh) AS min_ertrag_warmwasser,
        MAX(ertrag_warmwasser_kwh) AS max_ertrag_warmwasser,
        MIN(ertrag_gesamt_kwh) AS min_ertrag_gesamt,
        MAX(ertrag_gesamt_kwh) AS max_ertrag_gesamt,
        MIN(strom_heizen_kwh) AS min_strom_heizen,
        MAX(strom_heizen_kwh) AS max_strom_heizen,
        MIN(strom_warmwasser_kwh) AS min_strom_warmwasser,
        MAX(strom_warmwasser_kwh) AS max_strom_warmwasser,
        MIN(strom_gesamt_kwh) AS min_strom_gesamt,
        MAX(strom_gesamt_kwh) AS max_strom_gesamt
    FROM verbrauch.waermepumpe_stundenwert
    GROUP BY
        CAST(DATE_FORMAT(zeitstempel, '%Y-%m-01') AS DATE),
        YEAR(zeitstempel),
        MONTH(zeitstempel),
        DATE_FORMAT(zeitstempel, '%Y-%m')
),
wp_monat_with_next AS (
    SELECT
        r.*,
        LEAD(r.monat) OVER (ORDER BY r.monat) AS next_monat,
        LEAD(r.min_ertrag_heizen) OVER (ORDER BY r.monat) AS next_min_ertrag_heizen,
        LEAD(r.min_ertrag_warmwasser) OVER (ORDER BY r.monat) AS next_min_ertrag_warmwasser,
        LEAD(r.min_ertrag_gesamt) OVER (ORDER BY r.monat) AS next_min_ertrag_gesamt,
        LEAD(r.min_strom_heizen) OVER (ORDER BY r.monat) AS next_min_strom_heizen,
        LEAD(r.min_strom_warmwasser) OVER (ORDER BY r.monat) AS next_min_strom_warmwasser,
        LEAD(r.min_strom_gesamt) OVER (ORDER BY r.monat) AS next_min_strom_gesamt
    FROM wp_monat_raw r
),
wp_monat_deltas AS (
    SELECT
        monat,
        jahr,
        monat_nr,
        monat_name,
        CASE
            WHEN min_ertrag_heizen IS NULL THEN 0
            WHEN next_monat = monat + INTERVAL 1 MONTH AND next_min_ertrag_heizen IS NOT NULL
                THEN GREATEST(GREATEST(max_ertrag_heizen, next_min_ertrag_heizen) - min_ertrag_heizen, 0)
            ELSE GREATEST(max_ertrag_heizen - min_ertrag_heizen, 0)
        END AS umweltertrag_heizen_kwh,
        CASE
            WHEN min_ertrag_warmwasser IS NULL THEN 0
            WHEN next_monat = monat + INTERVAL 1 MONTH AND next_min_ertrag_warmwasser IS NOT NULL
                THEN GREATEST(GREATEST(max_ertrag_warmwasser, next_min_ertrag_warmwasser) - min_ertrag_warmwasser, 0)
            ELSE GREATEST(max_ertrag_warmwasser - min_ertrag_warmwasser, 0)
        END AS umweltertrag_warmwasser_kwh,
        CASE
            WHEN min_ertrag_gesamt IS NULL THEN NULL
            WHEN next_monat = monat + INTERVAL 1 MONTH AND next_min_ertrag_gesamt IS NOT NULL
                THEN GREATEST(GREATEST(max_ertrag_gesamt, next_min_ertrag_gesamt) - min_ertrag_gesamt, 0)
            ELSE GREATEST(max_ertrag_gesamt - min_ertrag_gesamt, 0)
        END AS umweltertrag_gesamt_raw_kwh,
        CASE
            WHEN min_strom_heizen IS NULL THEN 0
            WHEN next_monat = monat + INTERVAL 1 MONTH AND next_min_strom_heizen IS NOT NULL
                THEN GREATEST(GREATEST(max_strom_heizen, next_min_strom_heizen) - min_strom_heizen, 0)
            ELSE GREATEST(max_strom_heizen - min_strom_heizen, 0)
        END AS strom_heizen_kwh,
        CASE
            WHEN min_strom_warmwasser IS NULL THEN 0
            WHEN next_monat = monat + INTERVAL 1 MONTH AND next_min_strom_warmwasser IS NOT NULL
                THEN GREATEST(GREATEST(max_strom_warmwasser, next_min_strom_warmwasser) - min_strom_warmwasser, 0)
            ELSE GREATEST(max_strom_warmwasser - min_strom_warmwasser, 0)
        END AS strom_warmwasser_kwh,
        CASE
            WHEN min_strom_gesamt IS NULL THEN NULL
            WHEN next_monat = monat + INTERVAL 1 MONTH AND next_min_strom_gesamt IS NOT NULL
                THEN GREATEST(GREATEST(max_strom_gesamt, next_min_strom_gesamt) - min_strom_gesamt, 0)
            ELSE GREATEST(max_strom_gesamt - min_strom_gesamt, 0)
        END AS strom_gesamt_raw_kwh
    FROM wp_monat_with_next
),
wp_monat AS (
    SELECT
        monat,
        jahr,
        monat_nr,
        monat_name,
        -- Erzeugte Gesamtwärme = Umweltertrag + elektrische Antriebsenergie
        ROUND(
            COALESCE(umweltertrag_gesamt_raw_kwh, umweltertrag_heizen_kwh + umweltertrag_warmwasser_kwh)
            + COALESCE(strom_gesamt_raw_kwh, strom_heizen_kwh + strom_warmwasser_kwh),
            2
        ) AS erzeugte_waerme_kwh,
        ROUND(COALESCE(strom_gesamt_raw_kwh, strom_heizen_kwh + strom_warmwasser_kwh), 2) AS strom_wp_kwh
    FROM wp_monat_deltas
),
berechnung_preise AS (
    SELECT
        w.monat,
        w.jahr,
        w.monat_nr,
        w.monat_name,
        w.erzeugte_waerme_kwh,
        w.strom_wp_kwh,
        -- Stromtarif in Euro/kWh (Fallback auf 0.30 €/kWh)
        COALESCE(
            (SELECT k.preis / 100.0 FROM verbrauch.kosten k
             WHERE k.ressource = 'Strom' AND k.von <= w.monat AND k.bis >= w.monat
             ORDER BY k.von DESC LIMIT 1),
            (SELECT k.preis / 100.0 FROM verbrauch.kosten k
             WHERE k.ressource = 'Strom'
             ORDER BY k.von DESC LIMIT 1),
            0.3000
        ) AS strompreis_pro_kwh,
        -- Regionaler Heizölpreis in Euro/Liter (Fallback auf 1.05 €/L)
        COALESCE(
            (SELECT AVG(h.preis_pro_liter) FROM verbrauch.heizoel_preis h
             WHERE h.datum >= w.monat AND h.datum <= LAST_DAY(w.monat)),
            (SELECT h.preis_pro_liter FROM verbrauch.heizoel_preis h
             ORDER BY h.datum DESC LIMIT 1),
            (SELECT k.preis / 100.0 FROM verbrauch.kosten k
             WHERE k.ressource = 'Öl' OR k.ressource LIKE '%l%'
             ORDER BY k.von DESC LIMIT 1),
            1.0500
        ) AS heizoelpreis_pro_liter,
        -- Benötigte Liter Heizöl: (Erzeugte Wärme / (10 kWh/L * 0.88))
        ROUND(w.erzeugte_waerme_kwh / 8.8, 2) AS heizoel_liter_aequivalent
    FROM wp_monat w
)
SELECT
    monat,
    jahr,
    monat_nr,
    monat_name,
    erzeugte_waerme_kwh,
    strom_wp_kwh,
    strompreis_pro_kwh,
    heizoelpreis_pro_liter,
    heizoel_liter_aequivalent,
    CASE
        WHEN strom_wp_kwh <= 0 THEN 0.00
        ELSE ROUND(strom_wp_kwh * strompreis_pro_kwh, 2)
    END AS stromkosten_wp_euro,
    CASE
        WHEN strom_wp_kwh <= 0 THEN 0.00
        ELSE ROUND(heizoel_liter_aequivalent * heizoelpreis_pro_liter, 2)
    END AS heizoelkosten_hypothetisch_euro,
    CASE
        WHEN strom_wp_kwh <= 0 THEN 0.00
        ELSE ROUND((heizoel_liter_aequivalent * heizoelpreis_pro_liter) - (strom_wp_kwh * strompreis_pro_kwh), 2)
    END AS netto_ersparnis_euro,
    CASE
        WHEN strom_wp_kwh <= 0 THEN 0.0
        ELSE ROUND(
            CASE
                WHEN (heizoel_liter_aequivalent * heizoelpreis_pro_liter) > 0
                THEN (((heizoel_liter_aequivalent * heizoelpreis_pro_liter) - (strom_wp_kwh * strompreis_pro_kwh)) / (heizoel_liter_aequivalent * heizoelpreis_pro_liter)) * 100
                ELSE 0
            END, 1
        )
    END AS ersparnis_prozent
FROM berechnung_preise;
