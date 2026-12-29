# Design: Automatische Bestands- & Investitions-Aktualisierung aus Paperless-ngx

- **Datum:** 2026-12-29
- **Repository:** `data-recording`
- **Status:** Freigegeben

---

## 1. Ziel & Kontext (Intent & Why)

Aktuell liest `HibiscusService` täglich um 06:00 Uhr Sparpläne und Dividenden aus Hibiscus und schreibt sie nach `wertpapiere.wkn_invest_datum` bzw. `wertpapiere.wkn_ertrag_datum`. Die Anteilsbestände in `wertpapiere.wkn_bestand_datum` werden bisher ausschließlich manuell gepflegt und veralten nach jeder Ausführung. Zudem sieht Hibiscus bei Scalable Capital nur Sammel-Lastschriften, nicht die einzelnen ETF-/Aktienkäufe.

Da alle Consorsbank- und Scalable-Capital-Dokumente bereits mit sauberem Volltext (`content`) in **Paperless-ngx** (`http://192.168.2.125:53824`) liegen, sollen künftig:

1. **Anteilsbestände (`wertpapiere.wkn_bestand_datum`)** automatisch und exakt aus den Paperless-Dokumenten beider Broker aktualisiert werden.
2. **Einzel-Investitionsbeträge von Scalable Capital (`wertpapiere.wkn_invest_datum`)** direkt aus den monatlichen Broker-Kontoauszügen ergänzt werden.

---

## 2. Ziele, Nicht-Ziele & Anti-Ziele

### Ziele
- **Hybrid-Bestandsmodell:** Quartals-Depotauszüge setzen exakte absolute Stichtags-Anker; laufende Käufe und Verkäufe schreiben den Bestand danach chronologisch als Deltas fort.
- **Scalable-Einzelinvestments:** Käufe aus Scalable-Broker-Kontoauszügen werden nach `wertpapiere.wkn_invest_datum` übernommen.
- **Strikte Idempotenz:** Ein eigenes Import-Log (`wertpapiere.paperless_import_log`) verhindert doppelte Verarbeitung derselben Dokumente oder Buchungszeilen.
- **Sichtbare Markierung in Paperless:** Erkannte und verarbeitete Wertpapier-Dokumente werden automatisch mit einem konfigurierbaren Tag gekennzeichnet (`PAPERLESS_FINANCE_PROCESSED_TAG`, Default `DepotImportiert`, passend zum bestehenden Tag `Zaehlerbeleg`).
- **Zero-Crash-Policy:** Ausfälle oder Timeouts von Paperless-ngx führen niemals zum Absturz des Daemons.
- **100 % offline testbar:** Alle Parser, Service-Logik und API-Tests laufen ohne Live-Zugriff auf Paperless oder MySQL (SQLite In-Memory + anonymisierte Fixtures).

### Nicht-Ziele
- Keine automatische Neuanlage unbekannter Wertpapiere in `wertpapiere.etf`.
- Kein doppeltes Buchen von Consorsbank-`wkn_invest_datum` (dies bleibt Aufgabe von `HibiscusService`).
- Kein PDF-Download und kein eigenes OCR – wir nutzen ausschließlich den von Paperless-ngx gelieferten `content`-Volltext.
- Keine inhaltlichen Änderungen an Dokumenten in Paperless-ngx (Titel, Korrespondent, Typ oder bestehende Tags bleiben unangetastet; lediglich das konfigurierte Import-Tag wird ergänzt).

### Anti-Ziele
- **Kein Doppelzählen von Transaktionen**, die bereits in einem gleich neuen oder neueren manuellen bzw. Quartals-Anker enthalten sind.
- **Kein Überschreiben manueller Bestands-Snapshots** am selben Stichtag durch automatische Importe.
- **Kein doppeltes Buchen bereits vorhandener `wkn_invest_datum`-Einträge** (z. B. manuell gepflegte Scalable-Käufe wie `A2PKXG` am `2026-10-01`).

---

## 3. Rahmenbedingungen (Constraints)

