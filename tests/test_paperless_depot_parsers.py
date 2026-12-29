"""Offline unit tests for pure Consorsbank and Scalable Capital Paperless parsers."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from data_recorder.services.paperless_depot_parsers import (
    ParsedDocumentResult,
    ParsedSnapshotEntry,
    ParsedTransactionEntry,
    classify_and_parse,
    parse_consors_depotauszug,
    parse_consors_order,
    parse_english_decimal,
    parse_german_decimal,
    parse_scalable_depotauszug,
    parse_scalable_kontoauszug,
)


CONSORS_ORDER_BUY_FIXTURE = """
Consorsbank
ORDERABRECHNUNG
KAUF AM 02.10.2026

Depotnummer: 0001234567
Ordernummer 987654321.001
Orderdatum 02.10.2026

Wertpapierbezeichnung: Muster Global ETF
WKN A1XB5U
ISIN LU1781541179

Menge: ST 7,17695
Ausführungskurs: 20,90 EUR
Kurswert 150,00 EUR
""".strip()

CONSORS_ORDER_REINVEST_FIXTURE = """
Consorsbank
ORDERABRECHNUNG
KAUF AM 15.10.2026

Depotnummer: 0001234567
Ordernummer 987654322.001
Orderdatum 15.10.2026
WIEDERANLAGE AUS DEM SPARPLAN

Wertpapierbezeichnung: Muster World ETF
WKN LYX0CA
ISIN FR0010315770

Menge: ST 0,42510
Kurswert 12,35 EUR
""".strip()

CONSORS_ORDER_SELL_FIXTURE = """
Consorsbank
ORDERABRECHNUNG
VERKAUF AM 20.10.2026

Depotnummer: 0001234567
Ordernummer 987654323.001
Orderdatum 20.10.2026

Wertpapierbezeichnung: Muster Global ETF
WKN A1XB5U
ISIN LU1781541179

Menge: ST 3,50000
Kurswert 75,25 EUR
""".strip()

CONSORS_ORDER_NO_ORDERNR_FIXTURE = """
Consorsbank
ORDERABRECHNUNG
KAUF AM 05.11.2026

Depotnummer: 0001234567
Orderdatum 05.11.2026

Wertpapierbezeichnung: Muster Global ETF
WKN A1XB5U
ISIN LU1781541179

Menge: ST 2,12345
Kurswert 44,50 EUR
""".strip()

CONSORS_ORDER_VORMERKUNG_FIXTURE = """
Consorsbank
VORMERKUNG ORDERABRECHNUNG
KAUF AM 02.11.2026

Depotnummer: 0001234567
Ordernummer 987654399.001
Orderdatum 02.11.2026

WKN A1XB5U
ISIN LU1781541179
ST 5,00000
Kurswert 100,00 EUR
""".strip()

CONSORS_QUARTALSDEPOTAUSZUG_FIXTURE = """
Consorsbank
Quartalsdepotauszug Wertpapiere per 30.09.2026
Depotnummer: 0001234567
Inhaber: Max Mustermann

Bestandsaufstellung:
ST 50,00000  MUSTER GLOBAL ETF              A1XB5U   LU1781541179  Girosammelverwahrung
ST 25,04558  MUSTER GLOBAL ETF              A1XB5U   LU1781541179  Wertpapierrechnung
ST 10,00000  MUSTER GLOBAL ETF              A1XB5U   LU1781541179  Sammelverwahrung
ST 12,50000  MUSTER DIVIDEND ETF            A1T8FV   IE00B8GKDB10  Girosammelverwahrung
ST 7,25000   MUSTER DIVIDEND ETF            A1T8FV   IE00B8GKDB10  Wertpapierrechnung
ST 100,00000 MUSTER BOND ETF                LYX0CA   FR0010315770  Girosammelverwahrung
""".strip()

CONSORS_JAHRESDEPOTAUSZUG_FIXTURE = """
Consorsbank
Jahresdepotauszug Wertpapiere per 31.12.2025
Depotnummer: 0001234567

ST 40,00000  MUSTER GLOBAL ETF              A1XB5U   LU1781541179
ST 15,00000  MUSTER GLOBAL ETF              A1XB5U   LU1781541179
""".strip()

SCALABLE_KONTOAUSZUG_FIXTURE = """
Scalable Capital
Kontoauszug Broker
Zeitraum: 01.10.2026 - 31.10.2026

