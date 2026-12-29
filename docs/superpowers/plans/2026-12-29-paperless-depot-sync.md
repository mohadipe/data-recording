# Paperless Depot Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatically update `wertpapiere.wkn_bestand_datum` (hybrid snapshots + chronological deltas), record Scalable Capital individual buys in `wertpapiere.wkn_invest_datum`, and tag recognized documents in Paperless-ngx (`DepotImportiert`) using document full text from Paperless-ngx.

**Architecture:** Extend `PaperlessService` with paginated search, document detail fetch, and idempotent tag assignment reusing `_resolve_entity_id`. Add a stateless pure parser module (`paperless_depot_parsers.py`) for Consorsbank and Scalable Capital formats, orchestrated by `PaperlessDepotService` in a two-phase anchor-safe sync (snapshots first, then chronological deltas with retroactive recomputation and post-commit tagging). Wire the service into a daily `06:30` APScheduler job and a manual `POST /api/finance/scan-paperless-depot` REST endpoint, and protect manual UI edits by setting `quelle="manual"`.

**Tech Stack:** Python 3.12+, FastAPI, SQLAlchemy 2.0 ORM, Pydantic v2 / `pydantic-settings`, `httpx`, APScheduler, `pytest` (SQLite In-Memory + `httpx.MockTransport`).

**Spec:** `docs/superpowers/specs/2026-12-29-paperless-depot-sync-design.md`

## Global Constraints

- **Python 3.12+**, strikte Typisierung (Type-Hints auf allen öffentlichen Funktionen/Klassen).
- **Schichten-Architektur:** `api/` (Skinny Controller), `services/` (Logik & Parser), `models/` (SQLAlchemy 2.0 ORM), `core/` (`pydantic-settings`, APScheduler).
- **Datenbank:** Multi-Schema (`wertpapiere.*`), keine rohen SQL-Strings für Inserts/Updates.
- **Secrets:** Ausschließlich via `.env` / Umgebungsvariablen; `.env.example` wird synchron gepflegt. Keine echten Tokens, Namen, Adressen oder IBANs in Code oder Test-Fixtures (vollständig anonymisieren).
- **Zero-Crash-Policy:** Ausfälle, Timeouts oder HTTP-Fehler von Paperless-ngx führen niemals zum Absturz des Daemons oder zum Rollback bereits committeter DB-Importe.
- **Strikte Idempotenz:** `wertpapiere.paperless_import_log` mit `UNIQUE KEY uq_paperless_import_doc_entry (paperless_doc_id, entry_key)` ist primäre Quelle der Wahrheit; erneutes Ausführen erzeugt keine doppelten Bestände oder Investitionen.
- **Tests:** `pytest tests/ -v`, 100 % offline mit Mocks (`httpx.MockTransport`) und SQLite In-Memory (`schema_translate_map={"verbrauch": None, "wertpapiere": None, "hibiscus": None}`).
- **Commits:** Conventional Commits; am Ende Branch pushen und Pull Request auf `main` öffnen.

## Review Focus

1. **Paperless pagination termination** (`next: null`, relative or absolute `next` URLs, and `max_pages` cap) never loops infinitely or crashes when Paperless returns malformed responses — pinned in Task 2 (`test_search_documents_pagination_and_max_pages`).
2. **Consorsbank Depotauszug multi-row WKN aggregation:** when the same WKN appears in multiple custody rows within one Depotauszug, all rows are summed into a single snapshot instead of overwriting with the last row — pinned in Task 3 (`test_parse_consors_depotauszug_sums_duplicate_wkns`).
3. **Scalable Kontoauszug wrapped ISINs and duplicate same-day buys:** ISINs wrapped onto the next line are parsed cleanly, and two identical buys on the same day receive distinct `entry_key`s (`laufende_nr_im_doc`) and accumulate in both `wkn_bestand_datum` and `wkn_invest_datum` — pinned in Task 3 (`test_parse_scalable_kontoauszug_wrapped_isin_and_same_day_duplicates`) and Task 4 (`test_scalable_same_day_buys_sum_invest_and_holdings`).
4. **Retroactive delta recomputation & zero clamping:** a late delta dated after `latest_anchor.datum` but before existing `paperless_delta` rows recalculates all `paperless_delta` rows after that anchor from anchor + applied logged deltas without modifying `manual` or `paperless_snapshot` rows, clamping holdings to `>= Decimal("0")` on full sale — pinned in Task 4 (`test_retroactive_delta_recomputes_subsequent_deltas_and_clamps_zero`).
5. **Post-commit tagging failure & disabled tag:** HTTP 500 / `httpx.ConnectError` during tagging or an empty `PAPERLESS_FINANCE_PROCESSED_TAG` after DB commit never rolls back imported rows or crashes `scan_and_import` — pinned in Task 2 (`test_add_tag_to_document_error_zero_crash`) and Task 4 (`test_tagging_failure_preserves_db_commit_and_empty_tag_disables`).

