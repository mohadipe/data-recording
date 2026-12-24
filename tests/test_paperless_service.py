import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from data_recorder.services.paperless_service import (
    PaperlessService,
    PaperlessUploadResult,
)


@pytest.mark.asyncio
async def test_upload_document_success(tmp_path: Path):
    captured_requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "content": request.read(),
            }
        )
        if request.method == "GET" and "/api/tags/" in str(request.url):
            return httpx.Response(200, json={"results": [{"id": 17, "name": "Zaehlerbeleg"}]})
        if request.method == "GET" and "/api/document_types/" in str(request.url):
            return httpx.Response(200, json={"results": [{"id": 8, "name": "Zaehlerbeleg"}]})
        return httpx.Response(200, text='"7f098583-059a-4122-bc56-f0fca5c52c6f"')

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)

    service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="my_test_token",
        failed_uploads_dir=tmp_path / "failed_uploads",
        http_client=client,
    )

    created_dt = datetime(2026, 9, 1, 10, 30, 0)
    result = await service.upload_document(
        file_content=b"JPEG_MOCK_DATA",
        filename="strom_zaehler.jpg",
        title="Zaehlerbeleg Strom 2026-09-01",
        created=created_dt,
        tag="Zaehlerbeleg",
        document_type="Zaehlerbeleg",
    )

    assert isinstance(result, PaperlessUploadResult)
    assert result.success is True
    assert result.task_uuid == "7f098583-059a-4122-bc56-f0fca5c52c6f"
    assert result.status_code == 200
    assert result.local_archive_path is None

    post_req = next(r for r in captured_requests if r["method"] == "POST")
    assert post_req["url"] == "http://paperless.nas:8000/api/documents/post_document/"
    assert post_req["headers"]["authorization"] == "Token my_test_token"
    assert b"Zaehlerbeleg Strom 2026-09-01" in post_req["content"]
    assert b"2026-09-01T10:30:00" in post_req["content"]
    # Numeric primary keys must be sent instead of raw strings
    assert b'name="tags"\r\n\r\n17\r\n' in post_req["content"]
    assert b'name="document_type"\r\n\r\n8\r\n' in post_req["content"]
    assert b'name="tags"\r\n\r\nZaehlerbeleg' not in post_req["content"]


@pytest.mark.asyncio
async def test_upload_document_creates_missing_tag_and_doc_type(tmp_path: Path):
    calls: list[tuple[str, str]] = []
    post_body = b""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_body
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json={"results": []})
        if request.url.path == "/api/tags/":
            return httpx.Response(201, json={"id": 42, "name": "NewTag"})
        if request.url.path == "/api/document_types/":
            return httpx.Response(201, json={"id": 9, "name": "NewType"})
        post_body = request.read()
        return httpx.Response(200, text='"uuid-created"')

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed_uploads",
        http_client=client,
    )

    result = await service.upload_document(
        b"DATA", "img.jpg", "Title", tag="NewTag", document_type="NewType"
    )
    assert result.success is True
    assert ("POST", "/api/tags/") in calls
    assert ("POST", "/api/document_types/") in calls
    assert b'name="tags"\r\n\r\n42\r\n' in post_body
    assert b'name="document_type"\r\n\r\n9\r\n' in post_body


@pytest.mark.asyncio
async def test_upload_document_accepts_numeric_ids_without_get(tmp_path: Path):
    get_called = False
    post_body = b""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_called, post_body
        if request.method == "GET":
            get_called = True
        post_body = request.read()
        return httpx.Response(200, text='"uuid-numeric"')

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed_uploads",
        http_client=client,
    )

    result = await service.upload_document(
        b"DATA", "img.jpg", "Title", tag="17", document_type="8"
    )
    assert result.success is True
    assert get_called is False
    assert b'name="tags"\r\n\r\n17\r\n' in post_body
    assert b'name="document_type"\r\n\r\n8\r\n' in post_body