Gemäß `AGENTS.md`:
- **Python 3.12+**, strikte Typisierung (Type-Hints auf allen öffentlichen Funktionen/Klassen).
- **Schichten-Architektur:** `api/` (Skinny Controller), `services/` (Logik & Parser), `models/` (SQLAlchemy 2.0 ORM), `core/` (`pydantic-settings`, APScheduler).
- **Datenbank:** Multi-Schema (`wertpapiere.*`), keine rohen SQL-Strings für Inserts/Updates.
- **Secrets:** Ausschließlich via `.env` / Umgebungsvariablen; `.env.example` wird synchron gepflegt.
- **Tests:** `pytest tests/ -v`, 100 % offline mit Mocks und SQLite In-Memory.

---

## 4. Betrachtete Ansätze & Entscheidung

| Ansatz | Funktionsweise | Trade-off | Bewertung |
|---|---|---|---|
| **1. Nur laufende Käufe (Deltas)** | Parst Consorsbank-`KAUF_` & Scalable-`Kontoauszug Broker` und addiert Stückzahlen auf den letzten Bestand. | Zeitnah aktuell, aber ein fehlendes oder verspätetes Dokument führt zu dauerhaftem Drift. | Verworfen |
| **2. Nur Quartals-Depotauszüge (Snapshots)** | Parst nur Quartals-/Depotauszüge und schreibt absolute Stände. | Kein Drift möglich, aber zwischen den Quartalen bis zu 3 Monate veraltet. | Verworfen |
| **3. Hybrid (Quartals-Anker + laufende Deltas)** | Quartals-Depotauszüge setzen selbst-korrigierende absolute Anker; Kauf-/Verkaufsdokumente rechnen danach chronologisch Stückzahlen auf/ab. | Vier statt zwei kleine Parser, dafür immer zeitnah **und** automatisch geeicht. | **Gewählt (inkl. Scalable-Einzelinvestments)** |

---

## 5. Verifizierte Dokumentenformate in Paperless-ngx

Anhand der echten Dokumente `6152`, `6126`, `6352`, `6149` (Consorsbank) sowie `6379`, `6375`, `6170` (Scalable Capital) verifiziert:

- **Metadaten:** Es sind aktuell keine Tags, Korrespondenten oder Dokumenttypen gesetzt (`tags=[]`, `correspondent=None`, `document_type=None`). Die Suche erfolgt daher gezielt über die Paperless-Volltext-/Titelsuche (`GET /api/documents/?query=...`).

### 5.1 Consorsbank Orderabrechnung (Delta)
- Beispiel-IDs: `6152` (Sparplan `A1XB5U`), `6126` (Sparplan `LYX0CA`), `6352` (Wiederanlage `LYX0CA`).
- Erkennung: Titel/Text enthält `ORDERABRECHNUNG` und `KAUF AM` bzw. `VERKAUF AM`. Dokumente mit `VORMERKUNG` werden strikt ignoriert.
- Felder: `Ordernummer`, `Orderdatum` (`DD.MM.YYYY`), `WKN` (6 Zeichen), `ISIN` (12 Zeichen), `ST <anzahl>` (deutsches Dezimalkomma, z. B. `7,17695`), `Kurswert` (EUR), optional Marker `WIEDERANLAGE AUS DEM SPARPLAN`.
- Vorzeichen: `KAUF` → `+anteile`, `VERKAUF` → `-anteile`.
- `entry_key`: z. B. `consors_order:<ordernummer>:<wkn>` (Fallback: Hash über Datum + WKN + Stückzahl + Richtung).

### 5.2 Consorsbank Quartalsdepotauszug (Anker / Snapshot)
- Beispiel-ID: `6149` (`QUARTALSDEPOTAUSZUG_WERTPAPIERE_818655427_dat20260930_...`).
- Erkennung: `Quartalsdepotauszug Wertpapiere per DD.MM.YYYY` (oder `Jahresdepotauszug`).
- Felder: Stichtag `DD.MM.YYYY`; Zeilen mit `ST <anzahl> ... <WKN>`.
- **Wichtige Besonderheit:** Dieselbe WKN kann in mehreren Posten/Verwahrarten auftreten (z. B. `A1T8FV` 2×, `A1XB5U` 3×, `LYX0CA` 2×) → alle Posten derselben WKN müssen für den Gesamtbestand **summiert** werden.
- `entry_key`: `consors_snapshot:<stichtag>:<wkn>`.