---

## File Structure

- **Create:** `database/migrations/08_paperless_depot_import.sql` — Widens `wkn_bestand_datum.anteile` to `DECIMAL(14, 6)`, adds `quelle`, creates `paperless_import_log`.
- **Modify:** `src/data_recorder/models/wertpapiere.py` — Updates `WknBestandDatum` (`anteile`, `quelle`), adds `PaperlessImportLog`.
- **Modify:** `src/data_recorder/models/__init__.py` — Exports `PaperlessImportLog`.
- **Modify:** `src/data_recorder/core/config.py` & `.env.example` — Adds `PAPERLESS_FINANCE_MIN_DATE`, `PAPERLESS_FINANCE_PROCESSED_TAG`, `PAPERLESS_SEARCH_MAX_PAGES`.
- **Modify:** `src/data_recorder/services/paperless_service.py` — Adds document summary/detail dataclasses, `search_documents`, `get_document`, `get_or_create_tag`, `add_tag_to_document`.
- **Create:** `src/data_recorder/services/paperless_depot_parsers.py` — Pure stateless parsers & decimal helpers for Consorsbank and Scalable Capital.
- **Create:** `src/data_recorder/services/paperless_depot_service.py` — Two-phase hybrid sync orchestrator (`PaperlessDepotService`, `PaperlessDepotScanResult`).
- **Modify:** `src/data_recorder/core/scheduler.py` — Adds `paperless_depot_daily_poll_job` at `06:30`.
- **Modify:** `src/data_recorder/api/routes_finance.py` — Adds `POST /api/finance/scan-paperless-depot` and sets `record.quelle = "manual"` in `create_or_update_holding`.
- **Tests:** `tests/test_migrations.py`, `tests/test_models_wertpapiere.py`, `tests/test_config.py`, `tests/test_paperless_service.py`, `tests/test_paperless_depot_parsers.py` (new), `tests/test_paperless_depot_service.py` (new), `tests/test_scheduler.py`, `tests/test_api_finance.py`.

---

### Task 1: Database Migration, ORM Models & Configuration

