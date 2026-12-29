from unittest.mock import AsyncMock, patch

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from data_recorder.core.scheduler import (
    ebus_hourly_poll_job,
    get_scheduler,
    hibiscus_daily_poll_job,
    init_scheduler,
    oil_price_weekly_poll_job,
    paperless_depot_daily_poll_job,
    shutdown_scheduler,
    start_scheduler,
    stock_price_daily_poll_job,
)


def test_init_scheduler_registers_hourly_job():
    """Tests that scheduler initialization registers the ebus hourly job at minute 10."""
    scheduler = init_scheduler()
    assert isinstance(scheduler, AsyncIOScheduler)

    jobs = scheduler.get_jobs()
    job_ids = [j.id for j in jobs]
    assert "ebus_hourly_poll" in job_ids

    ebus_job = scheduler.get_job("ebus_hourly_poll")
    assert ebus_job is not None
    assert isinstance(ebus_job.trigger, CronTrigger)
    # Check trigger fields (minute=10 to capture post-midnight Vaillant counter rollover)
    minute_field = str(ebus_job.trigger.fields[ebus_job.trigger.FIELD_NAMES.index("minute")])
    assert minute_field == "10"


def test_init_scheduler_registers_oil_price_weekly_job():
    """Tests that scheduler initialization registers the oil price weekly job for Monday 08:00."""
    scheduler = init_scheduler()
    jobs = scheduler.get_jobs()
    job_ids = [j.id for j in jobs]
    assert "oil_price_weekly_poll" in job_ids

    oil_job = scheduler.get_job("oil_price_weekly_poll")
    assert oil_job is not None
    assert isinstance(oil_job.trigger, CronTrigger)
    hour_field = str(oil_job.trigger.fields[oil_job.trigger.FIELD_NAMES.index("hour")])
    minute_field = str(oil_job.trigger.fields[oil_job.trigger.FIELD_NAMES.index("minute")])
    day_of_week_field = str(
        oil_job.trigger.fields[oil_job.trigger.FIELD_NAMES.index("day_of_week")]
    )
    assert hour_field == "8"
    assert minute_field == "0"
    assert day_of_week_field in ("mon", "0")


def test_init_scheduler_registers_stock_price_daily_job():
    """Tests that scheduler initialization registers the stock price daily job for Mon-Fri at 22:30."""
    scheduler = init_scheduler()
    jobs = scheduler.get_jobs()
    job_ids = [j.id for j in jobs]
    assert "stock_price_daily_poll" in job_ids

    stock_job = scheduler.get_job("stock_price_daily_poll")
    assert stock_job is not None
    assert isinstance(stock_job.trigger, CronTrigger)
    hour_field = str(stock_job.trigger.fields[stock_job.trigger.FIELD_NAMES.index("hour")])
    minute_field = str(stock_job.trigger.fields[stock_job.trigger.FIELD_NAMES.index("minute")])
    day_of_week_field = str(
        stock_job.trigger.fields[stock_job.trigger.FIELD_NAMES.index("day_of_week")]
    )
    assert hour_field == "22"
    assert minute_field == "30"
    assert day_of_week_field in ("mon-fri", "0-4")


def test_init_scheduler_registers_hibiscus_daily_job():
    """Tests that scheduler initialization registers the Hibiscus daily scanner job for 06:00."""
    scheduler = init_scheduler()
    jobs = scheduler.get_jobs()
    job_ids = [j.id for j in jobs]
    assert "hibiscus_daily_poll" in job_ids

    hibiscus_job = scheduler.get_job("hibiscus_daily_poll")
    assert hibiscus_job is not None
    assert isinstance(hibiscus_job.trigger, CronTrigger)
    hour_field = str(hibiscus_job.trigger.fields[hibiscus_job.trigger.FIELD_NAMES.index("hour")])
    minute_field = str(
        hibiscus_job.trigger.fields[hibiscus_job.trigger.FIELD_NAMES.index("minute")]
    )
    assert hour_field == "6"
    assert minute_field == "0"