### 5.3 Scalable Capital Broker-Kontoauszug (Delta + Einzelinvestitionen)
- Beispiel-IDs: `6379` (Okt 2026, inkl. Verkauf `US5949181045`), `6375` (Nov 2026).
- Erkennung: Titel/Text enthält `Scalable Capital` und `Kontoauszug`, **nicht** `Tagesgeld`.
- Felder je Buchung: Buchungsdatum `DD.MM.YYYY`, Wertstellung `DD.MM.YYYY`, Typ `Kauf eines Finanzinstruments` (`+anteile`, Betrag negativ → Invest = `abs(betrag)`) oder `Verkauf eines Finanzinstruments` (`-anteile`), Stückzahl `<zahl> Stk.` (deutsches Kommaformat, z. B. `8,269018 Stk.`), `(ISIN)` (kann auf Folgezeile umgebrochen sein).
- Hinweis: Gebührenzeilen (`Handelsvolumengebühr`, `Handelsgebühr`), Steuern und Lastschriften werden nicht als Anteils-Deltas gebucht.
- `entry_key`: `scalable_tx:<datum>:<isin>:<sign>:<anteile>:<betrag>:<laufende_nr_im_doc>` (eindeutig auch bei zwei identischen Käufen am selben Tag).

### 5.4 Scalable Capital Depotauszug (Anker / Snapshot)
- Beispiel-ID: `6170` (`20261002 Depotauszug Broker Scalable Capital`).
- Erkennung: `Scalable Capital` und `Depotauszug` sowie `per DD.MM.YYYY`.
- Felder: Stichtag `DD.MM.YYYY`; Positionen mit **Punkt-Dezimalformat** (z. B. `125.3965 Vanguard FTSE All-World (Acc) ...`) und `ISIN` auf der Folgezeile.
- `entry_key`: `scalable_snapshot:<stichtag>:<isin>`.

---

## 6. Technisches Design

### 6.1 Datenbank-Migration & ORM-Modelle
- **Neue Migration:** `database/migrations/08_paperless_depot_import.sql`
  1. **Erweiterung `wertpapiere.wkn_bestand_datum`:**
     - Neue Spalte `quelle VARCHAR(30) NOT NULL DEFAULT 'manual'` (zulässige Werte: `manual`, `paperless_snapshot`, `paperless_delta`).
  2. **Neue Tabelle `wertpapiere.paperless_import_log`:**
     - `id INT AUTO_INCREMENT PRIMARY KEY`
     - `paperless_doc_id INT NOT NULL`
     - `entry_key VARCHAR(255) NOT NULL`
     - `doc_type VARCHAR(50) NOT NULL` (`consors_order`, `consors_snapshot`, `scalable_tx`, `scalable_snapshot`)
     - `wkn_id INT NULL` (FK auf `wertpapiere.etf(id)`)
     - `identifier VARCHAR(50) NULL` (WKN oder ISIN aus dem Dokument)
     - `datum DATE NOT NULL`
     - `delta_anteile DECIMAL(14, 6) NULL` (bei Deltas)
     - `bestand_anteile DECIMAL(14, 6) NULL` (gesetzter Zielbestand / Snapshot)
     - `invest_betrag DECIMAL(12, 2) NULL` (bei Scalable-Käufen)
     - `status VARCHAR(30) NOT NULL` (`applied`, `skipped_before_anchor`, `skipped_manual_exists`, `skipped_unknown_security`, `skipped_duplicate_invest`)
     - `hinweis VARCHAR(500) NULL`
     - `imported_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP`
     - `UNIQUE KEY uq_paperless_import_doc_entry (paperless_doc_id, entry_key)`
