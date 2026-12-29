import datetime
import logging
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from data_recorder.core.database import get_db_session
from data_recorder.core.templates import templates
from data_recorder.models.wertpapiere import Etf, WknBestandDatum, WknKursDatum
from data_recorder.services.hibiscus_service import HibiscusService
from data_recorder.services.paperless_depot_service import PaperlessDepotService
from data_recorder.services.stock_price_service import StockPriceService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Wertpapiere & Finanzen"])
api_router = APIRouter(prefix="/api/finance", tags=["Wertpapiere & Finanzen"])


class StockPriceItemResponse(BaseModel):
    """Schema for a single stock price quotation."""

    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    wkn_id: int
    wkn: str | None = None
    name: str | None = None
    ticker: str | None = None
    depot: str | None = None
    handelsplatz: str | None = None
    datum: datetime.date
    kurs: float
    wert: float | None = None


class HoldingItemResponse(BaseModel):
    """Schema for an active holding with current price and valuation."""

    model_config = ConfigDict(from_attributes=True)

    wkn_id: int
    wkn: str
    isin: str | None = None
    name: str | None = None
    typ: str = "ETF"
    ticker: str | None = None
    depot: str = "cortal_consors"
    handelsplatz: str = "tradegate"
    anteile: float
    bestand_datum: datetime.date | None = None
    kurs: float | None = None
    kurs_datum: datetime.date | None = None
    gesamtwert: float


class HoldingHistoryItemResponse(BaseModel):
    """Schema for a historical holding record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    wkn_id: int
    wkn: str
    name: str | None = None
    depot: str | None = None
    handelsplatz: str | None = None
    datum: datetime.date
    anteile: float
    erfasst_am: datetime.datetime


class CreateHoldingRequest(BaseModel):
    """Request payload for creating or updating a holding entry."""

    wkn_id: int
    datum: datetime.date
    anteile: Decimal = Field(ge=Decimal("0"), description="Anzahl der Anteile (>= 0)")


class CreateSecurityRequest(BaseModel):
    """Request payload for creating a new security (stock, ETF, fund)."""

    wkn: str = Field(..., min_length=1, max_length=255, description="WKN des Wertpapiers")
    isin: str | None = Field(None, max_length=12, description="12-stellige ISIN")
    name: str | None = Field(None, max_length=255, description="Bezeichnung des Wertpapiers")
    typ: str = Field(
        "ETF", max_length=50, description="Typ des Wertpapiers (z. B. ETF, Aktie, Fonds)"
    )
    ticker_yahoo: str | None = Field(
        None, max_length=50, description="Ticker Symbol (z. B. EUNL.DE)"
    )
    depot: str = Field(
        "cortal_consors",
        max_length=50,
        description="Depot (z. B. cortal_consors, scalable_capital)",
    )
    handelsplatz: str = Field(
        "tradegate", max_length=50, description="Handelsplatz (z. B. tradegate, eix, gettex, xetra)"
    )
    aktiv: bool = True
    initial_anteile: Decimal | None = Field(
        None, ge=Decimal("0"), description="Optionaler Anfangsbestand (Anteile)"
    )
    initial_datum: datetime.date | None = Field(None, description="Stichtag für den Anfangsbestand")


class EtfItemResponse(BaseModel):
    """Schema for security master data."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    wkn: str
    isin: str | None = None
    name: str | None = None
    ticker_yahoo: str | None = None
    typ: str = "ETF"
    depot: str = "cortal_consors"
    handelsplatz: str = "tradegate"
    aktiv: bool = True


class UpdateSecurityRequest(BaseModel):
    """Request payload for updating security master data."""

    name: str | None = None
    isin: str | None = None
    ticker_yahoo: str | None = None
    typ: str | None = None
    depot: str | None = None
    handelsplatz: str | None = None
    aktiv: bool | None = None


class UpdatePricesResponse(BaseModel):
    """Schema for stock prices update response."""

    status: str
    message: str
    updated_count: int
    data: list[StockPriceItemResponse] = []


class ScanHibiscusRequest(BaseModel):
    """Optional filter parameters for Hibiscus scan."""

    account_filters: list[str] | None = None


class HibiscusImportedItemResponse(BaseModel):
    """Schema for a single imported Hibiscus transaction."""

    umsatz_id: int
    wkn: str | None = None
    isin: str | None = None
    typ: str
    datum: str
    betrag: float