def test_init_scheduler_registers_paperless_depot_daily_job():
    """Tests that scheduler initialization registers the Paperless depot daily scanner job for 06:30."""
    scheduler = init_scheduler()
    jobs = scheduler.get_jobs()
    job_ids = [j.id for j in jobs]
    assert "paperless_depot_daily_poll" in job_ids

    depot_job = scheduler.get_job("paperless_depot_daily_poll")
    assert depot_job is not None
    assert isinstance(depot_job.trigger, CronTrigger)
    hour_field = str(depot_job.trigger.fields[depot_job.trigger.FIELD_NAMES.index("hour")])
    minute_field = str(depot_job.trigger.fields[depot_job.trigger.FIELD_NAMES.index("minute")])
    assert hour_field == "6"
    assert minute_field == "30"
    assert depot_job.misfire_grace_time == 3600


@pytest.mark.asyncio
async def test_ebus_hourly_poll_job_calls_service():
    """Tests that ebus_hourly_poll_job calls ebus_service.poll_and_save."""
    with patch(
        "data_recorder.services.ebus_service.EbusService.poll_and_save",
        new_callable=AsyncMock,
    ) as mock_poll:
        mock_poll.return_value = None
        await ebus_hourly_poll_job()
        assert mock_poll.call_count == 1


@pytest.mark.asyncio
async def test_ebus_hourly_poll_job_success_logging():
    """Tests that ebus_hourly_poll_job logs success when record is returned."""
    from unittest.mock import MagicMock

    mock_record = MagicMock()
    mock_record.zeitstempel = "2026-09-27 12:00:00"
    mock_record.cop_aktuell = 3.8
    mock_record.ertrag_gesamt_kwh = 18260.5
    mock_record.strom_gesamt_kwh = 4801.8

    with patch(
        "data_recorder.services.ebus_service.EbusService.poll_and_save",
        new_callable=AsyncMock,
    ) as mock_poll:
        mock_poll.return_value = mock_record
        await ebus_hourly_poll_job()
        assert mock_poll.call_count == 1


@pytest.mark.asyncio
async def test_ebus_hourly_poll_job_zero_crash_on_exception():
    """Tests that any unexpected exception in the job is caught, logged, and does not crash."""
    with patch(
        "data_recorder.services.ebus_service.EbusService.poll_and_save",
        new_callable=AsyncMock,
    ) as mock_poll:
        mock_poll.side_effect = RuntimeError("Fatal connection drop")
        # Should not raise exception
        await ebus_hourly_poll_job()
        assert mock_poll.call_count == 1


@pytest.mark.asyncio
async def test_oil_price_weekly_poll_job_calls_service():
    """Tests that oil_price_weekly_poll_job calls OilPriceService.poll_and_save."""
    with patch(
        "data_recorder.services.oil_price_service.OilPriceService.poll_and_save",
        new_callable=AsyncMock,
    ) as mock_poll:
        mock_poll.return_value = None
        await oil_price_weekly_poll_job()
        assert mock_poll.call_count == 1


@pytest.mark.asyncio
async def test_oil_price_weekly_poll_job_success_logging():
    """Tests that oil_price_weekly_poll_job logs success when record is returned."""
    from decimal import Decimal
    from unittest.mock import MagicMock

    mock_record = MagicMock()
    mock_record.datum = "2026-09-28"
    mock_record.plz = "90579"
    mock_record.menge_liter = 2500
    mock_record.preis_pro_liter = Decimal("1.6562")

    with patch(
        "data_recorder.services.oil_price_service.OilPriceService.poll_and_save",
        new_callable=AsyncMock,
    ) as mock_poll:
        mock_poll.return_value = mock_record
        await oil_price_weekly_poll_job()
        assert mock_poll.call_count == 1


@pytest.mark.asyncio
async def test_oil_price_weekly_poll_job_zero_crash_on_exception():
    """Tests that any unexpected exception in the oil price job is caught and does not crash."""
    with patch(
        "data_recorder.services.oil_price_service.OilPriceService.poll_and_save",
        new_callable=AsyncMock,
    ) as mock_poll:
        mock_poll.side_effect = RuntimeError("Scraper connection failed")
        await oil_price_weekly_poll_job()
        assert mock_poll.call_count == 1


