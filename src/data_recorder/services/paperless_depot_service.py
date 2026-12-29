"""Hybrid Paperless-ngx depot sync service for holdings and Scalable investments.

Orchestrates a two-phase import into `wertpapiere`:
1. Phase 1 applies absolute snapshots (`consors_snapshot`, `scalable_snapshot`)
   while protecting existing `manual` anchor rows.
2. Phase 2 applies chronological share deltas (`consors_order`, `scalable_tx`)
   strictly after each security's latest anchor, retroactively recomputing
   subsequent `paperless_delta` rows when late deltas arrive, and recording
   Scalable Capital single-purchase investments in `wkn_invest_datum`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from data_recorder.core.config import get_settings
from data_recorder.core.database import get_db_session
from data_recorder.models.wertpapiere import (
    Etf,
    PaperlessImportLog,
    WknBestandDatum,
    WknInvestDatum,
)
from data_recorder.services.paperless_depot_parsers import (
    ParsedSnapshotEntry,
    ParsedTransactionEntry,
    classify_and_parse,
)
from data_recorder.services.paperless_service import (
    PaperlessDocument,
    PaperlessDocumentSummary,
    PaperlessService,
)

logger = logging.getLogger(__name__)

SEARCH_QUERIES: tuple[str, ...] = ("Consorsbank", "Scalable Capital")
ANCHOR_SOURCES: frozenset[str] = frozenset({"manual", "paperless_snapshot"})
DeltaRecord = tuple[date, int, str, Decimal]


@dataclass
class PaperlessDepotScanResult:
    """Statistics and per-entry audit details of a Paperless depot sync run."""

    scanned_docs: int = 0
    relevant_docs: int = 0
    applied_snapshots: int = 0
    applied_deltas: int = 0
    added_investments: int = 0
    tagged_docs: int = 0
    skipped_count: int = 0
    details: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _SyncState:
    """In-memory snapshot of DB state shared identically by live and dry-run modes."""

    logged_keys: set[tuple[int, str]]
    wkn_map: dict[str, Etf]
    isin_map: dict[str, Etf]
    preexisting_invest_keys: set[tuple[int, date]]
    holdings_by_wkn: dict[int, dict[date, tuple[Decimal, str]]]
    holding_rows: dict[tuple[int, date], WknBestandDatum]
    applied_deltas_by_wkn: dict[int, list[DeltaRecord]]
    recompute_wkn_ids: set[int] = field(default_factory=set)
    invest_orm_this_run: dict[tuple[int, date], WknInvestDatum] = field(default_factory=dict)


def _is_scalable_buy(entry: ParsedTransactionEntry) -> bool:
    """Returns True only for Scalable Capital buy orders with a positive EUR amount."""
    return (
        entry.doc_type == "scalable_tx"
        and entry.delta_anteile > Decimal("0")
        and entry.betrag_eur is not None
        and entry.betrag_eur > Decimal("0")
    )


def _resolve_etf(
    identifier: str,
    is_isin: bool,
    wkn_map: dict[str, Etf],
    isin_map: dict[str, Etf],
) -> Etf | None:
    """Looks up an ETF case-insensitively by ISIN or WKN."""
    key = identifier.strip().upper()
    if is_isin:
        return isin_map.get(key) or wkn_map.get(key)
    return wkn_map.get(key) or isin_map.get(key)


def _latest_anchor(
    holdings: dict[date, tuple[Decimal, str]],
) -> tuple[date, Decimal] | None:
    """Returns `(datum, anteile)` for the most recent manual or snapshot anchor."""
    anchor_dates = [d for d, (_, quelle) in holdings.items() if quelle in ANCHOR_SOURCES]
    if not anchor_dates:
        return None
    latest_date = max(anchor_dates)
    return latest_date, holdings[latest_date][0]


def _decimal_to_float(value: Decimal | None) -> float | None:
    """Converts an optional Decimal to float for API-friendly detail dicts."""
    return float(value) if value is not None else None


class PaperlessDepotService:
    """Synchronizes Paperless-ngx broker documents into `wertpapiere` tables."""

    def __init__(
        self,
        paperless_service: PaperlessService | None = None,
        min_date: date | None = None,
        processed_tag: str | None = None,
    ) -> None:
        settings = get_settings()
        self.paperless_service = paperless_service or PaperlessService()
        self.min_date = (
            min_date
            if min_date is not None
            else date.fromisoformat(settings.PAPERLESS_FINANCE_MIN_DATE.strip())
        )
        self.processed_tag = (
            processed_tag
            if processed_tag is not None
            else settings.PAPERLESS_FINANCE_PROCESSED_TAG
        )

    async def scan_and_import(
        self,
        session: Session | None = None,
        min_date: date | None = None,
        dry_run: bool = False,
    ) -> PaperlessDepotScanResult:
        """Scans Paperless-ngx and idempotently imports depot snapshots, deltas, and buys."""
        effective_min_date = min_date if min_date is not None else self.min_date
        if session is not None:
            return await self._execute_scan(session, effective_min_date, dry_run)

        settings = get_settings()
        for wp_session in get_db_session(settings.DB_NAME_WERTPAPIERE):
            return await self._execute_scan(wp_session, effective_min_date, dry_run)

        return PaperlessDepotScanResult()

    async def _discover_documents(self, min_date: date) -> list[PaperlessDocumentSummary]:
        """Queries Paperless-ngx across broker search terms and deduplicates by doc ID."""
        seen_ids: set[int] = set()
        unique_summaries: list[PaperlessDocumentSummary] = []
        for query in SEARCH_QUERIES:
            summaries = await self.paperless_service.search_documents(
                query=query,
                created_after=min_date,
            )
            for summary in summaries:
                if summary.id not in seen_ids:
                    seen_ids.add(summary.id)
                    unique_summaries.append(summary)
        return unique_summaries

    def _load_sync_state(self, session: Session) -> _SyncState:
        """Preloads existing ETFs, logs, holdings, and invest keys from the DB."""
        logged_keys: set[tuple[int, str]] = {
            (row[0], row[1])
            for row in session.execute(
                select(PaperlessImportLog.paperless_doc_id, PaperlessImportLog.entry_key)
            ).all()
        }

        etfs = session.execute(select(Etf)).scalars().all()
        wkn_map: dict[str, Etf] = {e.wkn.upper(): e for e in etfs if e.wkn}
        isin_map: dict[str, Etf] = {e.isin.upper(): e for e in etfs if e.isin}

        preexisting_invest_keys: set[tuple[int, date]] = {
            (row[0], row[1])
            for row in session.execute(
                select(WknInvestDatum.wkn_id, WknInvestDatum.datum)
            ).all()
        }

        holdings_by_wkn: dict[int, dict[date, tuple[Decimal, str]]] = {}
        holding_rows: dict[tuple[int, date], WknBestandDatum] = {}
        for row in session.execute(select(WknBestandDatum)).scalars().all():
            holdings_by_wkn.setdefault(row.wkn_id, {})[row.datum] = (
                row.anteile,
                row.quelle,
            )
            holding_rows[(row.wkn_id, row.datum)] = row

        # Include previously applied deltas plus duplicate-invest rows whose delta
        # was persisted to wkn_bestand_datum (indicated by bestand_anteile IS NOT NULL).
        applied_delta_stmt = select(
            PaperlessImportLog.wkn_id,
            PaperlessImportLog.datum,
            PaperlessImportLog.paperless_doc_id,
            PaperlessImportLog.entry_key,
            PaperlessImportLog.delta_anteile,
        ).where(
            PaperlessImportLog.wkn_id.is_not(None),
            PaperlessImportLog.delta_anteile.is_not(None),
            or_(
                PaperlessImportLog.status == "applied",
                and_(
                    PaperlessImportLog.status == "skipped_duplicate_invest",
                    PaperlessImportLog.bestand_anteile.is_not(None),
                ),
            ),
        )
        applied_deltas_by_wkn: dict[int, list[DeltaRecord]] = {}
        for wkn_id, datum, doc_id, entry_key, delta_anteile in session.execute(
            applied_delta_stmt
        ).all():
            if wkn_id is None or delta_anteile is None:
                continue
            applied_deltas_by_wkn.setdefault(wkn_id, []).append(
                (datum, doc_id, entry_key, delta_anteile)
            )

        return _SyncState(
            logged_keys=logged_keys,
            wkn_map=wkn_map,
            isin_map=isin_map,
            preexisting_invest_keys=preexisting_invest_keys,
            holdings_by_wkn=holdings_by_wkn,
            holding_rows=holding_rows,
            applied_deltas_by_wkn=applied_deltas_by_wkn,
        )

    def _upsert_holding(
        self,
        session: Session,
        state: _SyncState,
        wkn_id: int,
        datum: date,
        anteile: Decimal,
        quelle: str,
        *,
        dry_run: bool,
    ) -> None:
        """Updates in-memory holding state and persists to DB unless dry_run is True."""
        state.holdings_by_wkn.setdefault(wkn_id, {})[datum] = (anteile, quelle)
        if dry_run:
            return

        key = (wkn_id, datum)
        existing_row = state.holding_rows.get(key)
        if existing_row is None:
            new_row = WknBestandDatum(
                wkn_id=wkn_id,
                datum=datum,
                anteile=anteile,
                quelle=quelle,
            )
            session.add(new_row)
            state.holding_rows[key] = new_row
        else:
            existing_row.anteile = anteile
            existing_row.quelle = quelle

    def _record_entry(
        self,
        session: Session,
        result: PaperlessDepotScanResult,
        *,
        doc_id: int,
        doc_type: str,
        entry_key: str,
        etf: Etf | None,
        identifier: str,
        datum: date,
        status: str,
        delta_anteile: Decimal | None,
        bestand_anteile: Decimal | None,
        invest_betrag: Decimal | None,
        hinweis: str | None,
        dry_run: bool,
    ) -> None:
        """Appends a detail record to the scan result and writes PaperlessImportLog."""
        result.details.append(
            {
                "doc_id": doc_id,
                "doc_type": doc_type,
                "entry_key": entry_key,
                "identifier": identifier,
                "wkn": etf.wkn if etf is not None else None,
                "datum": datum.isoformat(),
                "status": status,
                "delta_anteile": _decimal_to_float(delta_anteile),
                "bestand_anteile": _decimal_to_float(bestand_anteile),
                "invest_betrag": _decimal_to_float(invest_betrag),
                "hinweis": hinweis,
            }
        )
        if dry_run:
            return

        session.add(
            PaperlessImportLog(
                paperless_doc_id=doc_id,
                entry_key=entry_key,
                doc_type=doc_type,
                wkn_id=etf.id if etf is not None else None,
                identifier=identifier,
                datum=datum,
                delta_anteile=delta_anteile,
                bestand_anteile=bestand_anteile,
                invest_betrag=invest_betrag,
                status=status,
                hinweis=hinweis,
            )
        )

    def _apply_snapshots(
        self,
        session: Session,
        state: _SyncState,
        result: PaperlessDepotScanResult,
        pending_snapshots: list[tuple[int, ParsedSnapshotEntry]],
        *,
        dry_run: bool,
    ) -> None:
        """Phase 1: Applies snapshot entries chronologically, protecting manual anchors."""
        ordered = sorted(
            pending_snapshots,
            key=lambda item: (item[1].stichtag, item[0], item[1].entry_key),
        )
        for doc_id, entry in ordered:
            log_key = (doc_id, entry.entry_key)
            if log_key in state.logged_keys:
                result.skipped_count += 1
                continue
            state.logged_keys.add(log_key)

            etf = _resolve_etf(entry.identifier, entry.is_isin, state.wkn_map, state.isin_map)
            if etf is None:
                result.skipped_count += 1
                self._record_entry(
                    session,
                    result,
                    doc_id=doc_id,
                    doc_type=entry.doc_type,
                    entry_key=entry.entry_key,
                    etf=None,
                    identifier=entry.identifier,
                    datum=entry.stichtag,
                    status="skipped_unknown_security",
                    delta_anteile=None,
                    bestand_anteile=None,
                    invest_betrag=None,
                    hinweis=f"Unbekanntes Wertpapier: {entry.identifier}",
                    dry_run=dry_run,
                )
                continue

            wkn_holdings = state.holdings_by_wkn.get(etf.id, {})
            existing = wkn_holdings.get(entry.stichtag)
            if existing is not None and existing[1] == "manual":
                result.skipped_count += 1
                self._record_entry(
                    session,
                    result,
                    doc_id=doc_id,
                    doc_type=entry.doc_type,
                    entry_key=entry.entry_key,
                    etf=etf,
                    identifier=entry.identifier,
                    datum=entry.stichtag,
                    status="skipped_manual_exists",
                    delta_anteile=None,
                    bestand_anteile=existing[0],
                    invest_betrag=None,
                    hinweis="Manueller Bestand bleibt unveraendert.",
                    dry_run=dry_run,
                )
                continue

            if any(
                d > entry.stichtag and quelle == "paperless_delta"
                for d, (_, quelle) in wkn_holdings.items()
            ):
                state.recompute_wkn_ids.add(etf.id)

            self._upsert_holding(
                session,
                state,
                etf.id,
                entry.stichtag,
                entry.anteile,
                "paperless_snapshot",
                dry_run=dry_run,
            )
            result.applied_snapshots += 1
            self._record_entry(
                session,
                result,
                doc_id=doc_id,
                doc_type=entry.doc_type,
                entry_key=entry.entry_key,
                etf=etf,
                identifier=entry.identifier,
                datum=entry.stichtag,
                status="applied",
                delta_anteile=None,
                bestand_anteile=entry.anteile,
                invest_betrag=None,
                hinweis=None,
                dry_run=dry_run,
            )

    def _record_scalable_investment(
        self,
        session: Session,
        state: _SyncState,
        result: PaperlessDepotScanResult,
        wkn_id: int,
        datum: date,
        betrag_eur: Decimal,
        *,
        dry_run: bool,
    ) -> tuple[str, Decimal | None, str | None]:
        """Records or sums a Scalable buy in `wkn_invest_datum` unless pre-existing."""
        if betrag_eur <= Decimal("0"):
            raise ValueError(f"Expected positive Scalable buy amount, got {betrag_eur}")
        invest_key = (wkn_id, datum)
        if invest_key in state.preexisting_invest_keys:
            return (
                "skipped_duplicate_invest",
                None,
                "Bereits vorhandener Invest-Eintrag bleibt unveraendert.",
            )

        if not dry_run:
            existing_invest = state.invest_orm_this_run.get(invest_key)
            if existing_invest is None:
                new_invest = WknInvestDatum(
                    wkn_id=wkn_id,
                    datum=datum,
                    invest=betrag_eur,
                )
                session.add(new_invest)
                state.invest_orm_this_run[invest_key] = new_invest
            else:
                existing_invest.invest += betrag_eur

        result.added_investments += 1
        return "applied", betrag_eur, None

    def _apply_transactions(
        self,
        session: Session,
        state: _SyncState,
        result: PaperlessDepotScanResult,
        pending_transactions: list[tuple[int, ParsedTransactionEntry]],
        *,
        dry_run: bool,
    ) -> None:
        """Phase 2: Applies transaction deltas chronologically after each latest anchor."""
        ordered = sorted(
            pending_transactions,
            key=lambda item: (item[1].datum, item[0], item[1].entry_key),
        )
        for doc_id, entry in ordered:
            log_key = (doc_id, entry.entry_key)
            if log_key in state.logged_keys:
                result.skipped_count += 1
                continue
            state.logged_keys.add(log_key)

            scalable_buy = _is_scalable_buy(entry)
            etf = _resolve_etf(entry.identifier, entry.is_isin, state.wkn_map, state.isin_map)
            if etf is None:
                result.skipped_count += 1
                self._record_entry(
                    session,
                    result,
                    doc_id=doc_id,
                    doc_type=entry.doc_type,
                    entry_key=entry.entry_key,
                    etf=None,
                    identifier=entry.identifier,
                    datum=entry.datum,
                    status="skipped_unknown_security",
                    delta_anteile=entry.delta_anteile,
                    bestand_anteile=None,
                    invest_betrag=None,
                    hinweis=f"Unbekanntes Wertpapier: {entry.identifier}",
                    dry_run=dry_run,
                )
                continue

            wkn_holdings = state.holdings_by_wkn.get(etf.id, {})
            anchor = _latest_anchor(wkn_holdings)
            if anchor is not None and entry.datum <= anchor[0]:
                result.skipped_count += 1
                anchor_invest: Decimal | None = None
                anchor_hinweis = (
                    f"Transaktion liegt auf oder vor Anker {anchor[0].isoformat()}."
                )
                if scalable_buy and entry.betrag_eur is not None:
                    invest_status, anchor_invest, _ = self._record_scalable_investment(
                        session,
                        state,
                        result,
                        etf.id,
                        entry.datum,
                        entry.betrag_eur,
                        dry_run=dry_run,
                    )
                    if invest_status == "applied":
                        anchor_hinweis = "Bestand durch Anker geschützt; Investition gebucht"
                    else:
                        anchor_hinweis = (
                            "Bestand durch Anker geschützt; Investition bereits vorhanden"
                        )
                self._record_entry(
                    session,
                    result,
                    doc_id=doc_id,
                    doc_type=entry.doc_type,
                    entry_key=entry.entry_key,
                    etf=etf,
                    identifier=entry.identifier,
                    datum=entry.datum,
                    status="skipped_before_anchor",
                    delta_anteile=entry.delta_anteile,
                    bestand_anteile=None,
                    invest_betrag=anchor_invest,
                    hinweis=anchor_hinweis,
                    dry_run=dry_run,
                )
                continue

            prior_dates = [d for d in wkn_holdings if d <= entry.datum]
            base_balance = (
                wkn_holdings[max(prior_dates)][0] if prior_dates else Decimal("0")
            )
            new_balance = max(Decimal("0"), base_balance + entry.delta_anteile)

            if any(
                d >= entry.datum
                and quelle == "paperless_delta"
                and (anchor is None or d > anchor[0])
                for d, (_, quelle) in wkn_holdings.items()
            ):
                state.recompute_wkn_ids.add(etf.id)

            self._upsert_holding(
                session,
                state,
                etf.id,
                entry.datum,
                new_balance,
                "paperless_delta",
                dry_run=dry_run,
            )
            state.applied_deltas_by_wkn.setdefault(etf.id, []).append(
                (entry.datum, doc_id, entry.entry_key, entry.delta_anteile)
            )
            result.applied_deltas += 1

            status = "applied"
            logged_invest: Decimal | None = None
            hinweis: str | None = None
            if scalable_buy and entry.betrag_eur is not None:
                status, logged_invest, hinweis = self._record_scalable_investment(
                    session,
                    state,
                    result,
                    etf.id,
                    entry.datum,
                    entry.betrag_eur,
                    dry_run=dry_run,
                )
                if status == "skipped_duplicate_invest":
                    result.skipped_count += 1

            self._record_entry(
                session,
                result,
                doc_id=doc_id,
                doc_type=entry.doc_type,
                entry_key=entry.entry_key,
                etf=etf,
                identifier=entry.identifier,
                datum=entry.datum,
                status=status,
                delta_anteile=entry.delta_anteile,
                bestand_anteile=new_balance,
                invest_betrag=logged_invest,
                hinweis=hinweis,
                dry_run=dry_run,
            )

    def _recompute_deltas(
        self,
        session: Session,
        state: _SyncState,
        *,
        dry_run: bool,
    ) -> None:
        """Recomputes all `paperless_delta` rows strictly after each affected anchor."""
        for wkn_id in sorted(state.recompute_wkn_ids):
            wkn_holdings = state.holdings_by_wkn.get(wkn_id, {})
            anchor = _latest_anchor(wkn_holdings)
            anchor_date = anchor[0] if anchor is not None else None
            running = anchor[1] if anchor is not None else Decimal("0")

            relevant_deltas = [
                rec
                for rec in state.applied_deltas_by_wkn.get(wkn_id, [])
                if anchor_date is None or rec[0] > anchor_date
            ]
            relevant_deltas.sort(key=lambda rec: (rec[0], rec[1], rec[2]))

            recomputed_by_date: dict[date, Decimal] = {}
            for datum, _, _, delta_anteile in relevant_deltas:
                running = max(Decimal("0"), running + delta_anteile)
                recomputed_by_date[datum] = running

            for datum, balance in recomputed_by_date.items():
                existing = wkn_holdings.get(datum)
                if existing is not None and existing[1] in ANCHOR_SOURCES:
                    continue
                self._upsert_holding(
                    session,
                    state,
                    wkn_id,
                    datum,
                    balance,
                    "paperless_delta",
                    dry_run=dry_run,
                )

    async def _tag_relevant_docs(self, docs: list[PaperlessDocument]) -> int:
        """Applies the configured processed tag to relevant documents (Zero-Crash)."""
        tag_name = self.processed_tag.strip()
        if not tag_name:
            return 0

        try:
            tag_id = await self.paperless_service.get_or_create_tag(tag_name)
        except Exception as exc:
            logger.warning("Failed to resolve Paperless tag '%s': %s", tag_name, exc)
            return 0

        if tag_id is None:
            logger.warning("Could not resolve or create Paperless tag '%s'.", tag_name)
            return 0

        tagged_count = 0
        for doc in docs:
            if tag_id in doc.tags:
                continue
            try:
                ok = await self.paperless_service.add_tag_to_document(
                    doc.id,
                    doc.tags,
                    tag_id,
                )
                if ok:
                    tagged_count += 1
                else:
                    logger.warning(
                        "Failed to assign Paperless tag '%s' (id=%d) to document %d.",
                        tag_name,
                        tag_id,
                        doc.id,
                    )
            except Exception as exc:
                logger.warning(
                    "Error assigning Paperless tag '%s' (id=%d) to document %d: %s",
                    tag_name,
                    tag_id,
                    doc.id,
                    exc,
                )
        return tagged_count

    async def _execute_scan(
        self,
        session: Session,
        min_date: date,
        dry_run: bool,
    ) -> PaperlessDepotScanResult:
        """Runs candidate discovery, two-phase sync, optional commit, and tagging."""
        result = PaperlessDepotScanResult()
        summaries = await self._discover_documents(min_date)
        result.scanned_docs = len(summaries)

        relevant_docs_to_tag: list[PaperlessDocument] = []
        pending_snapshots: list[tuple[int, ParsedSnapshotEntry]] = []
        pending_transactions: list[tuple[int, ParsedTransactionEntry]] = []

        for summary in summaries:
            doc = await self.paperless_service.get_document(summary.id)
            if doc is None:
                continue
            try:
                parsed = classify_and_parse(doc.title, doc.content, doc.id)
            except (ValueError, ArithmeticError) as exc:
                logger.warning(
                    "Skipping Paperless document %d (%r) due to parse error: %s",
                    doc.id,
                    doc.title,
                    exc,
                )
                continue
            if parsed.doc_type is None or (not parsed.snapshots and not parsed.transactions):
                continue

            result.relevant_docs += 1
            relevant_docs_to_tag.append(doc)
            pending_snapshots.extend((doc.id, snap) for snap in parsed.snapshots)
            pending_transactions.extend((doc.id, tx) for tx in parsed.transactions)

        state = self._load_sync_state(session)
        self._apply_snapshots(session, state, result, pending_snapshots, dry_run=dry_run)
        self._apply_transactions(
            session, state, result, pending_transactions, dry_run=dry_run
        )
        self._recompute_deltas(session, state, dry_run=dry_run)

        if not dry_run:
            session.commit()
            if self.processed_tag.strip() and relevant_docs_to_tag:
                result.tagged_docs = await self._tag_relevant_docs(relevant_docs_to_tag)

        return result