**Files:**
- Create: `database/migrations/08_paperless_depot_import.sql`
- Modify: `src/data_recorder/models/wertpapiere.py`
- Modify: `src/data_recorder/models/__init__.py`
- Modify: `src/data_recorder/core/config.py`
- Modify: `.env.example`
- Test: `tests/test_migrations.py`, `tests/test_models_wertpapiere.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: existing `Base`, `Etf`, `WknBestandDatum` in `data_recorder.models.wertpapiere`, `Settings` in `data_recorder.core.config`.
- Produces:
  - `WknBestandDatum.anteile`: `Mapped[Decimal]` (`Numeric(14, 6)`)
  - `WknBestandDatum.quelle`: `Mapped[str]` (`String(30)`, `nullable=False`, `default="manual"`)
  - `PaperlessImportLog`: exported from `data_recorder.models.wertpapiere` and `data_recorder.models` with columns `id`, `paperless_doc_id`, `entry_key`, `doc_type`, `wkn_id`, `identifier`, `datum`, `delta_anteile`, `bestand_anteile`, `invest_betrag`, `status`, `hinweis`, `imported_at` and unique constraint `uq_paperless_import_doc_entry (paperless_doc_id, entry_key)`
  - `Settings.PAPERLESS_FINANCE_MIN_DATE: str = "2026-09-30"`
  - `Settings.PAPERLESS_FINANCE_PROCESSED_TAG: str = "DepotImportiert"`
  - `Settings.PAPERLESS_SEARCH_MAX_PAGES: int = 20`

- [ ] **Step 1: Write failing tests in `tests/test_migrations.py`, `tests/test_models_wertpapiere.py`, and `tests/test_config.py`**
  - In `tests/test_migrations.py`, add `test_migration_08_paperless_depot_import()` asserting `database/migrations/08_paperless_depot_import.sql` exists and contains `use wertpapiere`, `alter table wertpapiere.wkn_bestand_datum`, `decimal(14, 6)`, `add column quelle varchar(30) not null default 'manual'`, `create table if not exists wertpapiere.paperless_import_log`, `uq_paperless_import_doc_entry`, `delta_anteile`, `bestand_anteile`, `invest_betrag`, and `foreign key (wkn_id)`.
  - In `tests/test_models_wertpapiere.py`:
    - Extend `test_wkn_bestand_datum_crud_and_relationship` (or add a dedicated assertion) verifying default `saved.quelle == "manual"` and 6-decimal precision (`Decimal("159.432156")`).
    - Add `test_paperless_import_log_crud(db_session)` inserting a `PaperlessImportLog` row, checking all fields + `repr`, and verifying `IntegrityError` on duplicate `(paperless_doc_id, entry_key)`.
  - In `tests/test_config.py`, assert defaults in `test_paperless_and_upload_defaults` (or new `test_paperless_depot_settings_defaults_and_env`):
    - `PAPERLESS_FINANCE_MIN_DATE == "2026-09-30"`
    - `PAPERLESS_FINANCE_PROCESSED_TAG == "DepotImportiert"`
    - `PAPERLESS_SEARCH_MAX_PAGES == 20`
    - Custom env overrides work via `monkeypatch.setenv(...)` (including empty string `""` for `PAPERLESS_FINANCE_PROCESSED_TAG`).

- [ ] **Step 2: Run targeted tests to verify they fail**
  Run: `.venv/bin/pytest tests/test_migrations.py tests/test_models_wertpapiere.py tests/test_config.py -v`
  Expected: FAIL (missing migration file, missing `PaperlessImportLog`/`quelle`, missing config fields).

- [ ] **Step 3: Implement migration, ORM models, and config**
  - Create `database/migrations/08_paperless_depot_import.sql`:
    - `USE wertpapiere;`
    - `ALTER TABLE wertpapiere.wkn_bestand_datum MODIFY COLUMN anteile DECIMAL(14, 6) NOT NULL, ADD COLUMN quelle VARCHAR(30) NOT NULL DEFAULT 'manual' AFTER anteile;`
    - `CREATE TABLE IF NOT EXISTS wertpapiere.paperless_import_log (...)` matching spec §6.1 (`id`, `paperless_doc_id`, `entry_key`, `doc_type`, `wkn_id`, `identifier`, `datum`, `delta_anteile`, `bestand_anteile`, `invest_betrag`, `status`, `hinweis`, `imported_at`, `UNIQUE KEY uq_paperless_import_doc_entry (paperless_doc_id, entry_key)`, indexes on `paperless_doc_id`, `wkn_id`, `datum`, FK `CONSTRAINT fk_paperless_import_etf FOREIGN KEY (wkn_id) REFERENCES wertpapiere.etf (id) ON DELETE RESTRICT ON UPDATE RESTRICT`, `ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`).
  - Update `WknBestandDatum` in `src/data_recorder/models/wertpapiere.py`:
    - `anteile: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)`
    - `quelle: Mapped[str] = mapped_column(String(30), nullable=False, default="manual")`
    - Include `quelle` in `__repr__`.
  - Add `PaperlessImportLog(Base)` in `src/data_recorder/models/wertpapiere.py` following `HibiscusImportLog` conventions (`__table_args__` with `UniqueConstraint("paperless_doc_id", "entry_key", name="uq_paperless_import_doc_entry")` and `{"schema": "wertpapiere"}`, `etf: Mapped[Etf | None] = relationship("Etf")`, `__repr__`).
  - Export `PaperlessImportLog` in `src/data_recorder/models/__init__.py` (import + `__all__`).
  - Add to `Settings` in `src/data_recorder/core/config.py`:
    - `PAPERLESS_FINANCE_MIN_DATE: str = "2026-09-30"`
    - `PAPERLESS_FINANCE_PROCESSED_TAG: str = "DepotImportiert"`
    - `PAPERLESS_SEARCH_MAX_PAGES: int = 20`
  - Mirror all three variables with brief German comments in `.env.example`.

- [ ] **Step 4: Run targeted tests to verify they pass**
  Run: `.venv/bin/pytest tests/test_migrations.py tests/test_models_wertpapiere.py tests/test_config.py -v`
  Expected: PASS.

- [ ] **Step 5: Commit Task 1**
  ```bash
  git add database/migrations/08_paperless_depot_import.sql src/data_recorder/models/wertpapiere.py src/data_recorder/models/__init__.py src/data_recorder/core/config.py .env.example tests/test_migrations.py tests/test_models_wertpapiere.py tests/test_config.py
  git commit -m "feat(finance): add paperless import log migration, models and config"
  ```

---

### Task 2: Paperless-ngx Read & Tagging Client

**Files:**
- Modify: `src/data_recorder/services/paperless_service.py`
- Test: `tests/test_paperless_service.py`

**Interfaces:**
- Consumes: existing `PaperlessService._resolve_entity_id(client, endpoint, name_or_id, headers, cache)`, `self.api_url`, `self.api_token`, `self._client`, `self._tag_id_cache`, `Settings.PAPERLESS_SEARCH_MAX_PAGES`.
- Produces (all in `data_recorder.services.paperless_service`):
  - `PaperlessDocumentSummary(id: int, title: str, created: datetime | None, tags: list[int])`
  - `PaperlessDocument(id: int, title: str, content: str, created: datetime | None, tags: list[int])`
  - `async def PaperlessService.search_documents(self, query: str, created_after: date | None = None, max_pages: int | None = None) -> list[PaperlessDocumentSummary]`
  - `async def PaperlessService.get_document(self, doc_id: int) -> PaperlessDocument | None`
  - `async def PaperlessService.get_or_create_tag(self, name: str) -> int | None`
  - `async def PaperlessService.add_tag_to_document(self, doc_id: int, existing_tags: list[int], tag_id: int) -> bool`

- [ ] **Step 1: Write failing tests in `tests/test_paperless_service.py`**
  - `test_search_documents_pagination_and_max_pages`:
    - Verifies `GET /api/documents/?query=...&created__date__gte=2026-09-30` follows absolute and relative `next` URLs across pages, parses `id`, `title`, `created` (ISO string or `None`), `tags`, and stops cleanly when `next` is `None`.
    - Verifies `max_pages=2` stops after exactly 2 requests even if `next` is still non-null (Review Focus #1).
    - Verifies self-referential/repeated `next` URL stops cleanly without infinite loop (Review Focus #1).
  - `test_search_documents_unconfigured_and_errors_zero_crash`: unconfigured client, HTTP 500, and `httpx.ConnectError` all return `[]` without raising.
  - `test_get_document_success_and_errors`: returns `PaperlessDocument` with `content`, `title`, `created`, `tags`; returns `None` on HTTP 404, 500, `httpx.ConnectError`, or unconfigured client.
  - `test_get_or_create_tag_existing_and_created`: reuses existing tag via `GET /api/tags/?name__iexact=...`, caches ID (second call makes no HTTP request), and creates missing tag via `POST /api/tags/` with `{"name": "DepotImportiert"}`.
  - `test_add_tag_to_document_preserves_existing_and_noop`:
    - When `tag_id` is already in `existing_tags`, makes zero HTTP requests and returns `True`.
    - When `tag_id` is missing, sends `PATCH /api/documents/{doc_id}/` with `{"tags": sorted(set(existing_tags) | {tag_id})}` and returns `True`.
  - `test_add_tag_to_document_error_zero_crash`: HTTP 500 and `httpx.ConnectError` return `False` without raising (Review Focus #5).

- [ ] **Step 2: Run targeted tests to verify they fail**
  Run: `.venv/bin/pytest tests/test_paperless_service.py -v`
  Expected: FAIL (`ImportError` / `AttributeError` for new dataclasses/methods).

- [ ] **Step 3: Implement read & tagging methods in `src/data_recorder/services/paperless_service.py`**
  - Store `self.default_search_max_pages = settings.PAPERLESS_SEARCH_MAX_PAGES` in `__init__`.
  - Add small private helpers `_auth_headers() -> dict[str, str]` and `_parse_paperless_datetime(raw: Any) -> datetime | None` and `_parse_tag_ids(raw: Any) -> list[int]` (keeps int IDs only).
  - Implement `search_documents`, `get_document`, `get_or_create_tag` (delegating directly to `self._resolve_entity_id(client, "tags", name, headers, self._tag_id_cache)` — no duplicated lookup/POST logic), and `add_tag_to_document`.
  - For pagination in `search_documents`: track `seen_urls: set[str]`, resolve relative `next` URLs with `urllib.parse.urljoin(f"{self.api_url}/", next_url)`, stop if `not next_url`, `next_url in seen_urls`, or `pages_fetched >= effective_max_pages`.
  - Only create a temporary `httpx.AsyncClient()` when `self._client is None`; reuse `self._client` directly when injected (consistent with `upload_document`).
  - Log warnings on non-2xx / `httpx.RequestError` / unexpected JSON and return `[]` / `None` / `False` (Zero-Crash).

- [ ] **Step 4: Run targeted tests to verify they pass**
  Run: `.venv/bin/pytest tests/test_paperless_service.py -v`
  Expected: PASS.

- [ ] **Step 5: Commit Task 2**
  ```bash
  git add src/data_recorder/services/paperless_service.py tests/test_paperless_service.py
  git commit -m "feat(paperless): add document search, detail fetch and tagging methods"
  ```

---

### Task 3: Pure Broker Document Parsers

**Files:**
- Create: `src/data_recorder/services/paperless_depot_parsers.py`
- Create: `tests/test_paperless_depot_parsers.py`

**Interfaces:**
- Consumes: standard library only (`dataclasses`, `datetime`, `decimal`, `hashlib`, `re`).
- Produces (all in `data_recorder.services.paperless_depot_parsers`):
  - `ParsedSnapshotEntry(stichtag: date, identifier: str, is_isin: bool, anteile: Decimal, entry_key: str, doc_type: str)`
  - `ParsedTransactionEntry(datum: date, identifier: str, is_isin: bool, delta_anteile: Decimal, betrag_eur: Decimal | None, is_reinvest: bool, entry_key: str, doc_type: str)`
  - `ParsedDocumentResult(doc_type: str | None, snapshots: list[ParsedSnapshotEntry], transactions: list[ParsedTransactionEntry])`
  - `parse_german_decimal(raw: str) -> Decimal`
  - `parse_english_decimal(raw: str) -> Decimal`
  - `parse_consors_order(content: str, doc_id: int) -> ParsedTransactionEntry | None`
  - `parse_consors_depotauszug(content: str, doc_id: int) -> list[ParsedSnapshotEntry]`
  - `parse_scalable_kontoauszug(content: str, doc_id: int) -> list[ParsedTransactionEntry]`
  - `parse_scalable_depotauszug(content: str, doc_id: int) -> list[ParsedSnapshotEntry]`
  - `classify_and_parse(title: str, content: str, doc_id: int) -> ParsedDocumentResult`

- [ ] **Step 1: Write failing tests in `tests/test_paperless_depot_parsers.py`**
  Use strictly **anonymized** fixtures matching the verified Paperless layouts from spec §5 (no real names, addresses, depot numbers, or IBANs):
  - `test_decimal_helpers`: `parse_german_decimal("1.234,56")` → `Decimal("1234.56")`, `parse_german_decimal("-150,00")` → `Decimal("-150.00")`, `parse_german_decimal("7,17695")` → `Decimal("7.17695")`, `parse_english_decimal("125.3965")` → `Decimal("125.3965")`, `parse_english_decimal("1,234.56")` → `Decimal("1234.56")`.
  - `test_parse_consors_order_buy_sell_and_reinvest`:
    - Sparplan buy (`ORDERABRECHNUNG` + `KAUF AM`, `Ordernummer`, `Orderdatum`, `WKN`, `ST 7,17695`, `Kurswert`): `delta_anteile == Decimal("7.17695")`, `is_isin is False`, `is_reinvest is False`, `doc_type == "consors_order"`, `entry_key == "consors_order:<ordernr>:<wkn>"`.
    - Reinvest buy with `WIEDERANLAGE AUS DEM SPARPLAN`: `is_reinvest is True`.
    - Sale (`VERKAUF AM`): negative `delta_anteile`.
    - Missing `Ordernummer` falls back to deterministic hash-based `entry_key`.
  - `test_parse_consors_order_ignores_vormerkung`: document containing `VORMERKUNG` returns `None`.
  - `test_parse_consors_depotauszug_sums_duplicate_wkns`: fixture with `Quartalsdepotauszug Wertpapiere per 30.09.2026` where `A1XB5U` appears in 3 custody rows (`50,00000`, `25,04558`, `10,00000`) and `A1T8FV` in 2 rows → asserts single summed entry for `A1XB5U` (`Decimal("85.04558")`) and `entry_key == "consors_snapshot:2026-09-30:A1XB5U"` (Review Focus #2). Also verifies `Jahresdepotauszug` header works.
  - `test_parse_scalable_kontoauszug_buy_sell_and_ignores_fees`: parses `Kauf eines Finanzinstruments -150,00 EUR\n\n8,269018 Stk. Muster ETF\n(IE00BK5BQT80)` (`+delta`, `betrag_eur == Decimal("150.00")`, `is_isin is True`) and `Verkauf eines Finanzinstruments +250,00 EUR ...` (`-delta`, `betrag_eur is None`), ignoring `Handelsvolumengebühr`, `Handelsgebühr`, tax lines, and `Lastschrift`.
  - `test_parse_scalable_kontoauszug_wrapped_isin_and_same_day_duplicates`: line-wrapped ISIN and two identical buys on the same day produce 2 distinct `entry_key`s ending in different sequence numbers (`:1`, `:2`) (Review Focus #3).
  - `test_parse_scalable_depotauszug_english_decimals`: `Depotauszug\nper 30.09.2026` with `125.3965 Muster Global ETF (Acc) ...\nIE00BK5BQT80 LU` → `anteile == Decimal("125.3965")`, `stichtag == date(2026, 9, 30)`, `is_isin is True`, `entry_key == "scalable_snapshot:2026-09-30:IE00BK5BQT80"`.
  - `test_classify_and_parse_routes_and_rejects_irrelevant`: routes all 4 formats cleanly (including title variant `Monatlicher Kontoauszug Broker Scalable Capital`), rejects `Tagesgeld` Kontoauszug, `VORMERKUNG`, Steuerbescheinigung, and empty content (`doc_type is None`, empty lists).

- [ ] **Step 2: Run targeted tests to verify they fail**
  Run: `.venv/bin/pytest tests/test_paperless_depot_parsers.py -v`
  Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `src/data_recorder/services/paperless_depot_parsers.py`**
  - Implement pure, stateless parsers matching all spec §5 rules and the exact dataclass/function signatures above.
  - Normalize extracted WKN/ISIN identifiers to uppercase stripped strings.
  - Always treat `VORMERKUNG` as ignored in `parse_consors_order` and `classify_and_parse`.
  - Always exclude documents containing `tagesgeld` (case-insensitive) from Scalable Broker parsing.
  - Aggregate Consorsbank Depotauszug rows by uppercase WKN using `Decimal` summation (preserving order of first appearance).
  - In `parse_scalable_kontoauszug`, include `laufende_nr_im_doc` in `entry_key` format `scalable_tx:<datum>:<isin>:<sign>:<anteile>:<betrag>:<idx>`, where `sign` is `"+"` for Kauf and `"-"` for Verkauf, and `betrag_eur` is `abs(amount)` for Kauf and `None` for Verkauf.

- [ ] **Step 4: Run targeted tests to verify they pass**
  Run: `.venv/bin/pytest tests/test_paperless_depot_parsers.py -v`
  Expected: PASS.

- [ ] **Step 5: Commit Task 3**
  ```bash
  git add src/data_recorder/services/paperless_depot_parsers.py tests/test_paperless_depot_parsers.py
  git commit -m "feat(finance): add pure parsers for Consorsbank and Scalable Paperless documents"
  ```

---

### Task 4: Hybrid Depot Sync Service

**Files:**
- Create: `src/data_recorder/services/paperless_depot_service.py`
- Create: `tests/test_paperless_depot_service.py`

**Interfaces:**
- Consumes:
  - `PaperlessService` (`search_documents`, `get_document`, `get_or_create_tag`, `add_tag_to_document`) from Task 2
  - `classify_and_parse`, `ParsedSnapshotEntry`, `ParsedTransactionEntry`, `ParsedDocumentResult` from Task 3
  - `Etf`, `WknBestandDatum`, `WknInvestDatum`, `PaperlessImportLog` from Task 1
  - `Settings` (`PAPERLESS_FINANCE_MIN_DATE`, `PAPERLESS_FINANCE_PROCESSED_TAG`) from Task 1
- Produces (in `data_recorder.services.paperless_depot_service`):
  - `PaperlessDepotScanResult(scanned_docs: int = 0, relevant_docs: int = 0, applied_snapshots: int = 0, applied_deltas: int = 0, added_investments: int = 0, tagged_docs: int = 0, skipped_count: int = 0, details: list[dict[str, Any]] = field(default_factory=list))` — each item in `details` uses keys `doc_id`, `doc_type`, `entry_key`, `identifier`, `wkn`, `datum`, `status`, `delta_anteile`, `bestand_anteile`, `invest_betrag`, `hinweis`
  - `PaperlessDepotService(paperless_service: PaperlessService | None = None, min_date: date | None = None, processed_tag: str | None = None)`
  - `async def PaperlessDepotService.scan_and_import(self, session: Session | None = None, min_date: date | None = None, dry_run: bool = False) -> PaperlessDepotScanResult`

- [ ] **Step 1: Write failing tests in `tests/test_paperless_depot_service.py`**
  Use SQLite In-Memory fixture (same `schema_translate_map` pattern as `tests/test_hibiscus_service.py`) and a fake/mocked `PaperlessService`:
  - `test_initial_run_applies_snapshots_then_deltas_and_tags_relevant_docs`: Consorsbank + Scalable snapshots and subsequent buys/sells populate `wkn_bestand_datum` (`quelle='paperless_snapshot'` / `'paperless_delta'`), Scalable buys populate `wkn_invest_datum`, Consorsbank orders do **not** touch `wkn_invest_datum`, recognized docs get tagged with `DepotImportiert`, irrelevant docs (`Tagesgeld`, `VORMERKUNG`) are not tagged.
  - `test_idempotency_second_run_skips_logged_entries`: running `scan_and_import` twice with identical documents yields 0 new snapshots, 0 new deltas, 0 new investments, and unchanged DB rows (even if the Paperless tag were removed manually).
  - `test_anchor_protection_ignores_tx_on_or_before_anchor_and_preserves_manual`:
    - A transaction with `tx.datum <= manual.datum` or `tx.datum <= snapshot.datum` logs `status="skipped_before_anchor"` and does not alter holdings.
    - A snapshot on the same date as a `quelle="manual"` row logs `status="skipped_manual_exists"` and does not overwrite the manual row.
    - A snapshot on the same date as a `quelle="paperless_delta"` row replaces it with `quelle="paperless_snapshot"`.
  - `test_retroactive_delta_recomputes_subsequent_deltas_and_clamps_zero`:
    - After anchor `2026-09-30` (`100.0`) and delta `2026-10-15` (`+10.0` → `110.0`), a late delta arrives for `2026-10-05` (`+5.0`) → recomputes `2026-10-05` (`105.0`) and `2026-10-15` (`115.0`) without touching anchor/manual rows.
    - A sale exceeding holdings clamps the computed balance to `Decimal("0")` (Review Focus #4).
  - `test_scalable_same_day_buys_sum_invest_and_holdings`: two Scalable buys for the same ISIN on the same date in one run sum into a single `wkn_invest_datum` row and cumulative `wkn_bestand_datum` row (Review Focus #3).
  - `test_scalable_existing_invest_not_double_counted`: pre-existing `wkn_invest_datum` for `(wkn_id, datum)` is preserved unchanged and logs `status="skipped_duplicate_invest"`.
  - `test_unknown_security_skipped_and_logged`: unrecognized ISIN/WKN logs `status="skipped_unknown_security"` with `wkn_id=None` and does not crash.
  - `test_dry_run_leaves_db_and_paperless_untouched`: returns full computed counts/details, writes zero rows to `wkn_bestand_datum`, `wkn_invest_datum`, or `paperless_import_log`, and never calls `get_or_create_tag` or `add_tag_to_document`.
  - `test_tagging_failure_preserves_db_commit_and_empty_tag_disables`: `add_tag_to_document` returning `False` or raising keeps committed DB rows intact; `processed_tag=""` skips all tag API calls (Review Focus #5).

- [ ] **Step 2: Run targeted tests to verify they fail**
  Run: `.venv/bin/pytest tests/test_paperless_depot_service.py -v`
  Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `src/data_recorder/services/paperless_depot_service.py`**
  - Search queries: `("Consorsbank", "Scalable Capital")`; deduplicate candidate documents by `doc.id`.
  - When `session is None`, open and close `get_db_session("wertpapiere")` context (matching `HibiscusService` style).
  - Respect already-logged `(paperless_doc_id, entry_key)` pairs from `paperless_import_log` before applying.
  - Build case-insensitive lookup dicts from `wertpapiere.etf` for both `isin` and `wkn`.
  - Phase 1: apply snapshots chronologically (`stichtag`, `paperless_doc_id`, `entry_key`).
  - Phase 2: apply transactions chronologically (`datum`, `paperless_doc_id`, `entry_key`):
    - Latest anchor = highest `datum` in `wkn_bestand_datum` where `wkn_id == etf.id` and `quelle IN ("manual", "paperless_snapshot")`. Compare `tx.datum <= latest_anchor.datum` against that latest anchor so a newer anchor always shields older transactions (`skipped_before_anchor`).
    - Maintain `recompute_wkn_ids: set[int]` for any security where a newly applied delta has `tx.datum` strictly earlier than an existing `quelle == "paperless_delta"` row after `latest_anchor.datum`; after inserting all new applied deltas, recompute all `paperless_delta` rows strictly after `latest_anchor.datum` from `latest_anchor.anteile` plus ordered `applied` deltas from `paperless_import_log` (plus in-memory pending entries during `dry_run`), clamping each step with `max(Decimal("0"), running)`.
  - Scalable investments (`doc_type == "scalable_tx"`, `delta_anteile > 0`, `betrag_eur is not None and betrag_eur > 0`): track `preexisting_invest_keys: set[tuple[int, date]]` queried once from `wkn_invest_datum` before this run. If `(wkn_id, tx.datum)` is in `preexisting_invest_keys`, record `skipped_duplicate_invest` (do not overwrite or add). Otherwise insert or sum into the row created in this run.
  - When `dry_run=False`: `session.commit()` first, then tag each relevant doc (where `parsed.doc_type is not None` and at least one snapshot or transaction entry was parsed) if `self.processed_tag` is non-empty. Wrap tagging in `try/except Exception` logging `logger.warning` so tagging errors never affect DB state or crash the job.

- [ ] **Step 4: Run targeted tests to verify they pass**
  Run: `.venv/bin/pytest tests/test_paperless_depot_service.py -v`
  Expected: PASS.

- [ ] **Step 5: Commit Task 4**
  ```bash
  git add src/data_recorder/services/paperless_depot_service.py tests/test_paperless_depot_service.py
  git commit -m "feat(finance): add hybrid Paperless depot sync service with anchor protection and tagging"
  ```

---

### Task 5: Scheduler Job, REST API Endpoint & Manual UI Override Protection

**Files:**
- Modify: `src/data_recorder/core/scheduler.py`
- Modify: `src/data_recorder/api/routes_finance.py`
- Test: `tests/test_scheduler.py`, `tests/test_api_finance.py`

**Interfaces:**
- Consumes: `PaperlessDepotService.scan_and_import` and `PaperlessDepotScanResult` from Task 4; `WknBestandDatum.quelle` from Task 1.
- Produces:
  - `async def paperless_depot_daily_poll_job() -> None` registered in `init_scheduler()` with `id="paperless_depot_daily_poll"`, `CronTrigger(hour=6, minute=30)`, `replace_existing=True`, `misfire_grace_time=3600`
  - Pydantic schemas in `routes_finance.py`: `ScanPaperlessDepotRequest(min_date: datetime.date | None = None, dry_run: bool = False)`, `PaperlessDepotItemResponse(doc_id: int, doc_type: str | None = None, entry_key: str | None = None, identifier: str | None = None, wkn: str | None = None, datum: str | None = None, status: str, delta_anteile: float | None = None, bestand_anteile: float | None = None, invest_betrag: float | None = None, hinweis: str | None = None)`, `ScanPaperlessDepotResponse`
  - `POST /api/finance/scan-paperless-depot` returning `ScanPaperlessDepotResponse`
  - `create_or_update_holding` (`POST /api/finance/holdings`) sets `record.quelle = "manual"` on both insert and update

- [ ] **Step 1: Write failing tests in `tests/test_scheduler.py` and `tests/test_api_finance.py`**
  - In `tests/test_scheduler.py`:
    - `test_init_scheduler_registers_paperless_depot_daily_job`: verifies job ID `"paperless_depot_daily_poll"`, `CronTrigger`, `hour == "6"`, `minute == "30"`.
    - `test_paperless_depot_daily_poll_job_calls_service`: patches `PaperlessDepotService.scan_and_import` (`AsyncMock`) and verifies it is awaited once.
    - `test_paperless_depot_daily_poll_job_zero_crash_on_exception`: raises `RuntimeError` from mock and verifies job swallows and logs without raising.
  - In `tests/test_api_finance.py`:
    - `test_scan_paperless_depot_endpoint_success_and_dry_run`: patches `PaperlessDepotService.scan_and_import` (`AsyncMock`), posts empty body (defaults `min_date=None, dry_run=False`) and `{"min_date": "2026-10-01", "dry_run": true}`, checks HTTP 200 and response payload fields (`status`, `message`, `scanned_docs`, `relevant_docs`, `applied_snapshots`, `applied_deltas`, `added_investments`, `tagged_docs`, `skipped_count`, `details`).
    - `test_create_or_update_holding_sets_quelle_manual`: seeds a `WknBestandDatum` with `quelle="paperless_delta"`, updates it via `POST /api/finance/holdings`, verifies `record.quelle == "manual"`.

- [ ] **Step 2: Run targeted tests to verify they fail**
  Run: `.venv/bin/pytest tests/test_scheduler.py tests/test_api_finance.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement scheduler job, API endpoint, and `quelle="manual"` protection**
  - In `src/data_recorder/core/scheduler.py`: add `paperless_depot_daily_poll_job` (modeled after `hibiscus_daily_poll_job`, awaiting `service.scan_and_import()` directly since it is async) and register it in `init_scheduler()`.
  - In `src/data_recorder/api/routes_finance.py`:
    - Add `ScanPaperlessDepotRequest`, `PaperlessDepotItemResponse`, `ScanPaperlessDepotResponse` (consistent with `ScanHibiscusRequest`/`ScanHibiscusResponse`).
    - Add `@api_router.post("/scan-paperless-depot", response_model=ScanPaperlessDepotResponse, ...)` calling `await PaperlessDepotService().scan_and_import(session=session_wp, min_date=min_date, dry_run=dry_run)`.
    - In `create_or_update_holding`: set `quelle="manual"` on new `WknBestandDatum` and `record.quelle = "manual"` on existing record update.

- [ ] **Step 4: Run full test suite**
  Run: `.venv/bin/pytest tests/ -v`
  Expected: all tests PASS (0 failures, exit code 0).

- [ ] **Step 5: Commit Task 5**
  ```bash
  git add src/data_recorder/core/scheduler.py src/data_recorder/api/routes_finance.py tests/test_scheduler.py tests/test_api_finance.py
  git commit -m "feat(finance): schedule daily paperless depot sync and expose scan endpoint"
  ```

---

## Verification & PR Checklist (After Task 5)

- Run `.venv/bin/pytest tests/ -v` and verify 0 failures.
- Run `git status -sb` to confirm clean working tree.
- Push `feat/paperless-depot-sync` to `origin` and open a Pull Request targeting `main` (`gh pr create`).
