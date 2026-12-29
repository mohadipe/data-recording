from pathlib import Path


def test_migration_file_exists_and_content():
    migration_file = (
        Path(__file__).parent.parent / "database" / "migrations" / "01_init_new_tables.sql"
    )
    assert migration_file.exists(), f"Migration file {migration_file} does not exist"

    content = migration_file.read_text(encoding="utf-8")
    assert len(content) > 0

    # Ensure CREATE TABLE statements are present
    assert "waermepumpe_stundenwert" in content.lower()
    assert "heizoel_preis" in content.lower()
    assert "wkn_ertrag_datum" in content.lower()
    assert "create table if not exists" in content.lower()

    # Ensure ALTER TABLE for etf column extensions are present
    assert "alter table" in content.lower()
    assert "etf" in content.lower()
    assert "isin varchar(12)" in content.lower()
    assert "name varchar(255)" in content.lower()
    assert "ticker_yahoo varchar(50)" in content.lower()
    assert "typ varchar(50)" in content.lower()
    assert "aktiv boolean" in content.lower()


def test_migration_02_hibiscus_import_log_exists_and_content():
    migration_file = (
        Path(__file__).parent.parent / "database" / "migrations" / "02_hibiscus_import_log.sql"
    )
    assert migration_file.exists(), f"Migration file {migration_file} does not exist"

    content = migration_file.read_text(encoding="utf-8")
    assert len(content) > 0
    assert "hibiscus_import_log" in content.lower()
    assert "hibiscus_umsatz_id" in content.lower()
    assert "create table if not exists" in content.lower()
    assert "uq_hibiscus_import_umsatz_id" in content.lower()


def test_migration_03_zaehler_and_messwerte_updates():
    migration_file = (
        Path(__file__).parent.parent / "database" / "migrations" / "03_zaehler_and_messwerte_updates.sql"
    )
    assert migration_file.exists(), f"Migration file {migration_file} does not exist"
    content = migration_file.read_text(encoding="utf-8").lower()
    assert "uq_zaehler_datum_einheit" in content
    assert "1 emh00 0988 6538" in content


def test_migration_04_superset_views_and_view_files():
    migration_file = (
        Path(__file__).parent.parent / "database" / "migrations" / "04_superset_views.sql"
    )
    assert migration_file.exists(), f"Migration file {migration_file} does not exist"
    content = migration_file.read_text(encoding="utf-8").lower()
    assert "view_waermepumpe_monats_cop" in content
    assert "view_waermepumpe_tages_cop" in content
    assert "view_heizkosten_vergleich_oel_vs_wp" in content
    assert "view_portfolio_performance" in content
    assert "view_portfolio_uebersicht_aktuell" in content

    # Check view files directory
    views_dir = Path(__file__).parent.parent / "database" / "views"
    assert views_dir.exists()
    assert (views_dir / "01_view_waermepumpe_monats_cop.sql").exists()
    assert (views_dir / "02_view_waermepumpe_tages_cop.sql").exists()
    assert (views_dir / "03_view_heizkosten_vergleich_oel_vs_wp.sql").exists()
    assert (views_dir / "04_view_portfolio_performance.sql").exists()
    assert (views_dir / "05_view_portfolio_uebersicht_aktuell.sql").exists()

    # Verify hybrid portfolio performance view content
    view_04 = (views_dir / "04_view_portfolio_performance.sql").read_text(encoding="utf-8").lower()
    assert "source_id" in view_04
    assert "wkn_kurs_datum" in view_04
    assert "wkn_bestand_datum" in view_04
    assert "2026-07-16" in view_04
    assert "kurs" in view_04
    assert "anteile" in view_04
    assert "depot" in view_04
    assert "handelsplatz" in view_04

    # Verify portfolio overview view content
    view_05 = (views_dir / "05_view_portfolio_uebersicht_aktuell.sql").read_text(encoding="utf-8").lower()
    assert "aktueller_kurs" in view_05
    assert "aktueller_bestand" in view_05
    assert "wkn_kurs_datum" in view_05
    assert "wkn_bestand_datum" in view_05
    assert "depot" in view_05
    assert "handelsplatz" in view_05

    # Verify migration 04 also contains the updated views
    assert "source_id" in content
    assert "aktueller_kurs" in content
    assert "aktueller_bestand" in content
    assert "depot" in content
    assert "handelsplatz" in content


def test_migration_05_kurs_bestand_exists_and_content():
    migration_file = (
        Path(__file__).parent.parent / "database" / "migrations" / "05_wertpapiere_kurs_bestand.sql"
    )
    assert migration_file.exists(), f"Migration file {migration_file} does not exist"

    content = migration_file.read_text(encoding="utf-8").lower()
    assert len(content) > 0

    # Ensure tables are created
    assert "create table if not exists wertpapiere.wkn_kurs_datum" in content
    assert "create table if not exists wertpapiere.wkn_bestand_datum" in content

    # Check key columns and types
    assert "kurs decimal(10, 4)" in content
    assert "anteile decimal(12, 4)" in content
    assert "fk_wkn_kurs_etf" in content
    assert "fk_wkn_bestand_etf" in content
    assert "uq_wkn_kurs_wkn_datum" in content
    assert "uq_wkn_bestand_wkn_datum" in content

    # Check data migration and cleanup statements
    assert "insert ignore into wertpapiere.wkn_kurs_datum" in content
    assert "delete from wertpapiere.wkn_wert_datum" in content
    assert "2026-09-25" in content


def test_migration_06_etf_master_data_isins():
    migration_file = (
        Path(__file__).parent.parent / "database" / "migrations" / "06_etf_master_data_isins.sql"
    )
    assert migration_file.exists(), f"Migration file {migration_file} does not exist"

    content = migration_file.read_text(encoding="utf-8").lower()
    assert len(content) > 0
    assert "update wertpapiere.etf" in content
    assert "ie00b8gkdb10" in content
    assert "ie00b4l5y983" in content
    assert "ie00bj5jny98" in content
    assert "a0rpwh" in content
    assert "a113ff" in content


def test_migration_07_wertpapiere_depot_handelsplatz():
    migration_file = (
        Path(__file__).parent.parent / "database" / "migrations" / "07_wertpapiere_depot_handelsplatz.sql"
    )
    assert migration_file.exists(), f"Migration file {migration_file} does not exist"

    content = migration_file.read_text(encoding="utf-8").lower()
    assert len(content) > 0
    assert "alter table wertpapiere.etf" in content
    assert "depot varchar(50)" in content
    assert "handelsplatz varchar(50)" in content
    assert "cortal_consors" in content
    assert "tradegate" in content
    assert "idx_etf_depot" in content


def test_migration_08_paperless_depot_import():
    migration_file = (
        Path(__file__).parent.parent / "database" / "migrations" / "08_paperless_depot_import.sql"
    )
    assert migration_file.exists(), f"Migration file {migration_file} does not exist"

    content = migration_file.read_text(encoding="utf-8").lower()
    assert len(content) > 0
    assert "use wertpapiere" in content
    assert "alter table wertpapiere.wkn_bestand_datum" in content
    assert "decimal(14, 6)" in content
    assert "add column quelle varchar(30) not null default 'manual'" in content
    assert "create table if not exists wertpapiere.paperless_import_log" in content
    assert "uq_paperless_import_doc_entry" in content
    assert "delta_anteile" in content
    assert "bestand_anteile" in content
    assert "invest_betrag" in content
    assert "foreign key (wkn_id)" in content