- **ORM (`src/data_recorder/models/wertpapiere.py` & `__init__.py`):**
  - `WknBestandDatum.quelle` ergänzen.
  - Neues Modell `PaperlessImportLog` analog zu `HibiscusImportLog`.

### 6.2 Paperless-Client (`src/data_recorder/services/paperless_service.py`)
Erweiterung um Lese- und Tagging-Methoden (nutzen bestehende `api_url`/`api_token` und `http_client`-Injection):
- `search_documents(query: str, created_after: date | None = None, max_pages: int = 20) -> list[PaperlessDocumentSummary]` (paginiert über `GET /api/documents/`).
- `get_document(doc_id: int) -> PaperlessDocument | None` (`GET /api/documents/{doc_id}/` inkl. `content`, `title`, `created`, `tags`).
- `get_or_create_tag(name: str) -> int | None` (`GET /api/tags/?name__iexact=...`; legt das Tag bei Bedarf via `POST /api/tags/` mit `{"name": name}` an).
- `add_tag_to_document(doc_id: int, existing_tags: list[int], tag_id: int) -> bool` (`PATCH /api/documents/{doc_id}/` mit `{"tags": sorted(set(existing_tags) | {tag_id})}`; überspringt den Request, wenn `tag_id` bereits in `existing_tags` enthalten ist).
- Fehlerbehandlung: `httpx.RequestError` oder non-2xx werden mit `logger.warning` protokolliert und geben leere Liste / `None` / `False` zurück (Zero-Crash). Ein fehlgeschlagenes Tagging rollt niemals einen bereits erfolgreichen DB-Import zurück.

### 6.3 Parser-Modul (`src/data_recorder/services/paperless_depot_parsers.py`)
Zustandslose, reine Funktionen ohne DB- oder HTTP-Abhängigkeiten:
- Dataclasses: `ParsedSnapshotEntry(stichtag, identifier, is_isin, anteile, entry_key)`, `ParsedTransactionEntry(datum, identifier, is_isin, delta_anteile, betrag_eur, is_reinvest, entry_key)`.
- Zahlen-Helper: `parse_german_decimal("1.234,56")` und `parse_english_decimal("125.3965")` → `Decimal`.
- Vier Parser:
  - `parse_consors_order(content: str, doc_id: int) -> ParsedTransactionEntry | None`
  - `parse_consors_depotauszug(content: str, doc_id: int) -> list[ParsedSnapshotEntry]`
  - `parse_scalable_kontoauszug(content: str, doc_id: int) -> list[ParsedTransactionEntry]`
  - `parse_scalable_depotauszug(content: str, doc_id: int) -> list[ParsedSnapshotEntry]`
- Dispatcher `classify_and_parse(title: str, content: str, doc_id: int)` sortiert irrelevante Dokumente (Tagesgeld, Vormerkungen, Steuermitteilungen, etc.) sauber aus.

### 6.4 Orchestrierung (`src/data_recorder/services/paperless_depot_service.py`)
Ablauf pro Scan-Lauf (mit optionalem `min_date` und `dry_run`):

1. **Kandidaten laden:** Paperless nach Dokumenten ab `min_date` suchen (`Consorsbank`, `Scalable Capital`), Details + `content` nur für noch nicht vollständig verarbeitete Dokumente oder bei Bedarf abrufen.
2. **Matching auf `wertpapiere.etf`:** Lookup über `isin` und `wkn` (case-insensitive). Unbekannte Wertpapiere (z. B. `GB00BLD4ZM24` oder bereits verkaufte Positionen ohne Eintrag in `etf`) werden als `skipped_unknown_security` geloggt und übersprungen.
3. **Phase 1 — Absolute Anker (Snapshots) anwenden:**
   - Sortiert chronologisch nach `stichtag`.
   - Existiert für `(wkn_id, stichtag)` noch kein Eintrag in `wkn_bestand_datum`: neu anlegen mit `quelle='paperless_snapshot'`.
   - Existiert bereits ein Eintrag mit `quelle='manual'`: **nicht überschreiben** (`skipped_manual_exists`).
   - Existiert bereits ein Eintrag mit `quelle='paperless_delta'`: durch den exakten Snapshot ersetzen (`quelle='paperless_snapshot'`).
