"""Asynchronous Paperless-ngx REST client for meter reading receipt uploads.

Integrates with Paperless-ngx `POST /api/documents/post_document/` and implements
a resilient zero-crash fallback by storing receipts locally in `data/failed_uploads/`
when Paperless is offline or misconfigured.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import urllib.parse
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx

from data_recorder.core.config import get_settings

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".pdf")


@dataclass
class PaperlessUploadResult:
    """Outcome of a document upload attempt to Paperless-ngx."""

    success: bool
    task_uuid: str | None = None
    document_id: int | None = None
    error: str | None = None
    local_archive_path: Path | None = None
    status_code: int | None = None


@dataclass
class PaperlessDocumentSummary:
    """Lightweight document metadata returned by Paperless-ngx search."""

    id: int
    title: str
    created: datetime | None
    tags: list[int]


@dataclass
class PaperlessDocument:
    """Full document record returned by Paperless-ngx detail endpoint."""

    id: int
    title: str
    content: str
    created: datetime | None
    tags: list[int]


def _parse_paperless_datetime(raw: Any) -> datetime | None:
    """Parses an ISO datetime/date string from Paperless-ngx into a datetime."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    try:
        return datetime.fromisoformat(cleaned)
    except ValueError:
        return None


def _parse_tag_ids(raw: Any) -> list[int]:
    """Extracts integer tag primary keys from a Paperless-ngx tag list."""
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, int) and not isinstance(item, bool)]