@pytest.mark.asyncio
async def test_stock_price_daily_poll_job_calls_service():
    """Tests that stock_price_daily_poll_job calls StockPriceService.poll_and_save."""
    with patch(
        "data_recorder.services.stock_price_service.StockPriceService.poll_and_save",
        new_callable=AsyncMock,
    ) as mock_poll:
        mock_poll.return_value = []
        await stock_price_daily_poll_job()
        assert mock_poll.call_count == 1


@pytest.mark.asyncio
async def test_stock_price_daily_poll_job_success_logging():
    """Tests that stock_price_daily_poll_job logs success when records are updated."""
    from unittest.mock import MagicMock

    mock_record = MagicMock()
    with patch(
        "data_recorder.services.stock_price_service.StockPriceService.poll_and_save",
        new_callable=AsyncMock,
    ) as mock_poll:
        mock_poll.return_value = [mock_record]
        await stock_price_daily_poll_job()
        assert mock_poll.call_count == 1


@pytest.mark.asyncio
async def test_stock_price_daily_poll_job_zero_crash_on_exception():
    """Tests that any unexpected exception in the stock price job is caught and does not crash."""
    with patch(
        "data_recorder.services.stock_price_service.StockPriceService.poll_and_save",
        new_callable=AsyncMock,
    ) as mock_poll:
        mock_poll.side_effect = RuntimeError("Yahoo Finance network error")
        await stock_price_daily_poll_job()
        assert mock_poll.call_count == 1


@pytest.mark.asyncio
async def test_hibiscus_daily_poll_job_calls_service():
    """Tests that hibiscus_daily_poll_job calls HibiscusService.scan_and_import."""
    from data_recorder.services.hibiscus_service import ScanResult

    with patch(
        "data_recorder.services.hibiscus_service.HibiscusService.scan_and_import"
    ) as mock_scan:
        mock_scan.return_value = ScanResult(scanned_count=5, imported_count=2)
        await hibiscus_daily_poll_job()
        assert mock_scan.call_count == 1


@pytest.mark.asyncio
async def test_hibiscus_daily_poll_job_zero_crash_on_exception():
    """Tests that any unexpected exception in the hibiscus job is caught and does not crash."""
    with patch(
        "data_recorder.services.hibiscus_service.HibiscusService.scan_and_import"
    ) as mock_scan:
        mock_scan.side_effect = RuntimeError("Database unreachable")
        await hibiscus_daily_poll_job()
        assert mock_scan.call_count == 1


@pytest.mark.asyncio
async def test_paperless_depot_daily_poll_job_calls_service():
    """Tests that paperless_depot_daily_poll_job calls PaperlessDepotService.scan_and_import."""
    from data_recorder.services.paperless_depot_service import PaperlessDepotScanResult

    with patch(
        "data_recorder.services.paperless_depot_service.PaperlessDepotService.scan_and_import",
        new_callable=AsyncMock,
    ) as mock_scan:
        mock_scan.return_value = PaperlessDepotScanResult(
            scanned_docs=3,
            relevant_docs=2,
            applied_snapshots=1,
            applied_deltas=1,
            added_investments=1,
            tagged_docs=2,
            skipped_count=0,
        )
        await paperless_depot_daily_poll_job()
        assert mock_scan.call_count == 1


@pytest.mark.asyncio
async def test_paperless_depot_daily_poll_job_zero_crash_on_exception():
    """Tests that any unexpected exception in the paperless depot job is caught and does not crash."""
    with patch(
        "data_recorder.services.paperless_depot_service.PaperlessDepotService.scan_and_import",
        new_callable=AsyncMock,
    ) as mock_scan:
        mock_scan.side_effect = RuntimeError("Paperless API unreachable")
        await paperless_depot_daily_poll_job()
        assert mock_scan.call_count == 1


@pytest.mark.asyncio
async def test_scheduler_lifecycle():
    """Tests start and shutdown of the global scheduler instance."""
    scheduler = init_scheduler()
    assert get_scheduler() is scheduler

    start_scheduler()
    assert scheduler.running

    shutdown_scheduler()
    import asyncio

    await asyncio.sleep(0)
    assert not scheduler.running