4. **Phase 2 — Laufende Transaktionen (Deltas) chronologisch anwenden:**
   - Sortiert nach `(tx.datum, paperless_doc_id, entry_key)`.
   - Für jedes Wertpapier den jüngsten **Anker** bestimmen (`wkn_bestand_datum` mit `quelle IN ('manual', 'paperless_snapshot')`).
   - **Anker-Schutzregel:**
     - Wenn `tx.datum <= latest_anchor.datum`: Bestand **nicht** verändern (Transaktion ist im Anker bereits enthalten) → Log mit `status='skipped_before_anchor'`.
     - Wenn `tx.datum > latest_anchor.datum`: Letzten bekannten Bestand (`datum <= tx.datum`, inkl. vorheriger Deltas) lesen, `neuer_bestand = max(Decimal("0"), basis + tx.delta_anteile)` berechnen und in `wkn_bestand_datum` (`quelle='paperless_delta'`) schreiben/aktualisieren.
   - **Hinweis zu nachgereichten Deltas / neuen Quartals-Ankern:**
     - Trifft ein neuer Quartals-Anker ein, überschreibt er am Stichtag ggf. einen älteren `paperless_delta`-Stand (niemals `manual`). Danach liegende Deltas bleiben ab dem neuen Anker gültig.
     - Trifft ein Delta rückwirkend für ein Datum `d` ein, das `> latest_anchor.datum`, aber `< bereits gebuchte paperless_delta`-Stände ist, werden alle `paperless_delta`-Einträge für dieses Wertpapier nach `latest_anchor.datum` sauber aus dem Anker + allen geloggten Deltas (`paperless_import_log`) neu berechnet.
5. **Scalable-Einzelinvestments (`wkn_invest_datum`):**
   - Gilt ausschließlich für Scalable-Käufe (`doc_type == 'scalable_tx'` und `delta_anteile > 0` und `betrag_eur > 0`).
   - Schutz vor Doppelbuchung: Existiert für `(wkn_id, tx.datum)` bereits ein Eintrag in `wkn_invest_datum` aus **vorherigen Läufen / manueller Pflege** (nicht erst im aktuellen Lauf für denselben `(wkn_id, datum)` neu angelegt), wird **nicht** addiert (`skipped_duplicate_invest` im Log).
   - Mehrere Scalable-Käufe derselben ISIN am selben Tag innerhalb **desselben** Laufs werden sauber aufsummiert.
5b. **Paperless-Tagging (nach DB-Commit):**
   - Wird nur ausgeführt, wenn `dry_run=False`, `PAPERLESS_FINANCE_PROCESSED_TAG` nicht leer ist und das Dokument als relevantes Wertpapier-Dokument mit mindestens einem erkannten Eintrag verarbeitet wurde (irrelevante Dokumente wie `Tagesgeld`, `VORMERKUNG` oder Steuermitteilungen werden **nicht** getaggt).
   - Bestehende Tags bleiben vollständig erhalten; schlägt das Tagging fehl, wird nur `logger.warning` geloggt.
   - `paperless_import_log` bleibt weiterhin die primäre Idempotenz-Quelle (auch wenn das Tag in Paperless manuell entfernt wird, erfolgt keine Doppelbuchung).
6. **`dry_run=True`:** Führt das gesamte Parsing, Matching und die Anker-Berechnung durch, liefert das Ergebnis-Summary zurück, schreibt aber weder in die Datenbank noch Tags in Paperless.

### 6.5 Konfiguration, Scheduler & API
- **Config (`core/config.py` + `.env.example`):**
  - `PAPERLESS_FINANCE_MIN_DATE: str = "2026-09-30"` *(unsere Wahl: startet exakt am letzten Quartals-Stichtag `30.09.2026`, vor den manuellen Snapshots vom `09./10.10.2026`, damit alle Oktober-/November-/Dezember-Belege sicher erfasst werden).*
  - `PAPERLESS_FINANCE_PROCESSED_TAG: str = "DepotImportiert"` *(unsere Wahl, passend zum bestehenden Tag `Zaehlerbeleg`; leerer String deaktiviert das Tagging).*
  - `PAPERLESS_SEARCH_MAX_PAGES: int = 20` *(unsere Wahl: Begrenzung pro Suchlauf als Schutz gegen zu große API-Responses).*