Datum       Wertstellung  Buchung                                    Betrag
01.10.2026  01.10.2026    Lastschrift                                +500,00 EUR
02.10.2026  02.10.2026    Kauf eines Finanzinstruments               -150,00 EUR

8,269018 Stk. Muster ETF
(IE00BK5BQT80)
02.10.2026  02.10.2026    Handelsvolumengebühr                       -0,99 EUR
02.10.2026  02.10.2026    Handelsgebühr                              -0,50 EUR
15.10.2026  15.10.2026    Verkauf eines Finanzinstruments            +250,00 EUR

2,000000 Stk. Muster Corp
(US5949181045)
15.10.2026  15.10.2026    Kapitalertragsteuer                        -12,34 EUR
15.10.2026  15.10.2026    Solidaritätszuschlag                       -0,68 EUR
""".strip()

SCALABLE_KONTOAUSZUG_WRAPPED_AND_DUP_FIXTURE = """
Scalable Capital
Kontoauszug Broker
Zeitraum: 01.11.2026 - 30.11.2026

02.11.2026  02.11.2026    Kauf eines Finanzinstruments               -150,00 EUR

8,269018 Stk. Muster Global Core ETF
(IE00BK5B
QT80)
02.11.2026  02.11.2026    Kauf eines Finanzinstruments               -150,00 EUR

8,269018 Stk. Muster Global Core ETF
(IE00BK5BQT80)
""".strip()

SCALABLE_TAGESGELD_FIXTURE = """
Scalable Capital
Kontoauszug Tagesgeld
Zeitraum: 01.10.2026 - 31.10.2026

02.10.2026  02.10.2026    Kauf eines Finanzinstruments               -150,00 EUR

8,269018 Stk. Muster ETF
(IE00BK5BQT80)
""".strip()

SCALABLE_DEPOTAUSZUG_FIXTURE = """
Scalable Capital
Depotauszug
per 30.09.2026

