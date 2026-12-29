import json
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest

from data_recorder.services.paperless_service import (
    PaperlessDocument,
    PaperlessDocumentSummary,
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


@pytest.mark.asyncio
async def test_search_documents_pagination_and_max_pages(tmp_path: Path):
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested_urls.append(url)
        assert request.headers.get("authorization") == "Token test-tok"

        if "page=2" in url:
            return httpx.Response(
                200,
                json={
                    "count": 3,
                    "next": "/api/documents/?query=Abrechnung&created__date__gte=2026-09-30&page=3",
                    "results": [
                        {
                            "id": 2,
                            "title": "Abrechnung 2",
                            "created": None,
                            "tags": [10, "invalid", True],
                        }
                    ],
                },
            )
        if "page=3" in url:
            return httpx.Response(
                200,
                json={
                    "count": 3,
                    "next": None,
                    "results": [
                        {
                            "id": 3,
                            "title": "Abrechnung 3",
                            "created": "2026-10-05T12:30:00Z",
                            "tags": [11],
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "count": 3,
                "next": "http://paperless.nas:8000/api/documents/?query=Abrechnung&created__date__gte=2026-09-30&page=2",
                "results": [
                    {
                        "id": 1,
                        "title": "Abrechnung 1",
                        "created": "2026-10-01T08:15:00+02:00",
                        "tags": [5, 7],
                    }
                ],
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="test-tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=client,
    )

    docs = await service.search_documents(
        query="Abrechnung",
        created_after=date(2026, 9, 30),
    )
    assert len(requested_urls) == 3
    assert "query=Abrechnung" in requested_urls[0]
    assert "created__date__gte=2026-09-30" in requested_urls[0]
    assert len(docs) == 3
    assert all(isinstance(d, PaperlessDocumentSummary) for d in docs)
    assert docs[0].id == 1
    assert docs[0].title == "Abrechnung 1"
    assert docs[0].created == datetime.fromisoformat("2026-10-01T08:15:00+02:00")
    assert docs[0].tags == [5, 7]
    assert docs[1].id == 2
    assert docs[1].created is None
    assert docs[1].tags == [10]
    assert docs[2].id == 3
    assert docs[2].created == datetime.fromisoformat("2026-10-05T12:30:00+00:00")

    # max_pages=2 must stop after exactly 2 requests even when `next` is non-null
    requested_urls.clear()
    docs_limited = await service.search_documents(
        query="Abrechnung",
        created_after=date(2026, 9, 30),
        max_pages=2,
    )
    assert len(requested_urls) == 2
    assert [d.id for d in docs_limited] == [1, 2]

    # Self-referential/repeated `next` URL must stop cleanly without infinite loop
    loop_calls: list[str] = []

    def loop_handler(request: httpx.Request) -> httpx.Response:
        loop_calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "count": 1,
                "next": str(request.url),
                "results": [
                    {
                        "id": 99,
                        "title": "Loop Doc",
                        "created": "2026-10-01",
                        "tags": [],
                    }
                ],
            },
        )

    loop_client = httpx.AsyncClient(transport=httpx.MockTransport(loop_handler))
    loop_service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="test-tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=loop_client,
    )
    loop_docs = await loop_service.search_documents(query="Loop", max_pages=5)
    assert len(loop_calls) == 1
    assert [d.id for d in loop_docs] == [99]


@pytest.mark.asyncio
async def test_search_documents_unconfigured_and_errors_zero_crash(tmp_path: Path):
    unconfigured = PaperlessService(
        api_url="",
        api_token="",
        failed_uploads_dir=tmp_path / "failed",
    )
    assert await unconfigured.search_documents("test") == []

    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    svc_500 = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler_500)),
    )
    assert await svc_500.search_documents("test") == []

    def handler_conn(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    svc_conn = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler_conn)),
    )
    assert await svc_conn.search_documents("test") == []