class ScanHibiscusResponse(BaseModel):
    """Schema for Hibiscus scan response."""

    status: str
    message: str
    scanned_count: int
    imported_count: int
    skipped_count: int
    sparplaene_count: int
    dividenden_count: int
    details: list[HibiscusImportedItemResponse] = []


class ScanPaperlessDepotRequest(BaseModel):
    """Optional parameters for Paperless depot scan."""

    min_date: datetime.date | None = None
    dry_run: bool = False


class PaperlessDepotItemResponse(BaseModel):
    """Schema for a single Paperless depot scan detail item."""

    doc_id: int
    doc_type: str | None = None
    entry_key: str | None = None
    identifier: str | None = None
    wkn: str | None = None
    datum: str | None = None
    status: str
    delta_anteile: float | None = None
    bestand_anteile: float | None = None
    invest_betrag: float | None = None
    hinweis: str | None = None


class ScanPaperlessDepotResponse(BaseModel):
    """Schema for Paperless depot scan response."""

    status: str
    message: str
    scanned_docs: int
    relevant_docs: int
    applied_snapshots: int
    applied_deltas: int
    added_investments: int
    tagged_docs: int
    skipped_count: int
    details: list[PaperlessDepotItemResponse] = []


def get_wertpapiere_db():
    """Dependency provider for wertpapiere schema database session."""
    for session in get_db_session("wertpapiere"):
        yield session


def get_hibiscus_db():
    """Dependency provider for hibiscus schema database session."""
    for session in get_db_session("hibiscus"):
        yield session


def _serialize_stock_record(record: WknKursDatum) -> StockPriceItemResponse:
    wkn = record.etf.wkn if record.etf else None
    name = record.etf.name if record.etf else None
    ticker = record.etf.ticker_yahoo if record.etf else None
    depot = record.etf.depot if record.etf else None
    handelsplatz = record.etf.handelsplatz if record.etf else None
    kurs_val = float(record.kurs)

    return StockPriceItemResponse(
        id=record.id,
        wkn_id=record.wkn_id,
        wkn=wkn,
        name=name,
        ticker=ticker,
        depot=depot,
        handelsplatz=handelsplatz,
        datum=record.datum,
        kurs=kurs_val,
        wert=kurs_val,
    )


@api_router.post(
    "/update-prices",
    response_model=UpdatePricesResponse,
    summary="Manueller Kursabfrage Trigger",
    description=(
        "Ermittelt für alle aktiven Wertpapiere (optional gefiltert nach Depot) "
        "den aktuellen Schlusskurs und speichert ihn idempotent in wkn_kurs_datum."
    ),
)
async def update_prices(
    depot: str | None = None,
    session: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Manuell ausgelöste Kursaktualisierung für alle aktiven Wertpapiere (optional nach Depot)."""
    service = StockPriceService()
    active_securities = service.get_active_securities(session, depot=depot)

    if not active_securities:
        return UpdatePricesResponse(
            status="ok",
            message="Keine aktiven Wertpapiere zur Kursabfrage vorhanden.",
            updated_count=0,
            data=[],
        )

    records = await service.poll_and_save(session=session, depot=depot)

    if not records:
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={
                "status": "error",
                "message": "Keine Kurse von Kursanbietern ermittelt (Anbieter nicht erreichbar oder keine Kursdaten erhalten).",
                "updated_count": 0,
                "data": [],
            },
        )

    serialized_data = [_serialize_stock_record(r) for r in records]
    return UpdatePricesResponse(
        status="ok",
        message=f"{len(records)} Kurs(e) erfolgreich aktualisiert.",
        updated_count=len(records),
        data=serialized_data,
    )


@api_router.get(
    "/latest",
    response_model=list[StockPriceItemResponse],
    summary="Neueste Kurswerte aller Wertpapiere",
    description="Liefert die jeweils aktuellsten Notierungen aus der Tabelle wkn_kurs_datum.",
)
@api_router.get(
    "/latest-prices",
    response_model=list[StockPriceItemResponse],
    summary="Neueste Kurswerte aller Wertpapiere (Alias)",
    description="Liefert die jeweils aktuellsten Notierungen aus der Tabelle wkn_kurs_datum.",
    include_in_schema=False,
)
async def get_latest_prices(
    session: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Gibt die neuesten erfassten Kurse aus wertpapiere.wkn_kurs_datum zurück."""
    # Find latest date per wkn_id
    subquery = (
        select(
            WknKursDatum.wkn_id,
            func.max(WknKursDatum.datum).label("max_datum"),
        )
        .group_by(WknKursDatum.wkn_id)
        .subquery()
    )

    stmt = (
        select(WknKursDatum)
        .options(joinedload(WknKursDatum.etf))
        .join(
            subquery,
            (WknKursDatum.wkn_id == subquery.c.wkn_id)
            & (WknKursDatum.datum == subquery.c.max_datum),
        )
        .order_by(WknKursDatum.wkn_id)
    )

    records = session.execute(stmt).scalars().all()
    if not records:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Keine Kurswerte in der Datenbank vorhanden.",
        )

    return [_serialize_stock_record(r) for r in records]