@pytest.mark.asyncio
async def test_retry_failed_uploads_cleans_success_and_keeps_failure_without_duplicates(
    tmp_path: Path,
):
    failed_dir = tmp_path / "failed_uploads"
    failed_dir.mkdir()

    # Receipt 1 (will succeed)
    (failed_dir / "20261101_0001_ok.jpg").write_bytes(b"OK_IMG")
    (failed_dir / "20261101_0001_ok.json").write_text(
        json.dumps(
            {
                "original_filename": "ok.jpg",
                "title": "OK Receipt",
                "created": "2026-11-01T00:00:00",
                "tag": "Zaehlerbeleg",
                "document_type": "Zaehlerbeleg",
            }
        ),
        encoding="utf-8",
    )

    # Receipt 2 (will fail with HTTP 500)
    (failed_dir / "20261101_0002_fail.jpg").write_bytes(b"FAIL_IMG")
    (failed_dir / "20261101_0002_fail.json").write_text(
        json.dumps(
            {
                "original_filename": "fail.jpg",
                "title": "FAIL Receipt",
                "created": "2026-11-01T00:00:00",
                "tag": "Zaehlerbeleg",
                "document_type": "Zaehlerbeleg",
            }
        ),
        encoding="utf-8",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and "/api/tags/" in str(request.url):
            return httpx.Response(200, json={"results": [{"id": 17, "name": "Zaehlerbeleg"}]})
        if request.method == "GET" and "/api/document_types/" in str(request.url):
            return httpx.Response(200, json={"results": [{"id": 8, "name": "Zaehlerbeleg"}]})
        body = request.read()
        if b"OK_IMG" in body:
            return httpx.Response(200, text='"uuid-ok"')
        return httpx.Response(500, text="Server Error")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=failed_dir,
        http_client=client,
    )

    summary = await service.retry_failed_uploads()
    assert summary["total"] == 2
    assert summary["uploaded"] == 1
    assert summary["failed"] == 1

    # Succeeded pair must be removed; failed pair remains without creating duplicates
    assert not (failed_dir / "20261101_0001_ok.jpg").exists()
    assert not (failed_dir / "20261101_0001_ok.json").exists()
    assert (failed_dir / "20261101_0002_fail.jpg").exists()
    assert (failed_dir / "20261101_0002_fail.json").exists()
    assert len(list(failed_dir.glob("*.json"))) == 1


@pytest.mark.asyncio
async def test_upload_document_http_500_fallback(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)

    service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="my_test_token",
        failed_uploads_dir=tmp_path / "failed_uploads",
        http_client=client,
    )

    result = await service.upload_document(
        file_content=b"SAMPLE_IMAGE_BYTES",
        filename="gas_zaehler.jpg",
        title="Zaehlerbeleg Gas 2026-09-01",
    )

    assert result.success is False
    assert result.status_code == 500
    assert "500" in (result.error or "")
    assert result.local_archive_path is not None
    assert result.local_archive_path.exists()
    assert result.local_archive_path.read_bytes() == b"SAMPLE_IMAGE_BYTES"

    # Meta file must also exist alongside
    meta_path = result.local_archive_path.with_suffix(".json")
    assert meta_path.exists()
    meta_data = json.loads(meta_path.read_text())
    assert meta_data["title"] == "Zaehlerbeleg Gas 2026-09-01"
    assert "500" in meta_data["error"]


@pytest.mark.asyncio
async def test_upload_document_connect_error_fallback(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Failed to connect to host 192.168.2.125")

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)

    service = PaperlessService(
        api_url="http://192.168.2.125:8000",
        api_token="my_token",
        failed_uploads_dir=tmp_path / "failed_uploads",
        http_client=client,
    )

    result = await service.upload_document(
        file_content=b"WATER_METER_PIC",
        filename="wasser.jpg",
        title="Zaehlerbeleg Wasser 2026-09-01",
    )

    assert result.success is False
    assert "Failed to connect" in (result.error or "")
    assert result.local_archive_path is not None
    assert result.local_archive_path.exists()
    assert result.local_archive_path.read_bytes() == b"WATER_METER_PIC"


@pytest.mark.asyncio
async def test_upload_document_timeout_fallback(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Server timed out")

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)

    service = PaperlessService(
        api_url="http://192.168.2.125:8000",
        api_token="my_token",
        failed_uploads_dir=tmp_path / "failed_uploads",
        http_client=client,
    )

    result = await service.upload_document(
        file_content=b"TIMEOUT_IMAGE",
        filename="timeout.jpg",
        title="Zaehlerbeleg Timeout",
    )

    assert result.success is False
    assert "timed out" in (result.error or "").lower()
    assert result.local_archive_path is not None
    assert result.local_archive_path.exists()


@pytest.mark.asyncio
async def test_upload_document_unconfigured(tmp_path: Path):
    service = PaperlessService(
        api_url="",
        api_token="",
        failed_uploads_dir=tmp_path / "failed_uploads",
    )

    result = await service.upload_document(
        file_content=b"UNCONFIGURED_IMAGE",
        filename="unconfigured.jpg",
        title="Zaehlerbeleg Unconfigured",
    )

    assert result.success is False
    assert result.error == "Paperless API not configured"
    assert result.local_archive_path is not None
    assert result.local_archive_path.exists()
    assert result.local_archive_path.read_bytes() == b"UNCONFIGURED_IMAGE"


@pytest.mark.asyncio
async def test_archive_unique_filenames(tmp_path: Path):
    service = PaperlessService(
        api_url="",
        api_token="",
        failed_uploads_dir=tmp_path / "failed_uploads",
    )

    res1 = await service.upload_document(b"IMG_1", "duplicate.jpg", "Title 1")
    res2 = await service.upload_document(b"IMG_2", "duplicate.jpg", "Title 2")

    assert res1.local_archive_path is not None
    assert res2.local_archive_path is not None
    assert res1.local_archive_path != res2.local_archive_path
    assert res1.local_archive_path.exists()
    assert res2.local_archive_path.exists()
    assert res1.local_archive_path.read_bytes() == b"IMG_1"
    assert res2.local_archive_path.read_bytes() == b"IMG_2"