- **Scheduler (`core/scheduler.py`):**
  - Neuer täglicher Job `paperless_depot_daily_poll` um **`06:30 Uhr`** *(unsere Wahl: 30 Min. nach `hibiscus_daily_poll` um 06:00 Uhr, damit Consorsbank-Investitionen schon durch sind).*
- **API (`api/routes_finance.py`):**
  - `POST /api/finance/scan-paperless-depot` (optionaler Body: `{"min_date": "YYYY-MM-DD", "dry_run": false}`) → gibt Statistik-Summary (`scanned_docs`, `applied_snapshots`, `applied_deltas`, `added_investments`, `skipped`, `details`) zurück.

### 6.6 Was dem Implementierer überlassen bleibt
- Exakte Regex-Ausdrücke (müssen alle anonymisierten Fixture-Fälle aus Abschnitt 5 sicher abdecken).
- Konkrete Pydantic-Feldnamen des API-Responses (konsistent zu `ScanHibiscusResponse`).
- Reihenfolge der Query-Begriffe bei der Paperless-Suche.
- Optionale kleine CLI-Helferfunktion oder Hinweis in `docs/` für den ersten `--dry-run`-Test auf dem NAS.

---

## 7. Teststrategie (100 % offline)

1. **Parser-Unit-Tests (`tests/test_paperless_depot_parsers.py`):**
   - Anonymisierte Fixtures nach echtem Layout von `6152`, `6126`, `6352` (inkl. Wiederanlage), `6149` (inkl. Multi-Posten-Summierung derselben WKN), `6379` (inkl. Zeilenumbruch-ISIN, Verkauf, Gebühren-/Steuer-Ignorieren), `6375`, `6170` (Punkt-Dezimalzahlen).
   - Negativ-Tests: `VORMERKUNG`, `Tagesgeld`-Kontoauszug, leere/defekte Inhalte.
2. **Paperless-Client-Tests (`tests/test_paperless_service.py`):**
   - Pagination über mehrere Seiten, `get_document`, Verhalten bei HTTP-500 und `httpx.ConnectError` (Zero-Crash).
   - `get_or_create_tag` (vorhandenes Tag gefunden vs. neu angelegt) und `add_tag_to_document` (bestehende Tags erhalten, bereits vorhanden = no-op, Fehler = Zero-Crash).
3. **Service-Integrationstests (`tests/test_paperless_depot_service.py`, SQLite In-Memory):**
   - Erstlauf mit Quartals-Ankern + nachfolgenden Käufen/Verkäufen.
   - Idempotenz bei zweitem identischem Lauf (0 doppelte Bestände, 0 doppelte Invests).
   - Anker-Schutz: Transaktion `<= manual`/`snapshot` verändert den Bestand nicht.
   - Manueller Bestand am selben Tag wird durch Snapshot nicht überschrieben.
   - Rückwirkend eingetroffenes Delta berechnet nachfolgende `paperless_delta`-Stände korrekt neu.
   - Scalable `wkn_invest_datum`: bestehender Eintrag wird geschützt (kein Double-Counting), zwei Käufe am selben Tag im selben Lauf werden aufsummiert.
   - Unbekannte ISIN wird sauber übersprungen und geloggt.
   - Paperless-Tagging: relevantes Wertpapier-Dokument wird getaggt, irrelevantes Dokument wird nicht getaggt, `dry_run=True` taggt nichts und lässt die Datenbank unverändert.
4. **Migration-, Scheduler- & API-Tests:**
   - `test_migrations.py` um `08_paperless_depot_import.sql` erweitern.
   - `test_scheduler.py` um `paperless_depot_daily_poll` erweitern.
   - `test_api_finance.py` um `POST /api/finance/scan-paperless-depot` (normal + `dry_run`) erweitern.