@api_router.get(
    "/securities",
    response_model=list[EtfItemResponse],
    summary="Wertpapier-Stammdatenliste",
    description="Liefert alle erfassten Wertpapiere (optional gefiltert nach Depot, Typ oder Aktivitätsstatus).",
)
async def get_securities(
    depot: str | None = None,
    typ: str | None = None,
    aktiv_only: bool = False,
    session: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Liefert alle Stammdaten der Wertpapiere inkl. Depot und Handelsplatz."""
    stmt = select(Etf).order_by(Etf.id)
    if aktiv_only:
        stmt = stmt.where(Etf.aktiv.is_(True))
    if typ and typ.strip() and typ.strip().lower() not in ("all", "gesamt"):
        stmt = stmt.where(func.lower(Etf.typ) == typ.strip().lower())
    if depot and depot.strip() and depot.strip().lower() not in ("all", "gesamt"):
        stmt = stmt.where(Etf.depot == depot.strip())

    securities = session.execute(stmt).scalars().all()
    return [
        EtfItemResponse(
            id=s.id,
            wkn=s.wkn,
            isin=s.isin,
            name=s.name,
            ticker_yahoo=s.ticker_yahoo,
            typ=s.typ,
            depot=s.depot,
            handelsplatz=s.handelsplatz,
            aktiv=s.aktiv,
        )
        for s in securities
    ]


@api_router.post(
    "/securities",
    response_model=EtfItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Neues Wertpapier anlegen",
    description="Erfasst ein neues Wertpapier (ETF, Aktie, Fonds) mit Stammdaten und optionalem Anfangsbestand.",
)
async def create_security(
    request: CreateSecurityRequest,
    session: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Legt ein neues Wertpapier (Aktie, ETF, Fonds) an und initialisiert ggf. den Bestand."""
    wkn_clean = request.wkn.strip().upper()
    if not wkn_clean:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="WKN darf nicht leer sein.",
        )

    # Check unique WKN
    existing_wkn = session.execute(
        select(Etf).where(func.upper(Etf.wkn) == wkn_clean)
    ).scalar_one_or_none()
    if existing_wkn:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Wertpapier mit WKN '{wkn_clean}' existiert bereits (ID {existing_wkn.id}: {existing_wkn.name}).",
        )

    # Check unique ISIN if provided
    isin_clean = request.isin.strip().upper() if request.isin and request.isin.strip() else None
    if isin_clean:
        existing_isin = session.execute(
            select(Etf).where(func.upper(Etf.isin) == isin_clean)
        ).scalar_one_or_none()
        if existing_isin:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Wertpapier mit ISIN '{isin_clean}' existiert bereits (ID {existing_isin.id}: {existing_isin.name}).",
            )

    name_clean = request.name.strip() if request.name and request.name.strip() else None
    ticker_clean = (
        request.ticker_yahoo.strip()
        if request.ticker_yahoo and request.ticker_yahoo.strip()
        else None
    )
    typ_clean = request.typ.strip() if request.typ and request.typ.strip() else "ETF"
    depot_clean = (
        request.depot.strip().lower()
        if request.depot and request.depot.strip()
        else "cortal_consors"
    )
    handelsplatz_clean = (
        request.handelsplatz.strip().lower()
        if request.handelsplatz and request.handelsplatz.strip()
        else "tradegate"
    )

    new_etf = Etf(
        wkn=wkn_clean,
        isin=isin_clean,
        name=name_clean,
        typ=typ_clean,
        ticker_yahoo=ticker_clean,
        depot=depot_clean,
        handelsplatz=handelsplatz_clean,
        aktiv=request.aktiv,
    )
    session.add(new_etf)
    session.flush()

    if request.initial_anteile is not None:
        holding_date = request.initial_datum or datetime.date.today()
        initial_holding = WknBestandDatum(
            wkn_id=new_etf.id,
            datum=holding_date,
            anteile=request.initial_anteile,
        )
        session.add(initial_holding)

    session.commit()
    session.refresh(new_etf)

    return EtfItemResponse(
        id=new_etf.id,
        wkn=new_etf.wkn,
        isin=new_etf.isin,
        name=new_etf.name,
        ticker_yahoo=new_etf.ticker_yahoo,
        typ=new_etf.typ,
        depot=new_etf.depot,
        handelsplatz=new_etf.handelsplatz,
        aktiv=new_etf.aktiv,
    )


