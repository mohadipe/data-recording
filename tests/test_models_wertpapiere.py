import datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from data_recorder.core.database import Base
from data_recorder.models import PaperlessImportLog
from data_recorder.models.wertpapiere import (
    Etf,
    HibiscusImportLog,
    WknBestandDatum,
    WknErtragDatum,
    WknInvestDatum,
    WknKursDatum,
    WknWertDatum,
)


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": {"verbrauch": None, "wertpapiere": None}},
    )
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


def test_etf_crud(db_session: Session):
    etf = Etf(
        wkn="A1T8FV",
        isin="IE00B4L5Y983",
        name="iShares Core MSCI World UCITS ETF",
        ticker_yahoo="EUNL.DE",
        typ="ETF",
        depot="scalable_capital",
        handelsplatz="gettex",
        aktiv=True,
    )
    db_session.add(etf)
    db_session.commit()

    saved = db_session.execute(select(Etf).where(Etf.wkn == "A1T8FV")).scalar_one()
    assert saved.id is not None
    assert saved.isin == "IE00B4L5Y983"
    assert saved.name == "iShares Core MSCI World UCITS ETF"
    assert saved.ticker_yahoo == "EUNL.DE"
    assert saved.typ == "ETF"
    assert saved.depot == "scalable_capital"
    assert saved.handelsplatz == "gettex"
    assert saved.aktiv is True

    assert repr(saved).startswith("<Etf")
    assert "scalable_capital" in repr(saved)

    # Update
    saved.ticker_yahoo = "EUNL.TG"
    saved.depot = "cortal_consors"
    saved.handelsplatz = "tradegate"
    db_session.commit()
    assert db_session.get(Etf, saved.id).ticker_yahoo == "EUNL.TG"
    assert db_session.get(Etf, saved.id).depot == "cortal_consors"
    assert db_session.get(Etf, saved.id).handelsplatz == "tradegate"

    # Delete
    db_session.delete(saved)
    db_session.commit()
    assert db_session.get(Etf, saved.id) is None


def test_wkn_invest_datum_crud_and_relationship(db_session: Session):
    etf = Etf(wkn="A1XB5U", name="Xtrackers MSCI Emerging Markets")
    db_session.add(etf)
    db_session.commit()

    invest = WknInvestDatum(
        wkn_id=etf.id,
        datum=datetime.date(2025, 1, 2),
        invest=Decimal("150.00"),
    )
    db_session.add(invest)
    db_session.commit()

    saved = db_session.execute(
        select(WknInvestDatum).where(WknInvestDatum.wkn_id == etf.id)
    ).scalar_one()
    assert saved.id is not None
    assert saved.invest == Decimal("150.00")
    assert saved.etf.wkn == "A1XB5U"
    assert len(etf.invest_daten) == 1
    assert etf.invest_daten[0].id == saved.id
    assert repr(saved).startswith("<WknInvestDatum")

    # Update
    saved.invest = Decimal("200.00")
    db_session.commit()
    assert db_session.get(WknInvestDatum, saved.id).invest == Decimal("200.00")

    # Delete
    db_session.delete(saved)
    db_session.commit()
    assert db_session.get(WknInvestDatum, saved.id) is None


def test_wkn_wert_datum_crud_and_relationship(db_session: Session):
    etf = Etf(wkn="LYX0CA", name="Lyxor Core DAX")
    db_session.add(etf)
    db_session.commit()

    wert = WknWertDatum(
        wkn_id=etf.id,
        datum=datetime.date(2025, 1, 15),
        wert=Decimal("4520.80"),
    )
    db_session.add(wert)
    db_session.commit()

    saved = db_session.execute(
        select(WknWertDatum).where(WknWertDatum.wkn_id == etf.id)
    ).scalar_one()
    assert saved.id is not None
    assert saved.wert == Decimal("4520.80")
    assert saved.etf.wkn == "LYX0CA"
    assert len(etf.wert_daten) == 1
    assert etf.wert_daten[0].id == saved.id
    assert repr(saved).startswith("<WknWertDatum")

    # Update
    saved.wert = Decimal("4600.00")
    db_session.commit()
    assert db_session.get(WknWertDatum, saved.id).wert == Decimal("4600.00")

    # Delete
    db_session.delete(saved)
    db_session.commit()
    assert db_session.get(WknWertDatum, saved.id) is None