Bestand  Wertpapierbezeichnung
125.3965 Muster Global ETF (Acc) EUR
IE00BK5BQT80 LU
1,234.5000 Muster Tech Corp
US5949181045 US
""".strip()


def test_decimal_helpers() -> None:
    assert parse_german_decimal("1.234,56") == Decimal("1234.56")
    assert parse_german_decimal("-150,00") == Decimal("-150.00")
    assert parse_german_decimal("7,17695") == Decimal("7.17695")
    assert parse_english_decimal("125.3965") == Decimal("125.3965")
    assert parse_english_decimal("1,234.56") == Decimal("1234.56")


def test_parse_consors_order_buy_sell_and_reinvest() -> None:
    buy = parse_consors_order(CONSORS_ORDER_BUY_FIXTURE, doc_id=101)
    assert buy is not None
    assert isinstance(buy, ParsedTransactionEntry)
    assert buy.datum == date(2026, 10, 2)
    assert buy.identifier == "A1XB5U"
    assert buy.is_isin is False
    assert buy.delta_anteile == Decimal("7.17695")
    assert buy.betrag_eur == Decimal("150.00")
    assert buy.is_reinvest is False
    assert buy.doc_type == "consors_order"
    assert buy.entry_key == "consors_order:987654321.001:A1XB5U"

    reinvest = parse_consors_order(CONSORS_ORDER_REINVEST_FIXTURE, doc_id=102)
    assert reinvest is not None
    assert reinvest.datum == date(2026, 10, 15)
    assert reinvest.identifier == "LYX0CA"
    assert reinvest.is_isin is False
    assert reinvest.delta_anteile == Decimal("0.42510")
    assert reinvest.is_reinvest is True
    assert reinvest.doc_type == "consors_order"
    assert reinvest.entry_key == "consors_order:987654322.001:LYX0CA"

    sell = parse_consors_order(CONSORS_ORDER_SELL_FIXTURE, doc_id=103)
    assert sell is not None
    assert sell.datum == date(2026, 10, 20)
    assert sell.identifier == "A1XB5U"
    assert sell.is_isin is False
    assert sell.delta_anteile == Decimal("-3.50000")
    assert sell.is_reinvest is False
    assert sell.doc_type == "consors_order"
    assert sell.entry_key == "consors_order:987654323.001:A1XB5U"

    no_ordernr_1 = parse_consors_order(CONSORS_ORDER_NO_ORDERNR_FIXTURE, doc_id=104)
    no_ordernr_2 = parse_consors_order(CONSORS_ORDER_NO_ORDERNR_FIXTURE, doc_id=999)
    assert no_ordernr_1 is not None
    assert no_ordernr_2 is not None
    assert no_ordernr_1.entry_key.startswith("consors_order:")
    assert no_ordernr_1.entry_key.endswith(":A1XB5U")
    assert no_ordernr_1.entry_key == no_ordernr_2.entry_key


def test_parse_consors_order_ignores_vormerkung() -> None:
    assert parse_consors_order(CONSORS_ORDER_VORMERKUNG_FIXTURE, doc_id=105) is None


def test_parse_consors_depotauszug_sums_duplicate_wkns() -> None:
    entries = parse_consors_depotauszug(CONSORS_QUARTALSDEPOTAUSZUG_FIXTURE, doc_id=201)
    assert len(entries) == 3
    assert all(isinstance(entry, ParsedSnapshotEntry) for entry in entries)
    assert [entry.identifier for entry in entries] == ["A1XB5U", "A1T8FV", "LYX0CA"]

    by_wkn = {entry.identifier: entry for entry in entries}
    assert by_wkn["A1XB5U"].stichtag == date(2026, 9, 30)
    assert by_wkn["A1XB5U"].is_isin is False
    assert by_wkn["A1XB5U"].anteile == Decimal("85.04558")
    assert by_wkn["A1XB5U"].entry_key == "consors_snapshot:2026-09-30:A1XB5U"
    assert by_wkn["A1XB5U"].doc_type == "consors_snapshot"

    assert by_wkn["A1T8FV"].anteile == Decimal("19.75000")
    assert by_wkn["A1T8FV"].entry_key == "consors_snapshot:2026-09-30:A1T8FV"

    assert by_wkn["LYX0CA"].anteile == Decimal("100.00000")

    yearly = parse_consors_depotauszug(CONSORS_JAHRESDEPOTAUSZUG_FIXTURE, doc_id=202)
    assert len(yearly) == 1
    assert yearly[0].stichtag == date(2025, 12, 31)
    assert yearly[0].identifier == "A1XB5U"
    assert yearly[0].anteile == Decimal("55.00000")
    assert yearly[0].entry_key == "consors_snapshot:2025-12-31:A1XB5U"


def test_parse_scalable_kontoauszug_buy_sell_and_ignores_fees() -> None:
    txs = parse_scalable_kontoauszug(SCALABLE_KONTOAUSZUG_FIXTURE, doc_id=301)
    assert len(txs) == 2

    buy, sell = txs
    assert buy.datum == date(2026, 10, 2)
    assert buy.identifier == "IE00BK5BQT80"
    assert buy.is_isin is True
    assert buy.delta_anteile == Decimal("8.269018")
    assert buy.betrag_eur == Decimal("150.00")
    assert buy.is_reinvest is False
    assert buy.doc_type == "scalable_tx"
    assert buy.entry_key == "scalable_tx:2026-10-02:IE00BK5BQT80:+:8.269018:150.00:1"

    assert sell.datum == date(2026, 10, 15)
    assert sell.identifier == "US5949181045"
    assert sell.is_isin is True
    assert sell.delta_anteile == Decimal("-2.000000")
    assert sell.betrag_eur is None
    assert sell.is_reinvest is False
    assert sell.doc_type == "scalable_tx"
    assert sell.entry_key.startswith("scalable_tx:2026-10-15:US5949181045:-:2.000000:")
    assert sell.entry_key.endswith(":2")


def test_parse_scalable_kontoauszug_wrapped_isin_and_same_day_duplicates() -> None:
    txs = parse_scalable_kontoauszug(
        SCALABLE_KONTOAUSZUG_WRAPPED_AND_DUP_FIXTURE, doc_id=302
    )
    assert len(txs) == 2
    assert txs[0].identifier == "IE00BK5BQT80"
    assert txs[1].identifier == "IE00BK5BQT80"
    assert txs[0].entry_key != txs[1].entry_key
    assert txs[0].entry_key.endswith(":1")
    assert txs[1].entry_key.endswith(":2")
    assert txs[0].betrag_eur == Decimal("150.00")
    assert txs[1].betrag_eur == Decimal("150.00")


def test_parse_scalable_kontoauszug_excludes_tagesgeld() -> None:
    assert parse_scalable_kontoauszug(SCALABLE_TAGESGELD_FIXTURE, doc_id=303) == []


def test_parse_scalable_kontoauszug_single_date_after_zeitraum_and_lastschrift() -> None:
    content = """