@api_router.put(
    "/securities/{wkn_id}",
    response_model=EtfItemResponse,
    summary="Wertpapier-Stammdaten aktualisieren",
    description="Aktualisiert Stammdaten wie Name, ISIN, Ticker, Depot und Handelsplatz eines Wertpapiers.",
)
@api_router.post(
    "/securities/{wkn_id}",
    response_model=EtfItemResponse,
    summary="Wertpapier-Stammdaten aktualisieren (POST-Alias)",
    include_in_schema=False,
)
async def update_security(
    wkn_id: int,
    request: UpdateSecurityRequest,
    session: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Aktualisiert Stammdaten für ein Wertpapier."""
    etf = session.get(Etf, wkn_id)
    if not etf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Wertpapier mit ID {wkn_id} nicht gefunden.",
        )

    if request.name is not None:
        etf.name = request.name.strip() if request.name.strip() else None
    if request.isin is not None:
        isin_clean = request.isin.strip().upper() if request.isin.strip() else None
        if isin_clean:
            existing_isin = session.execute(
                select(Etf).where((func.upper(Etf.isin) == isin_clean) & (Etf.id != wkn_id))
            ).scalar_one_or_none()
            if existing_isin:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Wertpapier mit ISIN '{isin_clean}' existiert bereits (ID {existing_isin.id}: {existing_isin.name}).",
                )
        etf.isin = isin_clean
    if request.ticker_yahoo is not None:
        etf.ticker_yahoo = request.ticker_yahoo.strip() if request.ticker_yahoo.strip() else None
    if request.typ is not None:
        etf.typ = request.typ.strip() if request.typ.strip() else "ETF"
    if request.depot is not None:
        etf.depot = request.depot.strip().lower()
    if request.handelsplatz is not None:
        etf.handelsplatz = request.handelsplatz.strip().lower()
    if request.aktiv is not None:
        etf.aktiv = request.aktiv

    session.commit()
    session.refresh(etf)

    return EtfItemResponse(
        id=etf.id,
        wkn=etf.wkn,
        isin=etf.isin,
        name=etf.name,
        ticker_yahoo=etf.ticker_yahoo,
        typ=etf.typ,
        depot=etf.depot,
        handelsplatz=etf.handelsplatz,
        aktiv=etf.aktiv,
    )


@api_router.post(
    "/scan-hibiscus",
    response_model=ScanHibiscusResponse,
    summary="Manueller Hibiscus-Kontoauszug-Scanner Trigger",
    description=(
        "Liest neue Buchungen aus der Hibiscus-Umsatztabelle, extrahiert WKNs/ISINs "
        "und bucht Sparpläne in wkn_invest_datum sowie Dividenden in wkn_ertrag_datum."
    ),
)
async def scan_hibiscus(
    request: ScanHibiscusRequest | None = None,
    session_wp: Session = Depends(get_wertpapiere_db),
    session_hib: Session = Depends(get_hibiscus_db),
) -> Any:
    """Manuell ausgelöster Hibiscus-Scan für Sparpläne & Dividenden."""
    service = HibiscusService()
    account_filters = request.account_filters if request else None

    result = service.scan_and_import(
        session_wertpapiere=session_wp,
        session_hibiscus=session_hib,
        account_filters=account_filters,
    )

    items = [
        HibiscusImportedItemResponse(
            umsatz_id=d["umsatz_id"],
            wkn=d.get("wkn"),
            isin=d.get("isin"),
            typ=d["typ"],
            datum=d["datum"],
            betrag=d["betrag"],
        )
        for d in result.details
    ]

    return ScanHibiscusResponse(
        status="ok",
        message=(
            f"{result.scanned_count} Buchungen gescannt, "
            f"{result.imported_count} importiert ({result.sparplaene_count} Sparpläne, "
            f"{result.dividenden_count} Dividenden), {result.skipped_count} übersprungen."
        ),
        scanned_count=result.scanned_count,
        imported_count=result.imported_count,
        skipped_count=result.skipped_count,
        sparplaene_count=result.sparplaene_count,
        dividenden_count=result.dividenden_count,
        details=items,
    )


@api_router.post(
    "/scan-paperless-depot",
    response_model=ScanPaperlessDepotResponse,
    summary="Manueller Paperless-Depot-Scanner Trigger",
    description=(
        "Durchsucht Paperless-ngx nach Consorsbank- und Scalable-Capital-Dokumenten, "
        "wendet Bestands-Snapshots sowie Anteils-Deltas an und verbucht Scalable-Einzelkäufe."
    ),
)
async def scan_paperless_depot(
    request: ScanPaperlessDepotRequest | None = None,
    session_wp: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Manuell ausgelöster Paperless-Depot-Scan für Bestände & Investments."""
    service = PaperlessDepotService()
    min_date = request.min_date if request else None
    dry_run = request.dry_run if request else False

    result = await service.scan_and_import(
        session=session_wp,
        min_date=min_date,
        dry_run=dry_run,
    )

    items = [
        PaperlessDepotItemResponse(
            doc_id=d["doc_id"],
            doc_type=d.get("doc_type"),
            entry_key=d.get("entry_key"),
            identifier=d.get("identifier"),
            wkn=d.get("wkn"),
            datum=d.get("datum"),
            status=d["status"],
            delta_anteile=d.get("delta_anteile"),
            bestand_anteile=d.get("bestand_anteile"),
            invest_betrag=d.get("invest_betrag"),
            hinweis=d.get("hinweis"),
        )
        for d in result.details
    ]

    return ScanPaperlessDepotResponse(
        status="ok",
        message=(
            f"{result.scanned_docs} Dokumente gescannt ({result.relevant_docs} relevant), "
            f"{result.applied_snapshots} Snapshots, {result.applied_deltas} Deltas, "
            f"{result.added_investments} Investments, {result.tagged_docs} getaggt, "
            f"{result.skipped_count} übersprungen."
        ),
        scanned_docs=result.scanned_docs,
        relevant_docs=result.relevant_docs,
        applied_snapshots=result.applied_snapshots,
        applied_deltas=result.applied_deltas,
        added_investments=result.added_investments,
        tagged_docs=result.tagged_docs,
        skipped_count=result.skipped_count,
        details=items,
    )


@api_router.get(
    "/holdings",
    response_model=list[HoldingItemResponse],
    summary="Aktuelle Anteilsbestände und Depotübersicht",
    description=(
        "Liefert alle aktiven Wertpapiere (optional nach Depot gefiltert) mit ihrem aktuellen "
        "Anteilsbestand, dem letzten Schlusskurs und dem berechneten Gesamtwert."
    ),
)
async def get_holdings(
    depot: str | None = None,
    session: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Gibt die Liste aller aktiven Wertpapiere mit aktuellem Bestand und Kurs zurück."""
    stmt = select(Etf).where(Etf.aktiv.is_(True)).order_by(Etf.id)
    if depot and depot.strip() and depot.strip().lower() not in ("all", "gesamt"):
        stmt = stmt.where(Etf.depot == depot.strip())

    active_etfs = session.execute(stmt).scalars().all()

    if not active_etfs:
        return []

    # Letzten Bestand je WKN ermitteln
    bestand_sub = (
        select(
            WknBestandDatum.wkn_id,
            func.max(WknBestandDatum.datum).label("max_datum"),
        )
        .group_by(WknBestandDatum.wkn_id)
        .subquery()
    )
    latest_bestaende = (
        session.execute(
            select(WknBestandDatum).join(
                bestand_sub,
                (WknBestandDatum.wkn_id == bestand_sub.c.wkn_id)
                & (WknBestandDatum.datum == bestand_sub.c.max_datum),
            )
        )
        .scalars()
        .all()
    )
    bestand_map = {b.wkn_id: b for b in latest_bestaende}

    # Letzten Kurs je WKN ermitteln
    kurs_sub = (
        select(
            WknKursDatum.wkn_id,
            func.max(WknKursDatum.datum).label("max_datum"),
        )
        .group_by(WknKursDatum.wkn_id)
        .subquery()
    )
    latest_kurse = (
        session.execute(
            select(WknKursDatum).join(
                kurs_sub,
                (WknKursDatum.wkn_id == kurs_sub.c.wkn_id)
                & (WknKursDatum.datum == kurs_sub.c.max_datum),
            )
        )
        .scalars()
        .all()
    )
    kurs_map = {k.wkn_id: k for k in latest_kurse}

    results: list[HoldingItemResponse] = []
    for etf in active_etfs:
        bestand = bestand_map.get(etf.id)
        kurs_rec = kurs_map.get(etf.id)

        anteile = float(bestand.anteile) if bestand else 0.0
        bestand_datum = bestand.datum if bestand else None
        kurs = float(kurs_rec.kurs) if kurs_rec else None
        kurs_datum = kurs_rec.datum if kurs_rec else None
        gesamtwert = round(anteile * kurs, 2) if kurs is not None else 0.0

        results.append(
            HoldingItemResponse(
                wkn_id=etf.id,
                wkn=etf.wkn,
                isin=etf.isin,
                name=etf.name,
                typ=etf.typ,
                ticker=etf.ticker_yahoo,
                depot=etf.depot,
                handelsplatz=etf.handelsplatz,
                anteile=anteile,
                bestand_datum=bestand_datum,
                kurs=kurs,
                kurs_datum=kurs_datum,
                gesamtwert=gesamtwert,
            )
        )

    return results


@api_router.get(
    "/holdings/history",
    response_model=list[HoldingHistoryItemResponse],
    summary="Historie der Anteilsbestände",
    description="Liefert alle erfassten Stichtagsbestände absteigend nach Datum, optional gefiltert nach wkn_id.",
)
async def get_holdings_history(
    wkn_id: int | None = None,
    session: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Liefert die Historie der Anteilsbestände (optional gefiltert nach wkn_id)."""
    stmt = (
        select(WknBestandDatum)
        .options(joinedload(WknBestandDatum.etf))
        .order_by(WknBestandDatum.datum.desc(), WknBestandDatum.id.desc())
    )
    if wkn_id is not None:
        stmt = stmt.where(WknBestandDatum.wkn_id == wkn_id)

    records = session.execute(stmt).scalars().all()
    return [
        HoldingHistoryItemResponse(
            id=r.id,
            wkn_id=r.wkn_id,
            wkn=r.etf.wkn if r.etf else "",
            name=r.etf.name if r.etf else None,
            depot=r.etf.depot if r.etf else None,
            handelsplatz=r.etf.handelsplatz if r.etf else None,
            datum=r.datum,
            anteile=float(r.anteile),
            erfasst_am=r.erfasst_am,
        )
        for r in records
    ]


@api_router.post(
    "/holdings",
    response_model=HoldingHistoryItemResponse,
    summary="Stichtagsbestand erfassen oder aktualisieren",
    description="Erfasst oder aktualisiert idempotent den Anteilsbestand für ein Wertpapier an einem Stichtag.",
)
async def create_or_update_holding(
    request: CreateHoldingRequest,
    session: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Erfasst oder aktualisiert den Anteilsbestand eines Wertpapiers zu einem Stichtag."""
    etf = session.get(Etf, request.wkn_id)
    if not etf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Wertpapier mit ID {request.wkn_id} nicht gefunden.",
        )

    stmt = select(WknBestandDatum).where(
        WknBestandDatum.wkn_id == request.wkn_id,
        WknBestandDatum.datum == request.datum,
    )
    record = session.execute(stmt).scalar_one_or_none()

    if record is None:
        record = WknBestandDatum(
            wkn_id=request.wkn_id,
            datum=request.datum,
            anteile=request.anteile,
            quelle="manual",
        )
        session.add(record)
    else:
        record.anteile = request.anteile
        record.quelle = "manual"

    session.commit()
    session.refresh(record)

    return HoldingHistoryItemResponse(
        id=record.id,
        wkn_id=record.wkn_id,
        wkn=etf.wkn,
        name=etf.name,
        depot=etf.depot,
        handelsplatz=etf.handelsplatz,
        datum=record.datum,
        anteile=float(record.anteile),
        erfasst_am=record.erfasst_am,
    )


@api_router.delete(
    "/holdings/{id}",
    summary="Stichtagsbestand löschen",
    description="Löscht einen Stichtags-Anteilsbestand anhand seiner ID.",
)
async def delete_holding(
    id: int,
    session: Session = Depends(get_wertpapiere_db),
) -> Any:
    """Löscht einen Eintrag aus wkn_bestand_datum."""
    record = session.get(WknBestandDatum, id)
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Bestandseintrag mit ID {id} nicht gefunden.",
        )

    session.delete(record)
    session.commit()
    return {"status": "ok", "message": f"Bestandseintrag {id} erfolgreich gelöscht."}


def format_currency_de(val: float | Decimal | None) -> str:
    """Formats numeric value as German currency (z. B. 1.234,56 €)."""
    if val is None:
        return "0,00 €"
    formatted = f"{float(val):,.2f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".") + " €"


def format_number_de(val: float | Decimal | None, decimals: int = 4) -> str:
    """Formats numeric value with German separators and flexible decimal places."""
    if val is None:
        return "0,00"
    val_float = float(val)
    is_negative = val_float < 0
    raw = f"{abs(val_float):.{decimals}f}"
    if "." in raw:
        int_str, dec_str = raw.split(".")
        dec_str = dec_str.rstrip("0")
        if len(dec_str) < 2:
            dec_str = dec_str.ljust(2, "0")
        int_formatted = f"{int(int_str):,}".replace(",", ".")
        result = f"{int_formatted},{dec_str}"
    else:
        result = f"{int(raw):,}".replace(",", ".") + ",00"
    return f"-{result}" if is_negative else result


def format_date_de(d: datetime.date | datetime.datetime | str | None) -> str:
    """Formats date or datetime into German notation DD.MM.YYYY."""
    if not d:
        return "–"
    if isinstance(d, str):
        try:
            d = datetime.date.fromisoformat(d)
        except ValueError:
            return d
    if isinstance(d, datetime.datetime):
        return d.strftime("%d.%m.%Y")
    return d.strftime("%d.%m.%Y")


def format_depot_name_de(depot: str | None) -> str:
    """Formats internal depot key into user-friendly name."""
    if not depot:
        return "Consorsbank"
    d = depot.lower()
    if d == "scalable_capital":
        return "Scalable Capital"
    elif d in ("cortal_consors", "consorsbank"):
        return "Consorsbank"
    return depot.replace("_", " ").title()


def format_handelsplatz_de(platz: str | None) -> str:
    """Formats internal exchange key into user-friendly name."""
    if not platz:
        return "Tradegate"
    p = platz.lower()
    if "eix" in p or "european investor exchange" in p or "hannover" in p:
        return "EIX"
    elif p == "tradegate":
        return "Tradegate"
    elif p == "gettex":
        return "gettex"
    elif p == "xetra":
        return "Xetra"
    elif p == "stuttgart":
        return "Stuttgart"
    return platz.title()


templates.env.filters["currency_de"] = format_currency_de
templates.env.filters["number_de"] = format_number_de
templates.env.filters["date_de"] = format_date_de
templates.env.filters["depot_name_de"] = format_depot_name_de
templates.env.filters["handelsplatz_de"] = format_handelsplatz_de


@router.get("/depot", response_class=HTMLResponse, summary="Depotübersicht und Anteilsverwaltung")
async def get_depot_page(
    request: Request,
    depot: str | None = None,
    session: Session = Depends(get_wertpapiere_db),
) -> HTMLResponse:
    """Rendert die Depot-Übersichtsseite mit Anteilsbeständen, Kurswerten, Depotfiltern und Historie."""
    holdings = await get_holdings(depot=depot, session=session)
    history = await get_holdings_history(wkn_id=None, session=session)

    total_depotwert = round(sum(h.gesamtwert for h in holdings), 2)
    latest_kurs_datum = max(
        (h.kurs_datum for h in holdings if h.kurs_datum is not None),
        default=None,
    )
    latest_bestand_datum = max(
        (h.bestand_datum for h in holdings if h.bestand_datum is not None),
        default=None,
    )

    today = datetime.date.today()

    return templates.TemplateResponse(
        request=request,
        name="depot.html",
        context={
            "request": request,
            "holdings": holdings,
            "history": history,
            "total_depotwert": total_depotwert,
            "latest_kurs_datum": latest_kurs_datum,
            "latest_bestand_datum": latest_bestand_datum,
            "selected_depot": depot or "all",
            "today_date": today.isoformat(),
        },
    )


# Attach API routes to root router
router.include_router(api_router)