class PaperlessService:
    """Asynchronous client for uploading meter reading documents to Paperless-ngx."""

    def __init__(
        self,
        api_url: str | None = None,
        api_token: str | None = None,
        failed_uploads_dir: str | Path | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        settings = get_settings()
        raw_url = api_url if api_url is not None else settings.PAPERLESS_API_URL
        self.api_url = raw_url.rstrip("/") if raw_url else ""
        self.api_token = api_token if api_token is not None else settings.PAPERLESS_API_TOKEN
        self.failed_uploads_dir = Path(
            failed_uploads_dir if failed_uploads_dir is not None else settings.FAILED_UPLOADS_DIR
        )
        self.default_tag = settings.PAPERLESS_TAG
        self.default_document_type = settings.PAPERLESS_DOCUMENT_TYPE
        self.default_search_max_pages = settings.PAPERLESS_SEARCH_MAX_PAGES
        self._client = http_client
        self._tag_id_cache: dict[str, int] = {}
        self._doc_type_id_cache: dict[str, int] = {}

    def _auth_headers(self) -> dict[str, str]:
        """Builds authorization headers for Paperless-ngx API requests."""
        return {"Authorization": f"Token {self.api_token}"}

    def _is_configured(self) -> bool:
        """Returns True if both API URL and API token are configured."""
        return bool(self.api_url and self.api_token)

    async def _resolve_entity_id(
        self,
        client: httpx.AsyncClient,
        endpoint: str,
        name_or_id: str,
        headers: dict[str, str],
        cache: dict[str, int],
    ) -> int | None:
        """Resolves a Paperless tag or document_type name to its numeric primary key.

        Accepts numeric IDs directly. Otherwise performs a case-insensitive GET lookup
        and falls back to creating the entity via POST if no match exists. Returns None
        if resolution fails so raw strings are never sent to `post_document`.
        """
        clean_name = str(name_or_id).strip()
        if not clean_name:
            return None

        if clean_name.isdigit():
            return int(clean_name)

        cache_key = clean_name.lower()
        if cache_key in cache:
            return cache[cache_key]

        base_url = f"{self.api_url}/api/{endpoint}/"
        lookup_url = f"{base_url}?name__iexact={urllib.parse.quote(clean_name)}"

        try:
            resp = await client.get(lookup_url, headers=headers, timeout=15.0)
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("results", []) if isinstance(data, dict) else []
                if isinstance(results, list) and results:
                    match = next(
                        (
                            item
                            for item in results
                            if isinstance(item, dict)
                            and str(item.get("name", "")).strip().lower() == cache_key
                            and isinstance(item.get("id"), int)
                        ),
                        None,
                    )
                    if match is None:
                        match = next(
                            (
                                item
                                for item in results
                                if isinstance(item, dict) and isinstance(item.get("id"), int)
                            ),
                            None,
                        )
                    if match is not None:
                        entity_id = int(match["id"])
                        cache[cache_key] = entity_id
                        return entity_id

                # No matching entity found — attempt to create it
                create_resp = await client.post(
                    base_url,
                    json={"name": clean_name},
                    headers=headers,
                    timeout=15.0,
                )
                if create_resp.status_code in (200, 201):
                    created = create_resp.json()
                    if isinstance(created, dict) and isinstance(created.get("id"), int):
                        entity_id = int(created["id"])
                        cache[cache_key] = entity_id
                        return entity_id
                logger.warning(
                    "Could not create Paperless %s '%s': HTTP %s %s",
                    endpoint,
                    clean_name,
                    create_resp.status_code,
                    create_resp.text[:200],
                )
            else:
                logger.warning(
                    "Could not look up Paperless %s '%s': HTTP %s %s",
                    endpoint,
                    clean_name,
                    resp.status_code,
                    resp.text[:200],
                )
        except Exception as exc:
            logger.warning(
                "Error resolving Paperless %s '%s': %s",
                endpoint,
                clean_name,
                exc,
            )

        return None

    async def upload_document(
        self,
        file_content: bytes,
        filename: str,
        title: str,
        created: datetime | None = None,
        tag: str | None = None,
        document_type: str | None = None,
        mime_type: str = "image/jpeg",
        *,
        archive_on_failure: bool = True,
    ) -> PaperlessUploadResult:
        """Uploads a receipt image to Paperless-ngx with metadata.

        If Paperless is unreachable, returns an error or is unconfigured, the file
        is safely preserved in the local failed_uploads archive so that no data is lost
        (unless `archive_on_failure=False`, used when retrying already archived files).
        """
        selected_tag = tag if tag is not None else self.default_tag
        selected_doc_type = (
            document_type if document_type is not None else self.default_document_type
        )
        metadata: dict[str, Any] = {
            "title": title,
            "created": created.isoformat() if created else None,
            "tag": selected_tag,
            "document_type": selected_doc_type,
        }

        if not self.api_url or not self.api_token:
            logger.warning("Paperless API URL or token not configured. Archiving receipt locally.")
            metadata["error"] = "Paperless API not configured"
            archive_path = (
                await self._archive_locally(file_content, filename, metadata)
                if archive_on_failure
                else None
            )
            return PaperlessUploadResult(
                success=False,
                error="Paperless API not configured",
                local_archive_path=archive_path,
            )

        url = f"{self.api_url}/api/documents/post_document/"
        headers = {
            "Authorization": f"Token {self.api_token}",
        }

        form_data: dict[str, Any] = {
            "title": title,
        }
        if created:
            form_data["created"] = created.isoformat()

        files = {
            "document": (filename, file_content, mime_type),
        }

        try:
            async def _send(client: httpx.AsyncClient) -> httpx.Response:
                if selected_tag:
                    tag_id = await self._resolve_entity_id(
                        client, "tags", selected_tag, headers, self._tag_id_cache
                    )
                    if tag_id is not None:
                        form_data["tags"] = str(tag_id)
                if selected_doc_type:
                    doc_type_id = await self._resolve_entity_id(
                        client,
                        "document_types",
                        selected_doc_type,
                        headers,
                        self._doc_type_id_cache,
                    )
                    if doc_type_id is not None:
                        form_data["document_type"] = str(doc_type_id)

                return await client.post(
                    url, data=form_data, files=files, headers=headers, timeout=30.0
                )

            if self._client is not None:
                response = await _send(self._client)
            else:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    response = await _send(client)

            if response.status_code in (200, 201, 202):
                try:
                    resp_json = response.json()
                    task_uuid = resp_json if isinstance(resp_json, str) else resp_json.get("task_id")
                except Exception:
                    task_uuid = response.text.strip().strip('"')

                logger.info(
                    "Successfully uploaded document '%s' to Paperless-ngx (Task UUID: %s)",
                    title,
                    task_uuid,
                )
                return PaperlessUploadResult(
                    success=True,
                    task_uuid=task_uuid,
                    status_code=response.status_code,
                )
            else:
                error_msg = f"HTTP {response.status_code}: {response.text}"
                logger.warning(
                    "Paperless upload failed for '%s' with %s.",
                    title,
                    error_msg,
                )
                metadata["error"] = error_msg
                archive_path = (
                    await self._archive_locally(file_content, filename, metadata)
                    if archive_on_failure
                    else None
                )
                return PaperlessUploadResult(
                    success=False,
                    status_code=response.status_code,
                    error=error_msg,
                    local_archive_path=archive_path,
                )

        except (httpx.RequestError, Exception) as exc:
            error_msg = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "Paperless upload encountered connection/request error: %s.",
                error_msg,
            )
            metadata["error"] = error_msg
            archive_path = (
                await self._archive_locally(file_content, filename, metadata)
                if archive_on_failure
                else None
            )
            return PaperlessUploadResult(
                success=False,
                error=error_msg,
                local_archive_path=archive_path,
            )

    def _find_archived_file(self, meta_path: Path, meta: dict[str, Any]) -> Path | None:
        """Finds the receipt file corresponding to an archived JSON metadata sidecar."""
        orig_name = str(meta.get("original_filename") or "")
        if orig_name:
            orig_suffix = Path(orig_name).suffix
            if orig_suffix:
                candidate = meta_path.with_suffix(orig_suffix)
                if candidate.exists():
                    return candidate

        for ext in IMAGE_EXTENSIONS:
            for variant in (ext, ext.upper()):
                candidate = meta_path.with_suffix(variant)
                if candidate.exists():
                    return candidate
        return None

    async def retry_failed_uploads(self) -> dict[str, Any]:
        """Retries all archived receipts in `failed_uploads_dir`.

        Removes both the receipt file and its `.json` metadata sidecar on success.
        Never creates duplicate archive entries on failure.
        """
        summary: dict[str, Any] = {
            "total": 0,
            "uploaded": 0,
            "failed": 0,
            "results": [],
        }
        if not self.failed_uploads_dir.exists():
            return summary

        for meta_path in sorted(self.failed_uploads_dir.glob("*.json")):
            summary["total"] += 1
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception as exc:
                summary["failed"] += 1
                summary["results"].append(
                    {"meta": meta_path.name, "success": False, "error": f"Invalid JSON: {exc}"}
                )
                continue

            receipt_path = self._find_archived_file(meta_path, meta)
            if receipt_path is None:
                summary["failed"] += 1
                summary["results"].append(
                    {"meta": meta_path.name, "success": False, "error": "Receipt file not found"}
                )
                continue

            created_dt: datetime | None = None
            raw_created = meta.get("created")
            if isinstance(raw_created, str) and raw_created.strip():
                try:
                    created_dt = datetime.fromisoformat(raw_created.strip())
                except ValueError:
                    created_dt = None

            filename = str(meta.get("original_filename") or receipt_path.name)
            title = str(meta.get("title") or receipt_path.stem)
            mime_type, _ = mimetypes.guess_type(filename)
            if not mime_type:
                mime_type = "image/jpeg"

            result = await self.upload_document(
                file_content=receipt_path.read_bytes(),
                filename=filename,
                title=title,
                created=created_dt,
                tag=meta.get("tag"),
                document_type=meta.get("document_type"),
                mime_type=mime_type,
                archive_on_failure=False,
            )

            if result.success:
                try:
                    receipt_path.unlink(missing_ok=True)
                    meta_path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not delete archived pair %s: %s", meta_path.name, exc)
                summary["uploaded"] += 1
            else:
                summary["failed"] += 1

            summary["results"].append(
                {
                    "meta": meta_path.name,
                    "title": title,
                    "success": result.success,
                    "task_uuid": result.task_uuid,
                    "error": result.error,
                }
            )

        return summary

    async def _archive_locally(
        self,
        file_content: bytes,
        filename: str,
        metadata: dict[str, Any] | None = None,
    ) -> Path:
        """Saves un-uploaded receipt files locally to ensure zero data loss."""
        self.failed_uploads_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_filename = Path(filename).name
        target_filename = f"{timestamp}_{safe_filename}"
        target_path = self.failed_uploads_dir / target_filename

        target_path.write_bytes(file_content)

        if metadata:
            meta_path = target_path.with_suffix(".json")
            meta_payload = {
                "original_filename": filename,
                "archived_at": datetime.now().isoformat(),
                **metadata,
            }
            meta_path.write_text(
                json.dumps(meta_payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )

        logger.info("Meter reading receipt archived locally to %s", target_path)
        return target_path

    async def search_documents(
        self,
        query: str,
        created_after: date | None = None,
        max_pages: int | None = None,
    ) -> list[PaperlessDocumentSummary]:
        """Searches Paperless-ngx documents with pagination and loop protection.

        Returns an empty list if unconfigured or on network/HTTP/JSON errors.
        """
        if not self._is_configured():
            logger.warning("Paperless API URL or token not configured; search skipped.")
            return []

        effective_max_pages = (
            max_pages if max_pages is not None else self.default_search_max_pages
        )
        if effective_max_pages <= 0:
            return []

        params: dict[str, str] = {"query": query}
        if created_after is not None:
            params["created__date__gte"] = created_after.isoformat()

        headers = self._auth_headers()
        next_url: str | None = f"{self.api_url}/api/documents/?{urllib.parse.urlencode(params)}"
        seen_urls: set[str] = set()
        pages_fetched = 0
        summaries: list[PaperlessDocumentSummary] = []

        async def _fetch_all(client: httpx.AsyncClient) -> None:
            nonlocal next_url, pages_fetched
            while next_url and pages_fetched < effective_max_pages:
                if next_url in seen_urls:
                    break
                seen_urls.add(next_url)
                pages_fetched += 1

                response = await client.get(next_url, headers=headers, timeout=30.0)
                if response.status_code != 200:
                    logger.warning(
                        "Paperless search failed for query '%s' (page %d): HTTP %s %s",
                        query,
                        pages_fetched,
                        response.status_code,
                        response.text[:200],
                    )
                    break

                data = response.json()
                if not isinstance(data, dict):
                    logger.warning(
                        "Unexpected Paperless search JSON payload type: %s",
                        type(data).__name__,
                    )
                    break

                results = data.get("results")
                if not isinstance(results, list):
                    logger.warning(
                        "Unexpected Paperless search 'results' field type: %s",
                        type(results).__name__,
                    )
                    break

                for item in results:
                    if not isinstance(item, dict):
                        continue
                    doc_id = item.get("id")
                    if not isinstance(doc_id, int) or isinstance(doc_id, bool):
                        continue
                    summaries.append(
                        PaperlessDocumentSummary(
                            id=doc_id,
                            title=str(item.get("title") or ""),
                            created=_parse_paperless_datetime(item.get("created")),
                            tags=_parse_tag_ids(item.get("tags")),
                        )
                    )

                raw_next = data.get("next")
                if isinstance(raw_next, str) and raw_next.strip():
                    resolved_next = urllib.parse.urljoin(f"{self.api_url}/", raw_next.strip())
                    next_url = None if resolved_next in seen_urls else resolved_next
                else:
                    next_url = None

        try:
            if self._client is not None:
                await _fetch_all(self._client)
            else:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    await _fetch_all(client)
        except (httpx.RequestError, Exception) as exc:
            logger.warning(
                "Error searching Paperless documents for query '%s': %s",
                query,
                exc,
            )

        return summaries

    async def get_document(self, doc_id: int) -> PaperlessDocument | None:
        """Fetches full metadata and OCR content for a single Paperless-ngx document."""
        if not self._is_configured():
            logger.warning("Paperless API URL or token not configured; get_document skipped.")
            return None

        url = f"{self.api_url}/api/documents/{doc_id}/"
        headers = self._auth_headers()

        try:
            if self._client is not None:
                response = await self._client.get(url, headers=headers, timeout=15.0)
            else:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    response = await client.get(url, headers=headers, timeout=15.0)

            if response.status_code != 200:
                logger.warning(
                    "Paperless get_document(%d) failed: HTTP %s %s",
                    doc_id,
                    response.status_code,
                    response.text[:200],
                )
                return None

            data = response.json()
            if not isinstance(data, dict):
                logger.warning(
                    "Unexpected Paperless document JSON payload for id %d: %s",
                    doc_id,
                    type(data).__name__,
                )
                return None

            raw_id = data.get("id")
            if not isinstance(raw_id, int) or isinstance(raw_id, bool):
                logger.warning(
                    "Paperless document payload for id %d missing valid integer 'id'.",
                    doc_id,
                )
                return None

            return PaperlessDocument(
                id=raw_id,
                title=str(data.get("title") or ""),
                content=str(data.get("content") or ""),
                created=_parse_paperless_datetime(data.get("created")),
                tags=_parse_tag_ids(data.get("tags")),
            )
        except (httpx.RequestError, Exception) as exc:
            logger.warning("Error fetching Paperless document %d: %s", doc_id, exc)
            return None

    async def get_or_create_tag(self, name: str) -> int | None:
        """Resolves a tag name to its Paperless-ngx primary key, creating it if missing."""
        if not self._is_configured():
            logger.warning("Paperless API URL or token not configured; get_or_create_tag skipped.")
            return None

        headers = self._auth_headers()
        if self._client is not None:
            return await self._resolve_entity_id(
                self._client, "tags", name, headers, self._tag_id_cache
            )

        async with httpx.AsyncClient(timeout=15.0) as client:
            return await self._resolve_entity_id(
                client, "tags", name, headers, self._tag_id_cache
            )

    async def add_tag_to_document(
        self,
        doc_id: int,
        existing_tags: list[int],
        tag_id: int,
    ) -> bool:
        """Adds `tag_id` to a document while preserving all existing tags.

        Returns True without issuing an HTTP request when `tag_id` is already present.
        Returns False on errors without raising.
        """
        if tag_id in existing_tags:
            return True

        if not self._is_configured():
            logger.warning(
                "Paperless API URL or token not configured; add_tag_to_document skipped."
            )
            return False

        url = f"{self.api_url}/api/documents/{doc_id}/"
        headers = self._auth_headers()
        payload = {"tags": sorted(set(existing_tags) | {tag_id})}

        try:
            if self._client is not None:
                response = await self._client.patch(url, json=payload, headers=headers, timeout=15.0)
            else:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    response = await client.patch(url, json=payload, headers=headers, timeout=15.0)

            if 200 <= response.status_code < 300:
                return True

            logger.warning(
                "Paperless add_tag_to_document(%d, %d) failed: HTTP %s %s",
                doc_id,
                tag_id,
                response.status_code,
                response.text[:200],
            )
            return False
        except (httpx.RequestError, Exception) as exc:
            logger.warning(
                "Error adding tag %d to Paperless document %d: %s",
                tag_id,
                doc_id,
                exc,
            )
            return False