Scalable Capital
Kontoauszug Broker
Zeitraum: 01.10.2026 - 31.10.2026
02.10.2026  Kauf eines Finanzinstruments  -150,00 EUR

8,269018 Stk. Muster ETF
(IE00BK5BQT80)
01.10.2026  01.10.2026  Lastschrift  +200,00 EUR
05.10.2026  Kauf eines Finanzinstruments  -100,00 EUR

5,512678 Stk. Muster ETF
(IE00BK5BQT80)
""".strip()

    txs = parse_scalable_kontoauszug(content, doc_id=304)
    assert len(txs) == 2
    assert txs[0].datum == date(2026, 10, 2)
    assert txs[0].entry_key == "scalable_tx:2026-10-02:IE00BK5BQT80:+:8.269018:150.00:1"
    assert txs[1].datum == date(2026, 10, 5)
    assert txs[1].entry_key == "scalable_tx:2026-10-05:IE00BK5BQT80:+:5.512678:100.00:2"


def test_parse_scalable_depotauszug_english_decimals() -> None:
    entries = parse_scalable_depotauszug(SCALABLE_DEPOTAUSZUG_FIXTURE, doc_id=401)
    assert len(entries) == 2

    first, second = entries
    assert first.stichtag == date(2026, 9, 30)
    assert first.identifier == "IE00BK5BQT80"
    assert first.is_isin is True
    assert first.anteile == Decimal("125.3965")
    assert first.entry_key == "scalable_snapshot:2026-09-30:IE00BK5BQT80"
    assert first.doc_type == "scalable_snapshot"

    assert second.stichtag == date(2026, 9, 30)
    assert second.identifier == "US5949181045"
    assert second.is_isin is True
    assert second.anteile == Decimal("1234.5000")
    assert second.entry_key == "scalable_snapshot:2026-09-30:US5949181045"


@pytest.mark.parametrize(
    ("title", "content", "expected_type", "expected_snapshots", "expected_txs"),
    [
        (
            "KAUF_A1XB5U_20261002",
            CONSORS_ORDER_BUY_FIXTURE,
            "consors_order",
            0,
            1,
        ),
        (
            "QUARTALSDEPOTAUSZUG_WERTPAPIERE_0001234567_dat20260930",
            CONSORS_QUARTALSDEPOTAUSZUG_FIXTURE,
            "consors_snapshot",
            3,
            0,
        ),
        (
            "Monatlicher Kontoauszug Broker Scalable Capital",
            SCALABLE_KONTOAUSZUG_FIXTURE,
            "scalable_tx",
            0,
            2,
        ),
        (
            "20261002 Depotauszug Broker Scalable Capital",
            SCALABLE_DEPOTAUSZUG_FIXTURE,
            "scalable_snapshot",
            2,
            0,
        ),
        (
            "Monatlicher Kontoauszug Tagesgeld Scalable Capital",
            SCALABLE_TAGESGELD_FIXTURE,
            None,
            0,
            0,
        ),
        (
            "KAUF VORMERKUNG A1XB5U",
            CONSORS_ORDER_VORMERKUNG_FIXTURE,
            None,
            0,
            0,
        ),
        (
            "Steuerbescheinigung 2025",
            "Jahressteuerbescheinigung für Privatkunden\nKapitalerträge: 123,45 EUR",
            None,
            0,
            0,
        ),
        (
            "Leeres Dokument",
            "   \n\t  ",
            None,
            0,
            0,
        ),
    ],
)
def test_classify_and_parse_routes_and_rejects_irrelevant(
    title: str,
    content: str,
    expected_type: str | None,
    expected_snapshots: int,
    expected_txs: int,
) -> None:
    result = classify_and_parse(title, content, doc_id=500)
    assert isinstance(result, ParsedDocumentResult)
    assert result.doc_type == expected_type
    assert len(result.snapshots) == expected_snapshots
    assert len(result.transactions) == expected_txs


def test_classify_and_parse_falls_through_on_snapshot_footer_mentions() -> None:
    consors_content = (
        f"{CONSORS_ORDER_BUY_FIXTURE}\n\n"
        "Hinweis: Den aktuellen Bestand entnehmen Sie Ihrem Quartalsdepotauszug "
        "oder Jahresdepotauszug."
    )
    consors_res = classify_and_parse(
        "KAUF_A1XB5U_20261002", consors_content, doc_id=501
    )
    assert consors_res.doc_type == "consors_order"
    assert consors_res.snapshots == []
    assert len(consors_res.transactions) == 1
    assert consors_res.transactions[0].identifier == "A1XB5U"
    assert consors_res.transactions[0].delta_anteile == Decimal("7.17695")

    consors_vormerkung_res = classify_and_parse(
        "VORMERKUNG KAUF",
        f"{CONSORS_ORDER_VORMERKUNG_FIXTURE}\nHinweis: siehe Quartalsdepotauszug.",
        doc_id=502,
    )
    assert consors_vormerkung_res.doc_type is None
    assert consors_vormerkung_res.transactions == []

    scalable_content = (
        f"{SCALABLE_KONTOAUSZUG_FIXTURE}\n\n"
        "Hinweis: Einzelheiten zu Ihrem Depot finden Sie im Depotauszug."
    )
    scalable_res = classify_and_parse(
        "Monatlicher Kontoauszug Broker Scalable Capital",
        scalable_content,
        doc_id=503,
    )
    assert scalable_res.doc_type == "scalable_tx"
    assert scalable_res.snapshots == []
    assert len(scalable_res.transactions) == 2

    scalable_tagesgeld_res = classify_and_parse(
        "Kontoauszug Tagesgeld Scalable Capital",
        f"{SCALABLE_TAGESGELD_FIXTURE}\nHinweis: siehe Depotauszug.",
        doc_id=504,
    )
    assert scalable_tagesgeld_res.doc_type is None
    assert scalable_tagesgeld_res.transactions == []


def test_parse_consors_depotauszug_ignores_labeled_wkn_outside_candidate_lines() -> None:
    content = """