def test_wkn_ertrag_datum_crud_and_relationship(db_session: Session):
    etf = Etf(wkn="A1JT1B", name="Vanguard FTSE All-World High Dividend Yield")
    db_session.add(etf)
    db_session.commit()

    ertrag = WknErtragDatum(
        wkn_id=etf.id,
        datum=datetime.date(2025, 6, 20),
        betrag=Decimal("45.60"),
        typ="DIVIDENDE",
    )
    db_session.add(ertrag)
    db_session.commit()

    saved = db_session.execute(
        select(WknErtragDatum).where(WknErtragDatum.wkn_id == etf.id)
    ).scalar_one()
    assert saved.id is not None
    assert saved.betrag == Decimal("45.60")
    assert saved.typ == "DIVIDENDE"
    assert saved.etf.wkn == "A1JT1B"
    assert len(etf.ertrag_daten) == 1
    assert etf.ertrag_daten[0].id == saved.id
    assert repr(saved).startswith("<WknErtragDatum")

    # Update
    saved.betrag = Decimal("48.10")
    db_session.commit()
    assert db_session.get(WknErtragDatum, saved.id).betrag == Decimal("48.10")

    # Delete
    db_session.delete(saved)
    db_session.commit()
    assert db_session.get(WknErtragDatum, saved.id) is None


def test_hibiscus_import_log_crud(db_session: Session):
    etf = Etf(wkn="A1T8FV", name="iShares Core MSCI World")
    db_session.add(etf)
    db_session.commit()

    log_entry = HibiscusImportLog(
        hibiscus_umsatz_id=5001,
        wkn_id=etf.id,
        typ="SPARPLAN",
        datum=datetime.date(2025, 4, 1),
        betrag=Decimal("150.00"),
        verwendungszweck="Wertpapier-Sparplan WKN: A1T8FV",
    )
    db_session.add(log_entry)
    db_session.commit()

    saved = db_session.execute(
        select(HibiscusImportLog).where(HibiscusImportLog.hibiscus_umsatz_id == 5001)
    ).scalar_one()
    assert saved.id is not None
    assert saved.hibiscus_umsatz_id == 5001
    assert saved.wkn_id == etf.id
    assert saved.typ == "SPARPLAN"
    assert saved.datum == datetime.date(2025, 4, 1)
    assert saved.betrag == Decimal("150.00")
    assert saved.verwendungszweck == "Wertpapier-Sparplan WKN: A1T8FV"
    assert repr(saved).startswith("<HibiscusImportLog")

    # Delete
    db_session.delete(saved)
    db_session.commit()
    assert db_session.get(HibiscusImportLog, saved.id) is None


def test_wkn_kurs_datum_crud_and_relationship(db_session: Session):
    etf = Etf(wkn="A1T8FV", name="iShares Core MSCI World")
    db_session.add(etf)
    db_session.commit()

    kurs = WknKursDatum(
        wkn_id=etf.id,
        datum=datetime.date(2026, 9, 25),
        kurs=Decimal("128.8850"),
    )
    db_session.add(kurs)
    db_session.commit()

    saved = db_session.execute(
        select(WknKursDatum).where(WknKursDatum.wkn_id == etf.id)
    ).scalar_one()
    assert saved.id is not None
    assert saved.kurs == Decimal("128.8850")
    assert saved.datum == datetime.date(2026, 9, 25)
    assert saved.erfasst_am is not None
    assert saved.etf.wkn == "A1T8FV"
    assert len(etf.kurs_daten) == 1
    assert etf.kurs_daten[0].id == saved.id
    assert repr(saved).startswith("<WknKursDatum")

    # Update
    saved.kurs = Decimal("129.5000")
    db_session.commit()
    assert db_session.get(WknKursDatum, saved.id).kurs == Decimal("129.5000")

    # Delete
    db_session.delete(saved)
    db_session.commit()
    assert db_session.get(WknKursDatum, saved.id) is None


