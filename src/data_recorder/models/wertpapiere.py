import datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from data_recorder.core.database import Base


class Etf(Base):
    """ETF- und Wertpapier-Stammdaten im Schema wertpapiere."""

    __tablename__ = "etf"
    __table_args__: ClassVar[tuple[Any, ...]] = (
        UniqueConstraint("wkn", name="uq_etf_wkn"),
        {"schema": "wertpapiere"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wkn: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    isin: Mapped[str | None] = mapped_column(String(12), nullable=True, unique=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ticker_yahoo: Mapped[str | None] = mapped_column(String(50), nullable=True)
    typ: Mapped[str] = mapped_column(String(50), nullable=False, default="ETF")
    depot: Mapped[str] = mapped_column(
        String(50), nullable=False, default="cortal_consors", index=True
    )
    handelsplatz: Mapped[str] = mapped_column(
        String(50), nullable=False, default="tradegate"
    )
    aktiv: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    invest_daten: Mapped[list["WknInvestDatum"]] = relationship(
        "WknInvestDatum",
        back_populates="etf",
        cascade="all, delete-orphan",
    )
    wert_daten: Mapped[list["WknWertDatum"]] = relationship(
        "WknWertDatum",
        back_populates="etf",
        cascade="all, delete-orphan",
    )
    ertrag_daten: Mapped[list["WknErtragDatum"]] = relationship(
        "WknErtragDatum",
        back_populates="etf",
        cascade="all, delete-orphan",
    )
    kurs_daten: Mapped[list["WknKursDatum"]] = relationship(
        "WknKursDatum",
        back_populates="etf",
        cascade="all, delete-orphan",
    )
    bestand_daten: Mapped[list["WknBestandDatum"]] = relationship(
        "WknBestandDatum",
        back_populates="etf",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return (
            f"<Etf(id={self.id}, wkn='{self.wkn}', name='{self.name}', "
            f"depot='{self.depot}', handelsplatz='{self.handelsplatz}', "
            f"ticker='{self.ticker_yahoo}', aktiv={self.aktiv})>"
        )


class WknInvestDatum(Base):
    """Monatliche Sparplan-Investitionsbeträge im Schema wertpapiere."""

    __tablename__ = "wkn_invest_datum"
    __table_args__: ClassVar[tuple[Any, ...]] = (
        UniqueConstraint("wkn_id", "datum", name="uq_wkn_invest_wkn_datum"),
        {"schema": "wertpapiere"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wkn_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("wertpapiere.etf.id"),
        nullable=False,
        index=True,
    )
    datum: Mapped[datetime.date] = mapped_column(Date, nullable=False, index=True)
    invest: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    etf: Mapped[Etf] = relationship("Etf", back_populates="invest_daten")

    def __repr__(self) -> str:
        return f"<WknInvestDatum(id={self.id}, wkn_id={self.wkn_id}, datum={self.datum}, invest={self.invest})>"


class WknWertDatum(Base):
    """Historische Depotwerte / Kurswerte im Schema wertpapiere."""

    __tablename__ = "wkn_wert_datum"
    __table_args__: ClassVar[tuple[Any, ...]] = (
        UniqueConstraint("wkn_id", "datum", name="uq_wkn_wert_wkn_datum"),
        {"schema": "wertpapiere"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wkn_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("wertpapiere.etf.id"),
        nullable=False,
        index=True,
    )
    datum: Mapped[datetime.date] = mapped_column(Date, nullable=False, index=True)
    wert: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    etf: Mapped[Etf] = relationship("Etf", back_populates="wert_daten")

    def __repr__(self) -> str:
        return f"<WknWertDatum(id={self.id}, wkn_id={self.wkn_id}, datum={self.datum}, wert={self.wert})>"


class WknErtragDatum(Base):
    """Erträge, Dividenden und Ausschüttungen im Schema wertpapiere."""

    __tablename__ = "wkn_ertrag_datum"
    __table_args__: ClassVar[tuple[Any, ...]] = (
        UniqueConstraint("wkn_id", "datum", "typ", name="uq_wkn_ertrag_wkn_datum_typ"),
        {"schema": "wertpapiere"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wkn_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("wertpapiere.etf.id"),
        nullable=False,
        index=True,
    )
    datum: Mapped[datetime.date] = mapped_column(Date, nullable=False, index=True)
    betrag: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    typ: Mapped[str] = mapped_column(String(50), nullable=False, default="DIVIDENDE")

    etf: Mapped[Etf] = relationship("Etf", back_populates="ertrag_daten")

    def __repr__(self) -> str:
        return f"<WknErtragDatum(id={self.id}, wkn_id={self.wkn_id}, datum={self.datum}, betrag={self.betrag}, typ='{self.typ}')>"


class WknKursDatum(Base):
    """Tägliche Schlusskurse je Wertpapier im Schema wertpapiere."""

    __tablename__ = "wkn_kurs_datum"
    __table_args__: ClassVar[tuple[Any, ...]] = (
        UniqueConstraint("wkn_id", "datum", name="uq_wkn_kurs_wkn_datum"),
        {"schema": "wertpapiere"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wkn_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("wertpapiere.etf.id"),
        nullable=False,
        index=True,
    )
    datum: Mapped[datetime.date] = mapped_column(Date, nullable=False, index=True)
    kurs: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    erfasst_am: Mapped[datetime.datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.timezone.utc),
    )

    etf: Mapped[Etf] = relationship("Etf", back_populates="kurs_daten")

    def __repr__(self) -> str:
        return f"<WknKursDatum(id={self.id}, wkn_id={self.wkn_id}, datum={self.datum}, kurs={self.kurs})>"


class WknBestandDatum(Base):
    """Stichtags-Anteilsbestände je Wertpapier im Schema wertpapiere."""

    __tablename__ = "wkn_bestand_datum"
    __table_args__: ClassVar[tuple[Any, ...]] = (
        UniqueConstraint("wkn_id", "datum", name="uq_wkn_bestand_wkn_datum"),
        {"schema": "wertpapiere"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wkn_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("wertpapiere.etf.id"),
        nullable=False,
        index=True,
    )
    datum: Mapped[datetime.date] = mapped_column(Date, nullable=False, index=True)
    anteile: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    quelle: Mapped[str] = mapped_column(String(30), nullable=False, default="manual")
    erfasst_am: Mapped[datetime.datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.timezone.utc),
    )

    etf: Mapped[Etf] = relationship("Etf", back_populates="bestand_daten")

    def __repr__(self) -> str:
        return (
            f"<WknBestandDatum(id={self.id}, wkn_id={self.wkn_id}, "
            f"datum={self.datum}, anteile={self.anteile}, quelle='{self.quelle}')>"
        )


class HibiscusImportLog(Base):
    """Tracking-Tabelle für bereits verarbeitete Hibiscus-Umsätze zur Sicherstellung der Idempotenz."""

    __tablename__ = "hibiscus_import_log"
    __table_args__: ClassVar[tuple[Any, ...]] = (
        UniqueConstraint("hibiscus_umsatz_id", name="uq_hibiscus_import_umsatz_id"),
        {"schema": "wertpapiere"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    hibiscus_umsatz_id: Mapped[int] = mapped_column(
        Integer, nullable=False, unique=True, index=True
    )
    wkn_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("wertpapiere.etf.id"),
        nullable=True,
        index=True,
    )
    typ: Mapped[str] = mapped_column(String(50), nullable=False)
    datum: Mapped[datetime.date] = mapped_column(Date, nullable=False, index=True)
    betrag: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    verwendungszweck: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    imported_at: Mapped[datetime.datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.timezone.utc),
    )

    etf: Mapped[Etf | None] = relationship("Etf")

    def __repr__(self) -> str:
        return (
            f"<HibiscusImportLog(id={self.id}, umsatz_id={self.hibiscus_umsatz_id}, "
            f"wkn_id={self.wkn_id}, typ='{self.typ}', datum={self.datum}, betrag={self.betrag})>"
        )


class PaperlessImportLog(Base):
    """Tracking-Tabelle für verarbeitete Paperless-Depotdokumente zur Sicherstellung der Idempotenz."""

    __tablename__ = "paperless_import_log"
    __table_args__: ClassVar[tuple[Any, ...]] = (
        UniqueConstraint(
            "paperless_doc_id",
            "entry_key",
            name="uq_paperless_import_doc_entry",
        ),
        {"schema": "wertpapiere"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    paperless_doc_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    entry_key: Mapped[str] = mapped_column(String(255), nullable=False)
    doc_type: Mapped[str] = mapped_column(String(50), nullable=False)
    wkn_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("wertpapiere.etf.id"),
        nullable=True,
        index=True,
    )
    identifier: Mapped[str | None] = mapped_column(String(50), nullable=True)
    datum: Mapped[datetime.date] = mapped_column(Date, nullable=False, index=True)
    delta_anteile: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    bestand_anteile: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 6), nullable=True
    )
    invest_betrag: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    hinweis: Mapped[str | None] = mapped_column(String(500), nullable=True)
    imported_at: Mapped[datetime.datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.timezone.utc),
    )

    etf: Mapped[Etf | None] = relationship("Etf")

    def __repr__(self) -> str:
        return (
            f"<PaperlessImportLog(id={self.id}, doc_id={self.paperless_doc_id}, "
            f"entry_key='{self.entry_key}', doc_type='{self.doc_type}', "
            f"wkn_id={self.wkn_id}, datum={self.datum}, status='{self.status}')>"
        )
