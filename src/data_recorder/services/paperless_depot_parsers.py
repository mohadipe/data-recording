"""Pure, stateless parsers for Consorsbank and Scalable Capital Paperless documents.

This module intentionally uses only the Python standard library and performs no
network or database I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
import hashlib
import re


_DATE_RE = re.compile(r"\b(\d{2}\.\d{2}\.\d{4})\b")
_PER_DATE_RE = re.compile(r"\bper\s+(\d{2}\.\d{2}\.\d{4})\b", re.IGNORECASE)
_ISIN_RE = re.compile(r"\b([A-Z]{2}[A-Z0-9]{9}[0-9])\b")
_ISIN_STRICT_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_PAREN_ISIN_RE = re.compile(r"\(\s*([A-Z]{2}[A-Z0-9\s-]{9,20}?)\s*\)", re.IGNORECASE)

_CONSORS_DEPOTAUSZUG_HEADER_RE = re.compile(
    r"\b(?:quartalsdepotauszug|jahresdepotauszug)\b", re.IGNORECASE
)
_CONSORS_BUY_RE = re.compile(r"\bKAUF\s+AM\b", re.IGNORECASE)
_CONSORS_SELL_RE = re.compile(r"\bVERKAUF\s+AM\b", re.IGNORECASE)
_CONSORS_ORDER_DIR_RE = re.compile(r"\b(?:VERKAUF|KAUF)\s+AM\b", re.IGNORECASE)
_CONSORS_ACTION_DATE_RE = re.compile(
    r"\b(?:VERKAUF|KAUF)\s+AM\s+(\d{2}\.\d{2}\.\d{4})\b", re.IGNORECASE
)
_CONSORS_ORDER_DATE_RE = re.compile(
    r"\bOrderdatum\b[ \t]*[:]?[ \t]*(\d{2}\.\d{2}\.\d{4})\b", re.IGNORECASE
)
_CONSORS_ORDERNUMMER_RE = re.compile(
    r"\bOrdernummer\b[ \t]*[:#]?[ \t]*([A-Z0-9][A-Z0-9._/-]*\d[A-Z0-9._/-]*)",
    re.IGNORECASE,
)
_CONSORS_WKN_LABEL_RE = re.compile(
    r"\bWKN\b[ \t]*[:]?[ \t]+([A-Z0-9]{6})\b", re.IGNORECASE
)
_CONSORS_WKN_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9,])(?<!\d[.,])([A-Z0-9]{6})(?![A-Za-z0-9,])(?![.,]\d)"
)
_CONSORS_ST_RE = re.compile(
    r"(?:\bST\b\.?|\bStück\b)[ \t]+(\d{1,3}(?:\.\d{3})*(?:,\d+)?|\d+(?:,\d+)?)(?!\d)",
    re.IGNORECASE,
)
_CONSORS_KURSWERT_RE = re.compile(
    r"\bKurswert\b[ \t]*[:]?[ \t]*(?:EUR[ \t]*)?([+\-\u2212]?\s*(?:\d{1,3}(?:\.\d{3})*|\d+),\d{2})\b",
    re.IGNORECASE,
)
_CONSORS_REINVEST_RE = re.compile(
    r"WIEDERANLAGE\s+AUS\s+DEM\s+SPARPLAN", re.IGNORECASE
)
_CONSORS_SUMMARY_LINE_RE = re.compile(
    r"^\s*(?:summe|gesamt|hinweis|seite|depotwert|kurswert)\b", re.IGNORECASE
)

_SCALABLE_TX_HEADER_RE = re.compile(
    r"\b(Kauf|Verkauf)\s+eines\s+Finanzinstruments\b", re.IGNORECASE
)
_SCALABLE_TX_BOUNDARY_RE = re.compile(
    r"(?m)^\s*(?:\d{2}\.\d{2}\.\d{4}\b|"
    r"(?:Handelsvolumengebühr|Handelsgebühr|Lastschrift|Kapitalertragsteuer|"
    r"Solidaritätszuschlag|Kirchensteuer|Dividende|Einzahlung|Auszahlung)\b)",
    re.IGNORECASE,
)
_SCALABLE_STK_RE = re.compile(
    r"(\d{1,3}(?:\.\d{3})*(?:,\d+)?|\d+(?:,\d+)?)\s*Stk\.?", re.IGNORECASE
)
_SCALABLE_EUR_AMOUNT_RE = re.compile(
    r"([+\-\u2212]?\s*(?:\d{1,3}(?:\.\d{3})*|\d+),\d{2})\s*EUR\b", re.IGNORECASE
)
_SCALABLE_DEPOT_HEADER_RE = re.compile(r"\bDepotauszug\b", re.IGNORECASE)
_SCALABLE_DEPOT_ROW_RE = re.compile(
    r"^\s*(\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)[ \t]+(.+?)\s*$"
)


@dataclass(frozen=True)
class ParsedSnapshotEntry:
    """Absolute share-count snapshot parsed from a depot statement."""

    stichtag: date
    identifier: str
    is_isin: bool
    anteile: Decimal
    entry_key: str
    doc_type: str


@dataclass(frozen=True)
class ParsedTransactionEntry:
    """Share-count delta transaction parsed from an order or broker statement."""

    datum: date
    identifier: str
    is_isin: bool
    delta_anteile: Decimal
    betrag_eur: Decimal | None
    is_reinvest: bool
    entry_key: str
    doc_type: str


@dataclass(frozen=True)
class ParsedDocumentResult:
    """Classification and parsed entries for a single Paperless document."""

    doc_type: str | None = None
    snapshots: list[ParsedSnapshotEntry] = field(default_factory=list)
    transactions: list[ParsedTransactionEntry] = field(default_factory=list)


def _clean_decimal_input(raw: str) -> str:
    cleaned = raw.replace("\xa0", "").replace(" ", "").replace("\u2212", "-").strip()
    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    if not cleaned:
        raise ValueError("Cannot parse empty decimal string")
    return cleaned


def parse_german_decimal(raw: str) -> Decimal:
    """Parse a German-formatted number (e.g. ``'1.234,56'`` or ``'-150,00'``)."""
    cleaned = _clean_decimal_input(raw)
    normalized = cleaned.replace(".", "").replace(",", ".")
    return Decimal(normalized)


def parse_english_decimal(raw: str) -> Decimal:
    """Parse an English-formatted number (e.g. ``'1,234.56'`` or ``'125.3965'``)."""
    cleaned = _clean_decimal_input(raw)
    normalized = cleaned.replace(",", "")
    return Decimal(normalized)


def _parse_german_date(raw: str) -> date:
    return datetime.strptime(raw.strip(), "%d.%m.%Y").date()


def _extract_consors_wkn_from_row(row_text: str) -> str | None:
    lines = row_text.splitlines()
    candidate_lines: list[str] = []
    if lines:
        candidate_lines.append(lines[0])
    extra = 0
    for line in lines[1:]:
        if _CONSORS_SUMMARY_LINE_RE.match(line):
            break
        if not line.strip():
            continue
        candidate_lines.append(line)
        extra += 1
        if extra >= 3:
            break

    label_match = _CONSORS_WKN_LABEL_RE.search("\n".join(candidate_lines))
    if label_match:
        return label_match.group(1).strip().upper()

    for line in candidate_lines:
        for token in _CONSORS_WKN_TOKEN_RE.findall(line):
            if any(ch.isdigit() for ch in token):
                return token.upper()
    return None


def parse_consors_order(content: str, doc_id: int) -> ParsedTransactionEntry | None:
    """Parse a Consorsbank Orderabrechnung document into a transaction entry.

    Documents containing ``VORMERKUNG`` are strictly ignored.
    """
    del doc_id  # unused; entry_key must stay deterministic across re-uploads
    if not content or not content.strip():
        return None
    lower = content.lower()
    if "vormerkung" in lower or "orderabrechnung" not in lower:
        return None

    is_sell = bool(_CONSORS_SELL_RE.search(content))
    is_buy = bool(_CONSORS_BUY_RE.search(content))
    if not is_sell and not is_buy:
        return None

    date_match = _CONSORS_ORDER_DATE_RE.search(content) or _CONSORS_ACTION_DATE_RE.search(
        content
    )
    if not date_match:
        return None
    datum = _parse_german_date(date_match.group(1))

    wkn_match = _CONSORS_WKN_LABEL_RE.search(content)
    if wkn_match:
        identifier = wkn_match.group(1).strip().upper()
        is_isin = False
    else:
        isin_match = _ISIN_RE.search(content)
        if not isin_match:
            return None
        identifier = isin_match.group(1).strip().upper()
        is_isin = True

    qty_match = _CONSORS_ST_RE.search(content)
    if not qty_match:
        return None
    anteile = abs(parse_german_decimal(qty_match.group(1)))
    if anteile <= 0:
        return None

    delta_anteile = -anteile if is_sell else anteile
    direction = "sell" if is_sell else "buy"

    betrag_eur: Decimal | None = None
    kurswert_match = _CONSORS_KURSWERT_RE.search(content)
    if kurswert_match:
        betrag_eur = abs(parse_german_decimal(kurswert_match.group(1)))

    is_reinvest = bool(_CONSORS_REINVEST_RE.search(content))

    ordernr_match = _CONSORS_ORDERNUMMER_RE.search(content)
    if ordernr_match:
        ordernr = ordernr_match.group(1).strip().rstrip(".,;:")
        entry_key = f"consors_order:{ordernr}:{identifier}"
    else:
        payload = f"{datum.isoformat()}|{identifier}|{delta_anteile}|{direction}"
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
        entry_key = f"consors_order:hash_{digest}:{identifier}"

    return ParsedTransactionEntry(
        datum=datum,
        identifier=identifier,
        is_isin=is_isin,
        delta_anteile=delta_anteile,
        betrag_eur=betrag_eur,
        is_reinvest=is_reinvest,
        entry_key=entry_key,
        doc_type="consors_order",
    )


def parse_consors_depotauszug(content: str, doc_id: int) -> list[ParsedSnapshotEntry]:
    """Parse a Consorsbank Quartals-/Jahresdepotauszug into aggregated WKN snapshots.

    Multiple custody rows for the same WKN are summed into a single entry,
    preserving order of first appearance.
    """
    del doc_id
    if not content or not content.strip():
        return []
    if not _CONSORS_DEPOTAUSZUG_HEADER_RE.search(content):
        return []

    stichtag_match = _PER_DATE_RE.search(content)
    if not stichtag_match:
        return []
    stichtag = _parse_german_date(stichtag_match.group(1))

    st_matches = list(_CONSORS_ST_RE.finditer(content))
    totals: dict[str, Decimal] = {}
    for idx, match in enumerate(st_matches):
        qty = parse_german_decimal(match.group(1))
        if qty < 0:
            continue
        row_end = st_matches[idx + 1].start() if idx + 1 < len(st_matches) else len(content)
        row_text = content[match.start() : row_end]
        wkn = _extract_consors_wkn_from_row(row_text)
        if not wkn:
            continue
        totals[wkn] = totals.get(wkn, Decimal("0")) + qty

    stichtag_iso = stichtag.isoformat()
    return [
        ParsedSnapshotEntry(
            stichtag=stichtag,
            identifier=wkn,
            is_isin=False,
            anteile=total,
            entry_key=f"consors_snapshot:{stichtag_iso}:{wkn}",
            doc_type="consors_snapshot",
        )
        for wkn, total in totals.items()
    ]


def _extract_scalable_booking_date(content: str, start: int, floor: int) -> date | None:
    prefix = content[floor:start]
    if not prefix:
        return None
    raw_lines = prefix.splitlines()
    if raw_lines and not prefix.endswith(("\n", "\r")):
        current_line_dates = _DATE_RE.findall(raw_lines.pop())
        if current_line_dates:
            # When both Buchungsdatum and Wertstellung are present, take Buchungsdatum.
            chosen = (
                current_line_dates[-2]
                if len(current_line_dates) >= 2
                else current_line_dates[-1]
            )
            return _parse_german_date(chosen)

    # Only fall back to preceding lines when the current line prefix has no date.
    kept_lines: list[str] = []
    for line in reversed(raw_lines):
        stripped = line.strip()
        if not stripped:
            continue
        if "stk." in stripped.lower() or _ISIN_RE.search(stripped):
            break
        kept_lines.append(stripped)
        if len(kept_lines) >= 2:
            break
    window = " ".join(reversed(kept_lines))
    dates = _DATE_RE.findall(window)
    if not dates:
        return None
    chosen = dates[-2] if len(dates) >= 2 else dates[-1]
    return _parse_german_date(chosen)


def _extract_scalable_isin(block: str) -> str | None:
    for match in _PAREN_ISIN_RE.finditer(block):
        candidate = re.sub(r"[\s-]+", "", match.group(1)).upper()
        if _ISIN_STRICT_RE.match(candidate):
            return candidate
    fallback = _ISIN_RE.search(block)
    if fallback:
        return fallback.group(1).strip().upper()
    return None


def parse_scalable_kontoauszug(
    content: str, doc_id: int
) -> list[ParsedTransactionEntry]:
    """Parse buy/sell transactions from a Scalable Capital Broker Kontoauszug.

    Documents containing ``tagesgeld`` (case-insensitive) are strictly excluded.
    Fee, tax, and Lastschrift lines are ignored.
    """
    del doc_id
    if not content or not content.strip():
        return []
    if "tagesgeld" in content.lower():
        return []

    matches = list(_SCALABLE_TX_HEADER_RE.finditer(content))
    entries: list[ParsedTransactionEntry] = []
    prev_end = 0
    seq = 0

    for idx, match in enumerate(matches):
        datum = _extract_scalable_booking_date(content, match.start(), prev_end)
        prev_end = match.end()
        if datum is None:
            continue

        block_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
        raw_block = content[match.end() : block_end]

        # Stop before any subsequent booking/fee/tax line starting on a later line.
        newline_pos = raw_block.find("\n")
        if newline_pos != -1:
            boundary = _SCALABLE_TX_BOUNDARY_RE.search(raw_block, newline_pos + 1)
            if boundary:
                raw_block = raw_block[: boundary.start()]

        stk_match = _SCALABLE_STK_RE.search(raw_block)
        if not stk_match:
            continue
        anteile = abs(parse_german_decimal(stk_match.group(1)))
        if anteile <= 0:
            continue

        isin = _extract_scalable_isin(raw_block)
        if not isin:
            continue

        amount: Decimal | None = None
        amount_match = _SCALABLE_EUR_AMOUNT_RE.search(
            raw_block[: stk_match.start()]
        ) or _SCALABLE_EUR_AMOUNT_RE.search(raw_block)
        if amount_match:
            amount = abs(parse_german_decimal(amount_match.group(1)))

        is_buy = match.group(1).lower() == "kauf"
        if is_buy:
            sign = "+"
            delta_anteile = anteile
            betrag_eur = amount
        else:
            sign = "-"
            delta_anteile = -anteile
            betrag_eur = None

        seq += 1
        amount_key = str(amount) if amount is not None else "0.00"
        entry_key = (
            f"scalable_tx:{datum.isoformat()}:{isin}:{sign}:{anteile}:{amount_key}:{seq}"
        )
        entries.append(
            ParsedTransactionEntry(
                datum=datum,
                identifier=isin,
                is_isin=True,
                delta_anteile=delta_anteile,
                betrag_eur=betrag_eur,
                is_reinvest=False,
                entry_key=entry_key,
                doc_type="scalable_tx",
            )
        )

    return entries


def parse_scalable_depotauszug(content: str, doc_id: int) -> list[ParsedSnapshotEntry]:
    """Parse a Scalable Capital Depotauszug using English decimal notation."""
    del doc_id
    if not content or not content.strip():
        return []
    if "tagesgeld" in content.lower():
        return []
    if not _SCALABLE_DEPOT_HEADER_RE.search(content):
        return []

    stichtag_match = _PER_DATE_RE.search(content)
    if not stichtag_match:
        return []
    stichtag = _parse_german_date(stichtag_match.group(1))

    lines = content.splitlines()
    totals: dict[str, Decimal] = {}
    i = 0
    while i < len(lines):
        row_match = _SCALABLE_DEPOT_ROW_RE.match(lines[i])
        if not row_match:
            i += 1
            continue

        qty = parse_english_decimal(row_match.group(1))
        rest = row_match.group(2)

        isin: str | None = None
        same_line_isin = _ISIN_RE.search(rest)
        if same_line_isin:
            isin = same_line_isin.group(1).strip().upper()
            i += 1
        else:
            lookahead = i + 1
            checked = 0
            while lookahead < len(lines) and checked < 3:
                candidate_line = lines[lookahead].strip()
                if not candidate_line:
                    break
                row_ahead = _SCALABLE_DEPOT_ROW_RE.match(lines[lookahead])
                if row_ahead:
                    ahead_qty_raw = row_ahead.group(1)
                    ahead_rest = row_ahead.group(2)
                    if (
                        "." in ahead_qty_raw
                        or "," in ahead_qty_raw
                        or _ISIN_RE.search(ahead_rest)
                    ):
                        break
                next_isin = _ISIN_RE.search(candidate_line)
                if next_isin:
                    isin = next_isin.group(1).strip().upper()
                    break
                lookahead += 1
                checked += 1
            i = lookahead + 1 if isin is not None else i + 1

        if isin and qty >= 0:
            totals[isin] = totals.get(isin, Decimal("0")) + qty

    stichtag_iso = stichtag.isoformat()
    return [
        ParsedSnapshotEntry(
            stichtag=stichtag,
            identifier=isin,
            is_isin=True,
            anteile=total,
            entry_key=f"scalable_snapshot:{stichtag_iso}:{isin}",
            doc_type="scalable_snapshot",
        )
        for isin, total in totals.items()
    ]


def classify_and_parse(title: str, content: str, doc_id: int) -> ParsedDocumentResult:
    """Classify a Paperless document by title/content and parse its entries."""
    if not content or not content.strip():
        return ParsedDocumentResult()

    combined = f"{title}\n{content}"
    combined_lower = combined.lower()
    has_vormerkung = "vormerkung" in combined_lower
    has_tagesgeld = "tagesgeld" in combined_lower

    if _CONSORS_DEPOTAUSZUG_HEADER_RE.search(combined):
        snapshots = parse_consors_depotauszug(content, doc_id)
        if snapshots:
            return ParsedDocumentResult(
                doc_type="consors_snapshot",
                snapshots=snapshots,
                transactions=[],
            )

    if (
        not has_vormerkung
        and "orderabrechnung" in combined_lower
        and _CONSORS_ORDER_DIR_RE.search(content)
    ):
        tx = parse_consors_order(content, doc_id)
        if tx is not None:
            return ParsedDocumentResult(
                doc_type="consors_order",
                snapshots=[],
                transactions=[tx],
            )
        return ParsedDocumentResult()

    if not has_tagesgeld and "scalable capital" in combined_lower:
        if "depotauszug" in combined_lower:
            snapshots = parse_scalable_depotauszug(content, doc_id)
            if snapshots:
                return ParsedDocumentResult(
                    doc_type="scalable_snapshot",
                    snapshots=snapshots,
                    transactions=[],
                )

        if "kontoauszug" in combined_lower:
            txs = parse_scalable_kontoauszug(content, doc_id)
            if txs:
                return ParsedDocumentResult(
                    doc_type="scalable_tx",
                    snapshots=[],
                    transactions=txs,
                )
            return ParsedDocumentResult()

    return ParsedDocumentResult()