@pytest.mark.asyncio
async def test_get_document_success_and_errors(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/documents/42/":
            return httpx.Response(
                200,
                json={
                    "id": 42,
                    "title": "Wertpapierabrechnung",
                    "content": "ISIN IE00B4L5Y983 Kauf 10 Stück",
                    "created": "2026-10-12T09:00:00Z",
                    "tags": [3, 8, "bad"],
                },
            )
        if request.url.path == "/api/documents/404/":
            return httpx.Response(404, text="Not found")
        return httpx.Response(500, text="Server error")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=client,
    )

    doc = await service.get_document(42)
    assert isinstance(doc, PaperlessDocument)
    assert doc.id == 42
    assert doc.title == "Wertpapierabrechnung"
    assert doc.content == "ISIN IE00B4L5Y983 Kauf 10 Stück"
    assert doc.created == datetime.fromisoformat("2026-10-12T09:00:00+00:00")
    assert doc.tags == [3, 8]

    assert await service.get_document(404) is None
    assert await service.get_document(500) is None

    def conn_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    svc_conn = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(conn_handler)),
    )
    assert await svc_conn.get_document(42) is None

    unconfigured = PaperlessService(
        api_url="",
        api_token="",
        failed_uploads_dir=tmp_path / "failed",
    )
    assert await unconfigured.get_document(42) is None


@pytest.mark.asyncio
async def test_get_or_create_tag_existing_and_created(tmp_path: Path):
    calls: list[tuple[str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body_text = request.read().decode("utf-8") if request.method == "POST" else None
        calls.append((request.method, str(request.url), body_text))
        if request.method == "GET" and "ExistingTag" in str(request.url):
            return httpx.Response(200, json={"results": [{"id": 15, "name": "ExistingTag"}]})
        if request.method == "GET" and "DepotImportiert" in str(request.url):
            return httpx.Response(200, json={"results": []})
        if request.method == "POST" and request.url.path == "/api/tags/":
            payload = json.loads(body_text or "{}")
            assert payload == {"name": "DepotImportiert"}
            return httpx.Response(201, json={"id": 23, "name": "DepotImportiert"})
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=client,
    )

    tag_id_1 = await service.get_or_create_tag("ExistingTag")
    assert tag_id_1 == 15
    assert len(calls) == 1
    assert calls[0][0] == "GET"
    assert "/api/tags/?name__iexact=ExistingTag" in calls[0][1]

    # Cached: second call must make no HTTP request
    tag_id_1_cached = await service.get_or_create_tag("ExistingTag")
    assert tag_id_1_cached == 15
    assert len(calls) == 1

    # Missing tag must be created via POST /api/tags/
    tag_id_2 = await service.get_or_create_tag("DepotImportiert")
    assert tag_id_2 == 23
    assert len(calls) == 3
    assert calls[1][0] == "GET"
    assert calls[2][0] == "POST"
    assert json.loads(calls[2][2] or "{}") == {"name": "DepotImportiert"}


@pytest.mark.asyncio
async def test_add_tag_to_document_preserves_existing_and_noop(tmp_path: Path):
    patch_calls: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "PATCH"
        patch_calls.append((request.url.path, json.loads(request.read().decode("utf-8"))))
        return httpx.Response(200, json={"id": 42, "tags": [1, 5, 23]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=client,
    )

    # No-op when tag_id already present
    assert await service.add_tag_to_document(42, [5, 1, 23], 23) is True
    assert patch_calls == []

    # Adds new tag preserving and sorting unique existing tags
    assert await service.add_tag_to_document(42, [5, 1, 5], 23) is True
    assert patch_calls == [("/api/documents/42/", {"tags": [1, 5, 23]})]


@pytest.mark.asyncio
async def test_add_tag_to_document_error_zero_crash(tmp_path: Path):
    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Server Error")

    svc_500 = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler_500)),
    )
    assert await svc_500.add_tag_to_document(42, [1], 23) is False

    def handler_conn(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection failed")

    svc_conn = PaperlessService(
        api_url="http://paperless.nas:8000",
        api_token="tok",
        failed_uploads_dir=tmp_path / "failed",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler_conn)),
    )
    assert await svc_conn.add_tag_to_document(42, [1], 23) is False