def test_wkn_bestand_datum_crud_and_relationship(db_session: Session):
    etf = Etf(wkn="A1T8FV", name="iShares Core MSCI World")
    db_session.add(etf)
    db_session.commit()

    bestand = WknBestandDatum(
        wkn_id=etf.id,
        datum=datetime.date(2026, 9, 28),
        anteile=Decimal("159.432156"),
    )
    db_session.add(bestand)
    db_session.commit()

    saved = db_session.execute(
        select(WknBestandDatum).where(WknBestandDatum.wkn_id == etf.id)
    ).scalar_one()
    assert saved.id is not None
    assert saved.anteile == Decimal("159.432156")
    assert saved.quelle == "manual"
    assert saved.datum == datetime.date(2026, 9, 28)
    assert saved.erfasst_am is not None
    assert saved.etf.wkn == "A1T8FV"
    assert len(etf.bestand_daten) == 1
    assert etf.bestand_daten[0].id == saved.id
    assert repr(saved).startswith("<WknBestandDatum")
    assert "quelle='manual'" in repr(saved)

    # Update
    saved.anteile = Decimal("165.000000")
    db_session.commit()
    assert db_session.get(WknBestandDatum, saved.id).anteile == Decimal("165.000000")

    # Delete
    db_session.delete(saved)
    db_session.commit()
    assert db_session.get(WknBestandDatum, saved.id) is None


def test_paperless_import_log_crud(db_session: Session):
    etf = Etf(wkn="A1T8FV", isin="IE00B4L5Y983", name="iShares Core MSCI World")
    db_session.add(etf)
    db_session.commit()

    log_entry = PaperlessImportLog(
        paperless_doc_id=6379,
        entry_key="scalable_tx:2026-10-05:IE00B4L5Y983:1",
        doc_type="scalable_tx",
        wkn_id=etf.id,
        identifier="IE00B4L5Y983",
        datum=datetime.date(2026, 10, 5),
        delta_anteile=Decimal("8.269018"),
        bestand_anteile=Decimal("167.701174"),
        invest_betrag=Decimal("150.00"),
        status="applied",
        hinweis="Sparplan Kauf",
    )
    db_session.add(log_entry)
    db_session.commit()

    saved = db_session.execute(
        select(PaperlessImportLog).where(PaperlessImportLog.paperless_doc_id == 6379)
    ).scalar_one()
    assert saved.id is not None
    assert saved.paperless_doc_id == 6379
    assert saved.entry_key == "scalable_tx:2026-10-05:IE00B4L5Y983:1"
    assert saved.doc_type == "scalable_tx"
    assert saved.wkn_id == etf.id
    assert saved.identifier == "IE00B4L5Y983"
    assert saved.datum == datetime.date(2026, 10, 5)
    assert saved.delta_anteile == Decimal("8.269018")
    assert saved.bestand_anteile == Decimal("167.701174")
    assert saved.invest_betrag == Decimal("150.00")
    assert saved.status == "applied"
    assert saved.hinweis == "Sparplan Kauf"
    assert saved.imported_at is not None
    assert saved.etf is not None
    assert saved.etf.wkn == "A1T8FV"
    assert repr(saved).startswith("<PaperlessImportLog")

    # Duplicate (paperless_doc_id, entry_key) must violate unique constraint
    duplicate = PaperlessImportLog(
        paperless_doc_id=6379,
        entry_key="scalable_tx:2026-10-05:IE00B4L5Y983:1",
        doc_type="scalable_tx",
        datum=datetime.date(2026, 10, 5),
        status="applied",
    )
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Delete original
    db_session.delete(saved)
    db_session.commit()
    assert db_session.get(PaperlessImportLog, saved.id) is None

