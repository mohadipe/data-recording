"""Offline integration tests for PaperlessDepotService (SQLite In-Memory)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from data_recorder.core.database import Base
from data_recorder.models.wertpapiere import (
    Etf,
    PaperlessImportLog,
    WknBestandDatum,
    WknInvestDatum,
)
from data_recorder.services.paperless_depot_service import (
    PaperlessDepotScanResult,
    PaperlessDepotService,
)
from data_recorder.services.paperless_service import (
    PaperlessDocument,
    PaperlessDocumentSummary,
)

EXPECTED_DETAIL_KEYS = {
    "doc_id",
    "doc_type",
    "entry_key",
    "identifier",
    "wkn",
    "datum",
    "status",
    "delta_anteile",
    "bestand_anteile",
    "invest_betrag",
    "hinweis",
}


class FakePaperlessService:
    """In-memory test double mimicking PaperlessService read and tagging APIs."""

    def __init__(
        self,
        documents: list[PaperlessDocument],
        *,
        tag_id: int = 77,
        add_tag_result: bool = True,
        add_tag_exc: Exception | None = None,
    ) -> None:
        self.documents: dict[int, PaperlessDocument] = {doc.id: doc for doc in documents}
        self.tag_id = tag_id
        self.add_tag_result = add_tag_result
        self.add_tag_exc = add_tag_exc
        self.search_calls: list[tuple[str, date | None]] = []
        self.get_or_create_tag_calls: list[str] = []
        self.add_tag_calls: list[tuple[int, list[int], int]] = []
        self.known_tags: dict[str, int] = {}

    async def search_documents(
        self,
        query: str,
        created_after: date | None = None,
        max_pages: int | None = None,
    ) -> list[PaperlessDocumentSummary]:
        del max_pages
        self.search_calls.append((query, created_after))
        q_lower = query.lower()
        results: list[PaperlessDocumentSummary] = []
        for doc in self.documents.values():
            haystack = f"{doc.title}\n{doc.content}".lower()
            if q_lower in haystack:
                results.append(
                    PaperlessDocumentSummary(
                        id=doc.id,
                        title=doc.title,
                        created=doc.created,
                        tags=list(doc.tags),
                    )
                )
        return results

    async def get_document(self, doc_id: int) -> PaperlessDocument | None:
        doc = self.documents.get(doc_id)
        if doc is None:
            return None
        return PaperlessDocument(
            id=doc.id,
            title=doc.title,
            content=doc.content,
            created=doc.created,
            tags=list(doc.tags),
        )

    async def get_or_create_tag(self, name: str) -> int | None:
        self.get_or_create_tag_calls.append(name)
        self.known_tags.setdefault(name, self.tag_id)
        return self.known_tags[name]

    async def add_tag_to_document(
        self,
        doc_id: int,
        existing_tags: list[int],
        tag_id: int,
    ) -> bool:
        self.add_tag_calls.append((doc_id, list(existing_tags), tag_id))
        if self.add_tag_exc is not None:
            raise self.add_tag_exc
        if not self.add_tag_result:
            return False
        doc = self.documents.get(doc_id)
        if doc is not None and tag_id not in doc.tags:
            doc.tags = sorted(set(existing_tags) | {tag_id})
        return True


def _make_doc(
    doc_id: int,
    title: str,
    content: str,
    tags: list[int] | None = None,
) -> PaperlessDocument:
    return PaperlessDocument(
        id=doc_id,
        title=title,
        content=content.strip(),
        created=datetime(2026, 10, 5, 8, 0, tzinfo=timezone.utc),
        tags=list(tags or []),
    )


def _consors_snapshot(stichtag: str, rows: list[tuple[str, str, str]]) -> str:
    body = "\n".join(f"ST {qty}  MUSTER ETF  {wkn}  {isin}" for qty, wkn, isin in rows)
    return (
        f"Consorsbank\n"
        f"Quartalsdepotauszug Wertpapiere per {stichtag}\n"
        f"Depotnummer: 0001234567\n\n"
        f"{body}"
    )


def _consors_order(
    direction: str,
    datum: str,
    ordernr: str,
    wkn: str,
    isin: str,
    qty: str,
    kurswert: str,
    extra: str = "",
) -> str:
    extra_line = f"\n{extra}" if extra else ""
    return (
        f"Consorsbank\n"
        f"ORDERABRECHNUNG\n"
        f"{direction} AM {datum}\n"
        f"Ordernummer {ordernr}\n"
        f"Orderdatum {datum}{extra_line}\n"
        f"WKN {wkn}\n"
        f"ISIN {isin}\n"
        f"Menge: ST {qty}\n"
        f"Kurswert {kurswert} EUR"
    )


def _scalable_snapshot(stichtag: str, rows: list[tuple[str, str]]) -> str:
    body = "\n".join(
        f"{qty} Muster Global ETF (Acc) EUR\n{isin} LU" for qty, isin in rows
    )
    return f"Scalable Capital\nDepotauszug\nper {stichtag}\n\nBestand Wertpapier\n{body}"


def _scalable_kontoauszug(entries: list[tuple[str, str, str, str, str]]) -> str:
    """Builds a Scalable Broker Kontoauszug from (datum, typ, eur, stk, isin) tuples."""
    blocks = [
        "Scalable Capital",
        "Kontoauszug Broker",
        "Zeitraum: 01.10.2026 - 31.10.2026",
    ]
    for datum, typ, eur, stk, isin in entries:
        blocks.append(f"{datum}  {datum}  {typ}  {eur} EUR\n\n{stk} Stk. Muster ETF\n({isin})")
    return "\n".join(blocks)


@pytest.fixture
def db_session() -> Any:
    """Provides a clean in-memory SQLite session with schema translation."""
    engine = create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
        execution_options={
            "schema_translate_map": {
                "verbrauch": None,
                "wertpapiere": None,
                "hibiscus": None,
            }
        },
    )
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


@pytest.fixture
def sample_etfs(db_session: Session) -> dict[str, Etf]:
    """Seeds anonymized sample ETFs covering Consorsbank and Scalable Capital."""
    etfs = [
        Etf(
            id=1,
            wkn="A1XB5U",
            isin="LU1781541179",
            name="Muster Global ETF",
            depot="cortal_consors",
            aktiv=True,
        ),
        Etf(
            id=2,
            wkn="A2PKXG",
            isin="IE00BK5BQT80",
            name="Muster All-World ETF",
            depot="scalable_capital",
            aktiv=True,
        ),
        Etf(
            id=3,
            wkn="USCORP",
            isin="US5949181045",
            name="Muster Tech Corp",
            depot="scalable_capital",
            aktiv=True,
        ),
    ]
    db_session.add_all(etfs)
    db_session.commit()
    return {e.wkn: e for e in etfs}


async def test_initial_run_applies_snapshots_then_deltas_and_tags_relevant_docs(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    docs = [
        # Deltas intentionally listed before snapshots to prove 2-phase execution.
        _make_doc(
            101,
            "KAUF A1XB5U 20261002",
            _consors_order(
                "KAUF", "02.10.2026", "ORD-001", "A1XB5U", "LU1781541179", "7,50000", "150,00"
            ),
            tags=[5],
        ),
        _make_doc(
            102,
            "VERKAUF A1XB5U 20261015",
            _consors_order(
                "VERKAUF", "15.10.2026", "ORD-002", "A1XB5U", "LU1781541179", "2,50000", "55,00"
            ),
        ),
        _make_doc(
            103,
            "Quartalsdepotauszug Consorsbank 30.09.2026",
            _consors_snapshot(
                "30.09.2026",
                [("50,00000", "A1XB5U", "LU1781541179"), ("10,00000", "A1XB5U", "LU1781541179")],
            ),
            tags=[3],
        ),
        _make_doc(
            104,
            "Depotauszug Scalable Capital 30.09.2026",
            _scalable_snapshot(
                "30.09.2026",
                [("100.0000", "IE00BK5BQT80"), ("5.0000", "US5949181045")],
            ),
        ),
        _make_doc(
            105,
            "Monatlicher Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "02.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-150,00",
                        "8,250000",
                        "IE00BK5BQT80",
                    ),
                    (
                        "12.10.2026",
                        "Verkauf eines Finanzinstruments",
                        "+200,00",
                        "2,000000",
                        "US5949181045",
                    ),
                ]
            ),
            tags=[9],
        ),
        _make_doc(
            106,
            "Kontoauszug Tagesgeld Scalable Capital",
            "Scalable Capital\nKontoauszug Tagesgeld\n02.10.2026 Kauf eines Finanzinstruments -50,00 EUR\n1,000000 Stk. Muster\n(IE00BK5BQT80)",
        ),
        _make_doc(
            107,
            "VORMERKUNG Consorsbank ORDERABRECHNUNG",
            "Consorsbank\nVORMERKUNG\nORDERABRECHNUNG\nKAUF AM 03.10.2026\nOrderdatum 03.10.2026\nWKN A1XB5U\nST 5,00000\nKurswert 100,00 EUR",
        ),
    ]
    fake = FakePaperlessService(docs, tag_id=42)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
        processed_tag="DepotImportiert",
    )

    result = await service.scan_and_import(session=db_session)

    assert isinstance(result, PaperlessDepotScanResult)
    assert result.scanned_docs == 7
    assert result.relevant_docs == 5
    assert result.applied_snapshots == 3
    assert result.applied_deltas == 4
    assert result.added_investments == 1
    assert result.tagged_docs == 5
    assert result.skipped_count == 0
    assert len(result.details) == 7
    for item in result.details:
        assert set(item.keys()) == EXPECTED_DETAIL_KEYS

    # Holdings verification
    consors_rows = db_session.execute(
        select(WknBestandDatum)
        .where(WknBestandDatum.wkn_id == sample_etfs["A1XB5U"].id)
        .order_by(WknBestandDatum.datum)
    ).scalars().all()
    assert [(r.datum, r.anteile, r.quelle) for r in consors_rows] == [
        (date(2026, 9, 30), Decimal("60"), "paperless_snapshot"),
        (date(2026, 10, 2), Decimal("67.5"), "paperless_delta"),
        (date(2026, 10, 15), Decimal("65"), "paperless_delta"),
    ]

    scalable_etf_rows = db_session.execute(
        select(WknBestandDatum)
        .where(WknBestandDatum.wkn_id == sample_etfs["A2PKXG"].id)
        .order_by(WknBestandDatum.datum)
    ).scalars().all()
    assert [(r.datum, r.anteile, r.quelle) for r in scalable_etf_rows] == [
        (date(2026, 9, 30), Decimal("100"), "paperless_snapshot"),
        (date(2026, 10, 2), Decimal("108.25"), "paperless_delta"),
    ]

    scalable_stock_rows = db_session.execute(
        select(WknBestandDatum)
        .where(WknBestandDatum.wkn_id == sample_etfs["USCORP"].id)
        .order_by(WknBestandDatum.datum)
    ).scalars().all()
    assert [(r.datum, r.anteile, r.quelle) for r in scalable_stock_rows] == [
        (date(2026, 9, 30), Decimal("5"), "paperless_snapshot"),
        (date(2026, 10, 12), Decimal("3"), "paperless_delta"),
    ]

    # Only Scalable buy touches wkn_invest_datum (not Consorsbank orders, not Scalable sell)
    invest_rows = db_session.execute(select(WknInvestDatum)).scalars().all()
    assert len(invest_rows) == 1
    assert invest_rows[0].wkn_id == sample_etfs["A2PKXG"].id
    assert invest_rows[0].datum == date(2026, 10, 2)
    assert invest_rows[0].invest == Decimal("150.00")

    # Tagging verification: existing tags preserved; irrelevant docs untouched
    assert fake.get_or_create_tag_calls == ["DepotImportiert"]
    assert fake.documents[101].tags == [5, 42]
    assert fake.documents[102].tags == [42]
    assert fake.documents[103].tags == [3, 42]
    assert fake.documents[104].tags == [42]
    assert fake.documents[105].tags == [9, 42]
    assert fake.documents[106].tags == []
    assert fake.documents[107].tags == []
    assert len(fake.add_tag_calls) == 5


async def test_idempotency_second_run_skips_logged_entries(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    del sample_etfs
    docs = [
        _make_doc(
            201,
            "Depotauszug Scalable Capital 30.09.2026",
            _scalable_snapshot("30.09.2026", [("50.0000", "IE00BK5BQT80")]),
        ),
        _make_doc(
            202,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "05.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-200,00",
                        "4,000000",
                        "IE00BK5BQT80",
                    )
                ]
            ),
        ),
    ]
    fake = FakePaperlessService(docs, tag_id=99)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
        processed_tag="DepotImportiert",
    )

    first = await service.scan_and_import(session=db_session)
    assert first.applied_snapshots == 1
    assert first.applied_deltas == 1
    assert first.added_investments == 1

    # Simulate user manually removing tags in Paperless
    for doc in fake.documents.values():
        doc.tags = []

    second = await service.scan_and_import(session=db_session)
    assert second.applied_snapshots == 0
    assert second.applied_deltas == 0
    assert second.added_investments == 0
    assert second.skipped_count == 2

    holdings = db_session.execute(
        select(WknBestandDatum).order_by(WknBestandDatum.datum)
    ).scalars().all()
    assert [(h.datum, h.anteile, h.quelle) for h in holdings] == [
        (date(2026, 9, 30), Decimal("50"), "paperless_snapshot"),
        (date(2026, 10, 5), Decimal("54"), "paperless_delta"),
    ]
    invests = db_session.execute(select(WknInvestDatum)).scalars().all()
    assert len(invests) == 1
    assert invests[0].invest == Decimal("200.00")


async def test_anchor_protection_ignores_tx_on_or_before_anchor_and_preserves_manual(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    consors_id = sample_etfs["A1XB5U"].id
    scalable_id = sample_etfs["A2PKXG"].id
    db_session.add_all(
        [
            WknBestandDatum(
                wkn_id=consors_id,
                datum=date(2026, 10, 10),
                anteile=Decimal("80.000000"),
                quelle="manual",
            ),
            WknBestandDatum(
                wkn_id=scalable_id,
                datum=date(2026, 9, 30),
                anteile=Decimal("25.000000"),
                quelle="paperless_delta",
            ),
        ]
    )
    db_session.commit()

    docs = [
        # Snapshot on same date as manual -> skipped_manual_exists
        _make_doc(
            301,
            "Quartalsdepotauszug Consorsbank 10.10.2026",
            _consors_snapshot("10.10.2026", [("99,00000", "A1XB5U", "LU1781541179")]),
        ),
        # Consors tx on same date and before manual anchor -> skipped_before_anchor
        _make_doc(
            302,
            "KAUF A1XB5U 20261005",
            _consors_order(
                "KAUF", "05.10.2026", "ORD-OLD", "A1XB5U", "LU1781541179", "3,00000", "60,00"
            ),
        ),
        _make_doc(
            303,
            "KAUF A1XB5U 20261010",
            _consors_order(
                "KAUF", "10.10.2026", "ORD-EQ", "A1XB5U", "LU1781541179", "2,00000", "40,00"
            ),
        ),
        # Snapshot on same date as paperless_delta -> replaces with paperless_snapshot
        _make_doc(
            304,
            "Depotauszug Scalable Capital 30.09.2026",
            _scalable_snapshot("30.09.2026", [("30.5000", "IE00BK5BQT80")]),
        ),
        # Scalable tx before snapshot anchor -> skipped_before_anchor
        _make_doc(
            305,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "29.09.2026",
                        "Kauf eines Finanzinstruments",
                        "-100,00",
                        "2,000000",
                        "IE00BK5BQT80",
                    ),
                    (
                        "30.09.2026",
                        "Kauf eines Finanzinstruments",
                        "-50,00",
                        "1,000000",
                        "IE00BK5BQT80",
                    ),
                ]
            ),
        ),
    ]
    fake = FakePaperlessService(docs)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 1),
    )

    result = await service.scan_and_import(session=db_session)

    assert result.applied_snapshots == 1
    assert result.applied_deltas == 0
    assert result.added_investments == 2
    assert result.skipped_count == 5

    # Manual row untouched
    consors_row = db_session.execute(
        select(WknBestandDatum).where(
            WknBestandDatum.wkn_id == consors_id,
            WknBestandDatum.datum == date(2026, 10, 10),
        )
    ).scalar_one()
    assert consors_row.anteile == Decimal("80")
    assert consors_row.quelle == "manual"

    # Delta row replaced by snapshot
    scalable_row = db_session.execute(
        select(WknBestandDatum).where(
            WknBestandDatum.wkn_id == scalable_id,
            WknBestandDatum.datum == date(2026, 9, 30),
        )
    ).scalar_one()
    assert scalable_row.anteile == Decimal("30.5")
    assert scalable_row.quelle == "paperless_snapshot"

    # Verify import log statuses
    statuses = {
        (log.paperless_doc_id, log.datum): log.status
        for log in db_session.execute(select(PaperlessImportLog)).scalars().all()
    }
    assert statuses[(301, date(2026, 10, 10))] == "skipped_manual_exists"
    assert statuses[(302, date(2026, 10, 5))] == "skipped_before_anchor"
    assert statuses[(303, date(2026, 10, 10))] == "skipped_before_anchor"
    assert statuses[(304, date(2026, 9, 30))] == "applied"
    assert statuses[(305, date(2026, 9, 29))] == "skipped_before_anchor"
    assert statuses[(305, date(2026, 9, 30))] == "skipped_before_anchor"
    # Scalable buys on/before anchor still record investments (holdings protected).
    invests = db_session.execute(
        select(WknInvestDatum).order_by(WknInvestDatum.datum)
    ).scalars().all()
    assert [(inv.wkn_id, inv.datum, inv.invest) for inv in invests] == [
        (scalable_id, date(2026, 9, 29), Decimal("100.00")),
        (scalable_id, date(2026, 9, 30), Decimal("50.00")),
    ]


async def test_retroactive_delta_recomputes_subsequent_deltas_and_clamps_zero(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    consors_id = sample_etfs["A1XB5U"].id
    stock_id = sample_etfs["USCORP"].id
    db_session.add_all(
        [
            # Anchor + existing delta for retroactive recompute
            WknBestandDatum(
                wkn_id=consors_id,
                datum=date(2026, 9, 30),
                anteile=Decimal("100.000000"),
                quelle="manual",
            ),
            WknBestandDatum(
                wkn_id=consors_id,
                datum=date(2026, 10, 15),
                anteile=Decimal("110.000000"),
                quelle="paperless_delta",
            ),
            PaperlessImportLog(
                paperless_doc_id=400,
                entry_key="consors_order:ORD-OCT15:A1XB5U",
                doc_type="consors_order",
                wkn_id=consors_id,
                identifier="A1XB5U",
                datum=date(2026, 10, 15),
                delta_anteile=Decimal("10.000000"),
                bestand_anteile=Decimal("110.000000"),
                status="applied",
            ),
            # Anchor for zero-clamping oversell test
            WknBestandDatum(
                wkn_id=stock_id,
                datum=date(2026, 9, 30),
                anteile=Decimal("4.000000"),
                quelle="paperless_snapshot",
            ),
        ]
    )
    db_session.commit()

    docs = [
        # Late delta between anchor 2026-09-30 and existing delta 2026-10-15
        _make_doc(
            401,
            "KAUF A1XB5U 20261005",
            _consors_order(
                "KAUF", "05.10.2026", "ORD-LATE", "A1XB5U", "LU1781541179", "5,00000", "100,00"
            ),
        ),
        # Sale exceeding holdings (4.0 - 10.0 -> clamped to 0)
        _make_doc(
            402,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "06.10.2026",
                        "Verkauf eines Finanzinstruments",
                        "+500,00",
                        "10,000000",
                        "US5949181045",
                    )
                ]
            ),
        ),
    ]
    fake = FakePaperlessService(docs)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
    )

    result = await service.scan_and_import(session=db_session)
    assert result.applied_deltas == 2

    consors_rows = db_session.execute(
        select(WknBestandDatum)
        .where(WknBestandDatum.wkn_id == consors_id)
        .order_by(WknBestandDatum.datum)
    ).scalars().all()
    assert [(r.datum, r.anteile, r.quelle) for r in consors_rows] == [
        (date(2026, 9, 30), Decimal("100"), "manual"),
        (date(2026, 10, 5), Decimal("105"), "paperless_delta"),
        (date(2026, 10, 15), Decimal("115"), "paperless_delta"),
    ]

    stock_rows = db_session.execute(
        select(WknBestandDatum)
        .where(WknBestandDatum.wkn_id == stock_id)
        .order_by(WknBestandDatum.datum)
    ).scalars().all()
    assert [(r.datum, r.anteile, r.quelle) for r in stock_rows] == [
        (date(2026, 9, 30), Decimal("4"), "paperless_snapshot"),
        (date(2026, 10, 6), Decimal("0"), "paperless_delta"),
    ]


async def test_scalable_same_day_buys_sum_invest_and_holdings(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    db_session.add(
        WknBestandDatum(
            wkn_id=sample_etfs["A2PKXG"].id,
            datum=date(2026, 9, 30),
            anteile=Decimal("10.000000"),
            quelle="paperless_snapshot",
        )
    )
    db_session.commit()

    docs = [
        _make_doc(
            501,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "02.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-150,00",
                        "1,250000",
                        "IE00BK5BQT80",
                    ),
                    (
                        "02.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-150,00",
                        "1,250000",
                        "IE00BK5BQT80",
                    ),
                ]
            ),
        )
    ]
    fake = FakePaperlessService(docs)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
    )

    result = await service.scan_and_import(session=db_session)
    assert result.applied_deltas == 2
    assert result.added_investments == 2

    holding = db_session.execute(
        select(WknBestandDatum).where(
            WknBestandDatum.wkn_id == sample_etfs["A2PKXG"].id,
            WknBestandDatum.datum == date(2026, 10, 2),
        )
    ).scalar_one()
    assert holding.anteile == Decimal("12.5")
    assert holding.quelle == "paperless_delta"

    invests = db_session.execute(select(WknInvestDatum)).scalars().all()
    assert len(invests) == 1
    assert invests[0].datum == date(2026, 10, 2)
    assert invests[0].invest == Decimal("300.00")


async def test_scalable_existing_invest_not_double_counted(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    etf_id = sample_etfs["A2PKXG"].id
    db_session.add_all(
        [
            WknBestandDatum(
                wkn_id=etf_id,
                datum=date(2026, 9, 30),
                anteile=Decimal("20.000000"),
                quelle="paperless_snapshot",
            ),
            WknInvestDatum(
                wkn_id=etf_id,
                datum=date(2026, 10, 2),
                invest=Decimal("500.00"),
            ),
        ]
    )
    db_session.commit()

    docs = [
        _make_doc(
            601,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "02.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-150,00",
                        "3,000000",
                        "IE00BK5BQT80",
                    )
                ]
            ),
        )
    ]
    fake = FakePaperlessService(docs)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
    )

    result = await service.scan_and_import(session=db_session)
    assert result.applied_deltas == 1
    assert result.added_investments == 0
    assert result.skipped_count == 1

    # Pre-existing invest preserved unchanged
    invest = db_session.execute(select(WknInvestDatum)).scalar_one()
    assert invest.invest == Decimal("500.00")

    # Holding delta still applied
    holding = db_session.execute(
        select(WknBestandDatum).where(
            WknBestandDatum.wkn_id == etf_id,
            WknBestandDatum.datum == date(2026, 10, 2),
        )
    ).scalar_one()
    assert holding.anteile == Decimal("23")

    log = db_session.execute(select(PaperlessImportLog)).scalar_one()
    assert log.status == "skipped_duplicate_invest"
    assert log.bestand_anteile == Decimal("23")


async def test_unknown_security_skipped_and_logged(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    del sample_etfs
    docs = [
        _make_doc(
            701,
            "Depotauszug Scalable Capital 30.09.2026",
            _scalable_snapshot("30.09.2026", [("12.0000", "GB00BLD4ZM24")]),
        ),
        _make_doc(
            702,
            "KAUF UNKNOWN 20261005",
            _consors_order(
                "KAUF", "05.10.2026", "ORD-UNK", "ZZ9999", "XX0000000001", "1,00000", "50,00"
            ),
        ),
        _make_doc(
            703,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "06.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-75,00",
                        "1,500000",
                        "LU0000000099",
                    )
                ]
            ),
        ),
    ]
    fake = FakePaperlessService(docs)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
    )

    result = await service.scan_and_import(session=db_session)
    assert result.applied_snapshots == 0
    assert result.applied_deltas == 0
    assert result.added_investments == 0
    assert result.skipped_count == 3
    assert db_session.execute(select(WknBestandDatum)).scalars().all() == []
    assert db_session.execute(select(WknInvestDatum)).scalars().all() == []

    logs = db_session.execute(
        select(PaperlessImportLog).order_by(PaperlessImportLog.paperless_doc_id)
    ).scalars().all()
    assert len(logs) == 3
    assert all(log.status == "skipped_unknown_security" for log in logs)
    assert all(log.wkn_id is None for log in logs)
    assert all(log.invest_betrag is None for log in logs)
    assert [log.identifier for log in logs] == ["GB00BLD4ZM24", "ZZ9999", "LU0000000099"]


async def test_dry_run_leaves_db_and_paperless_untouched(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    del sample_etfs
    docs = [
        _make_doc(
            801,
            "Depotauszug Scalable Capital 30.09.2026",
            _scalable_snapshot("30.09.2026", [("40.0000", "IE00BK5BQT80")]),
        ),
        _make_doc(
            802,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "05.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-100,00",
                        "2,000000",
                        "IE00BK5BQT80",
                    ),
                    (
                        "05.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-50,00",
                        "1,000000",
                        "IE00BK5BQT80",
                    ),
                ]
            ),
        ),
    ]
    fake = FakePaperlessService(docs)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
        processed_tag="DepotImportiert",
    )

    result = await service.scan_and_import(session=db_session, dry_run=True)
    assert result.scanned_docs == 2
    assert result.relevant_docs == 2
    assert result.applied_snapshots == 1
    assert result.applied_deltas == 2
    assert result.added_investments == 2
    assert result.tagged_docs == 0
    assert result.details[-1]["bestand_anteile"] == 43.0

    # Zero DB writes & zero tagging API calls
    assert db_session.execute(select(WknBestandDatum)).scalars().all() == []
    assert db_session.execute(select(WknInvestDatum)).scalars().all() == []
    assert db_session.execute(select(PaperlessImportLog)).scalars().all() == []
    assert fake.get_or_create_tag_calls == []
    assert fake.add_tag_calls == []


async def test_tagging_failure_preserves_db_commit_and_empty_tag_disables(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    del sample_etfs
    # Case 1: add_tag_to_document returns False
    docs_false = [
        _make_doc(
            901,
            "Depotauszug Scalable Capital 30.09.2026",
            _scalable_snapshot("30.09.2026", [("15.0000", "IE00BK5BQT80")]),
        )
    ]
    fake_false = FakePaperlessService(docs_false, add_tag_result=False)
    service_false = PaperlessDepotService(
        paperless_service=fake_false,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
        processed_tag="DepotImportiert",
    )
    res_false = await service_false.scan_and_import(session=db_session)
    assert res_false.applied_snapshots == 1
    assert res_false.tagged_docs == 0
    assert len(db_session.execute(select(WknBestandDatum)).scalars().all()) == 1

    # Case 2: add_tag_to_document raises exception
    docs_exc = [
        _make_doc(
            902,
            "Depotauszug Scalable Capital 01.10.2026",
            _scalable_snapshot("01.10.2026", [("16.0000", "IE00BK5BQT80")]),
        )
    ]
    fake_exc = FakePaperlessService(docs_exc, add_tag_exc=RuntimeError("Paperless down"))
    service_exc = PaperlessDepotService(
        paperless_service=fake_exc,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
        processed_tag="DepotImportiert",
    )
    res_exc = await service_exc.scan_and_import(session=db_session)
    assert res_exc.applied_snapshots == 1
    assert res_exc.tagged_docs == 0
    assert len(db_session.execute(select(WknBestandDatum)).scalars().all()) == 2

    # Case 3: empty processed_tag disables all tag API calls
    docs_no_tag = [
        _make_doc(
            903,
            "Depotauszug Scalable Capital 02.10.2026",
            _scalable_snapshot("02.10.2026", [("17.0000", "IE00BK5BQT80")]),
        )
    ]
    fake_no_tag = FakePaperlessService(docs_no_tag)
    service_no_tag = PaperlessDepotService(
        paperless_service=fake_no_tag,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
        processed_tag="",
    )
    res_no_tag = await service_no_tag.scan_and_import(session=db_session)
    assert res_no_tag.applied_snapshots == 1
    assert res_no_tag.tagged_docs == 0
    assert fake_no_tag.get_or_create_tag_calls == []
    assert fake_no_tag.add_tag_calls == []
    assert len(db_session.execute(select(WknBestandDatum)).scalars().all()) == 3


async def test_scalable_buy_before_anchor_records_invest_and_respects_existing(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    etf_id = sample_etfs["A2PKXG"].id
    db_session.add_all(
        [
            WknBestandDatum(
                wkn_id=etf_id,
                datum=date(2026, 9, 30),
                anteile=Decimal("50.000000"),
                quelle="paperless_snapshot",
            ),
            WknInvestDatum(
                wkn_id=etf_id,
                datum=date(2026, 9, 20),
                invest=Decimal("400.00"),
            ),
        ]
    )
    db_session.commit()

    docs = [
        _make_doc(
            910,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "15.09.2026",
                        "Kauf eines Finanzinstruments",
                        "-150,00",
                        "3,000000",
                        "IE00BK5BQT80",
                    ),
                    (
                        "20.09.2026",
                        "Kauf eines Finanzinstruments",
                        "-120,00",
                        "2,500000",
                        "IE00BK5BQT80",
                    ),
                ]
            ),
        ),
        # Post-anchor late delta triggers recompute; before-anchor buys must not replay.
        _make_doc(
            911,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "05.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-50,00",
                        "1,000000",
                        "IE00BK5BQT80",
                    )
                ]
            ),
        ),
    ]
    fake = FakePaperlessService(docs)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 1),
    )

    result = await service.scan_and_import(session=db_session)
    assert result.applied_snapshots == 0
    assert result.applied_deltas == 1
    assert result.added_investments == 2  # 15.09 before anchor + 05.10 after anchor
    assert result.skipped_count == 2  # 15.09 and 20.09 counted once each

    # Holdings only reflect anchor + post-anchor delta
    holdings = db_session.execute(
        select(WknBestandDatum)
        .where(WknBestandDatum.wkn_id == etf_id)
        .order_by(WknBestandDatum.datum)
    ).scalars().all()
    assert [(h.datum, h.anteile, h.quelle) for h in holdings] == [
        (date(2026, 9, 30), Decimal("50"), "paperless_snapshot"),
        (date(2026, 10, 5), Decimal("51"), "paperless_delta"),
    ]

    # 15.09 invested recorded, 20.09 pre-existing untouched, 05.10 recorded
    invests = db_session.execute(
        select(WknInvestDatum)
        .where(WknInvestDatum.wkn_id == etf_id)
        .order_by(WknInvestDatum.datum)
    ).scalars().all()
    assert [(inv.datum, inv.invest) for inv in invests] == [
        (date(2026, 9, 15), Decimal("150.00")),
        (date(2026, 9, 20), Decimal("400.00")),
        (date(2026, 10, 5), Decimal("50.00")),
    ]

    logs = {
        log.datum: log
        for log in db_session.execute(select(PaperlessImportLog)).scalars().all()
    }
    assert logs[date(2026, 9, 15)].status == "skipped_before_anchor"
    assert logs[date(2026, 9, 15)].bestand_anteile is None
    assert logs[date(2026, 9, 15)].invest_betrag == Decimal("150.00")
    assert logs[date(2026, 9, 15)].hinweis == (
        "Bestand durch Anker geschützt; Investition gebucht"
    )

    assert logs[date(2026, 9, 20)].status == "skipped_before_anchor"
    assert logs[date(2026, 9, 20)].bestand_anteile is None
    assert logs[date(2026, 9, 20)].invest_betrag is None
    assert logs[date(2026, 9, 20)].hinweis == (
        "Bestand durch Anker geschützt; Investition bereits vorhanden"
    )


async def test_invalid_ocr_date_document_skipped_without_aborting_batch(
    db_session: Session,
    sample_etfs: dict[str, Etf],
    caplog: pytest.LogCaptureFixture,
) -> None:
    del sample_etfs
    docs = [
        _make_doc(
            930,
            "Quartalsdepotauszug Consorsbank OCR kaputt 1",
            _consors_snapshot("31.02.2026", [("10,00000", "A1XB5U", "LU1781541179")]),
        ),
        _make_doc(
            931,
            "Depotauszug Scalable Capital OCR kaputt 2",
            _scalable_snapshot("00.00.2026", [("5.0000", "IE00BK5BQT80")]),
        ),
        _make_doc(
            932,
            "Depotauszug Scalable Capital 30.09.2026",
            _scalable_snapshot("30.09.2026", [("22.0000", "IE00BK5BQT80")]),
        ),
    ]
    fake = FakePaperlessService(docs, tag_id=55)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 1, 1),
        processed_tag="DepotImportiert",
    )

    with caplog.at_level("WARNING"):
        result = await service.scan_and_import(session=db_session)

    assert result.scanned_docs == 3
    assert result.relevant_docs == 1
    assert result.applied_snapshots == 1
    assert result.tagged_docs == 1
    holdings = db_session.execute(select(WknBestandDatum)).scalars().all()
    assert len(holdings) == 1
    assert holdings[0].datum == date(2026, 9, 30)
    assert holdings[0].anteile == Decimal("22")
    assert "930" in caplog.text
    assert "931" in caplog.text


async def test_same_day_late_buy_before_clamped_sell_replays_canonically(
    db_session: Session,
    sample_etfs: dict[str, Etf],
) -> None:
    stock_id = sample_etfs["USCORP"].id
    db_session.add_all(
        [
            WknBestandDatum(
                wkn_id=stock_id,
                datum=date(2026, 9, 30),
                anteile=Decimal("4.000000"),
                quelle="paperless_snapshot",
            ),
            # Existing sell on 2026-10-06 (doc 952) that clamped balance from 4 to 0.
            WknBestandDatum(
                wkn_id=stock_id,
                datum=date(2026, 10, 6),
                anteile=Decimal("0.000000"),
                quelle="paperless_delta",
            ),
            PaperlessImportLog(
                paperless_doc_id=952,
                entry_key="scalable_tx:2026-10-06:US5949181045:-:10.000000:500.00:1",
                doc_type="scalable_tx",
                wkn_id=stock_id,
                identifier="US5949181045",
                datum=date(2026, 10, 6),
                delta_anteile=Decimal("-10.000000"),
                bestand_anteile=Decimal("0.000000"),
                status="applied",
            ),
        ]
    )
    db_session.commit()

    # Late same-day buy (doc 951 < doc 952) must replay BEFORE the sell:
    # 4 + 10 = 14, then 14 - 10 = 4 (not 0 + 10 = 10).
    docs = [
        _make_doc(
            951,
            "Kontoauszug Broker Scalable Capital",
            _scalable_kontoauszug(
                [
                    (
                        "06.10.2026",
                        "Kauf eines Finanzinstruments",
                        "-500,00",
                        "10,000000",
                        "US5949181045",
                    )
                ]
            ),
        )
    ]
    fake = FakePaperlessService(docs)
    service = PaperlessDepotService(
        paperless_service=fake,  # type: ignore[arg-type]
        min_date=date(2026, 9, 30),
    )

    result = await service.scan_and_import(session=db_session)
    assert result.applied_deltas == 1
    assert result.added_investments == 1

    stock_row = db_session.execute(
        select(WknBestandDatum).where(
            WknBestandDatum.wkn_id == stock_id,
            WknBestandDatum.datum == date(2026, 10, 6),
        )
    ).scalar_one()
    assert stock_row.anteile == Decimal("4")
    assert stock_row.quelle == "paperless_delta"