Consorsbank
Quartalsdepotauszug Wertpapiere per 30.09.2026
Depotnummer: 0001234567

ST 10,00000  MUSTER GLOBAL ETF  A1XB5U  LU1781541179
ST 5,00000   MUSTER OHNE WKN
Zeile eins ohne Kennung
Zeile zwei ohne Kennung
Zeile drei ohne Kennung
WKN: ZZ9999
ST 2,00000   MUSTER MIT HINWEIS
Hinweis: Informationen zu WKN: YY8888 im Anhang
""".strip()

    entries = parse_consors_depotauszug(content, doc_id=505)
    assert len(entries) == 1
    assert entries[0].identifier == "A1XB5U"
    assert entries[0].anteile == Decimal("10.00000")


def test_parse_scalable_depotauszug_wrapped_integer_name_and_whole_share_stocks() -> None:
    content = """
Scalable Capital
Depotauszug
per 30.09.2026

Bestand  Wertpapierbezeichnung
12.5000 iShares Core S&P
500 UCITS ETF
IE00B5BMR087 IE
4.2500 Muster NASDAQ
100 Index ETF
IE00B53SZB19 IE
10 Muster Tech Corp
US5949181045 US
25 Muster Bank AG DE0005140008 DE
""".strip()

    entries = parse_scalable_depotauszug(content, doc_id=506)
    by_isin = {entry.identifier: entry.anteile for entry in entries}
    assert by_isin == {
        "IE00B5BMR087": Decimal("12.5000"),
        "IE00B53SZB19": Decimal("4.2500"),
        "US5949181045": Decimal("10"),
        "DE0005140008": Decimal("25"),
    }
