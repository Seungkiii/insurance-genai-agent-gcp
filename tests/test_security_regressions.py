"""Regression tests for the 2026-11-01 security audit findings."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api import documents
from app.api.chat import get_firestore_service as get_chat_firestore_service
from app.api.documents import get_embedder, get_firestore_service, get_storage_service
from app.main import create_app
from app.mcp_server.tools.base import BaseTool
from app.schemas.chat_schema import ChatRequest
from tests.test_documents import FakeFirestoreService


class FakeStorageService:
    """Storage fake that serves whatever bytes were uploaded."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def upload_document(self, document_id: str, file_name: str, content: bytes, content_type: str) -> str:
        uri = f"gs://sample-bucket/documents/{document_id}/original.pdf"
        self.blobs[uri] = content
        return uri

    def download_bytes(self, gcs_uri: str) -> bytes:
        return self.blobs.get(gcs_uri, b"")


def create_client() -> tuple[TestClient, FakeFirestoreService, FakeStorageService]:
    app = create_app()
    firestore_service, storage_service = FakeFirestoreService(), FakeStorageService()
    app.dependency_overrides[get_storage_service] = lambda: storage_service
    app.dependency_overrides[get_firestore_service] = lambda: firestore_service
    app.dependency_overrides[get_chat_firestore_service] = lambda: firestore_service
    app.dependency_overrides[get_embedder] = lambda: None
    return TestClient(app, raise_server_exceptions=False), firestore_service, storage_service


@pytest.mark.parametrize("file_name", ["../../escape.pdf", "..\\..\\escape.pdf", "/tmp/outside/escape.pdf"])
def test_upload_stores_basename_only(file_name: str) -> None:
    client, firestore_service, _ = create_client()

    response = client.post("/api/v1/documents/upload", files={"file": (file_name, b"%PDF-1.4", "application/pdf")})

    assert response.status_code == 200
    assert response.json()["file_name"] == "escape.pdf"
    assert all(r["file_name"] == "escape.pdf" for r in firestore_service.records.values())


@pytest.mark.parametrize("file_name", ["../../escape.pdf", "/tmp/outside/escape.pdf", "..", ""])
def test_index_writes_inside_its_temp_dir_even_for_legacy_records(file_name: str, monkeypatch) -> None:
    client, firestore_service, storage_service = create_client()
    firestore_service.create_document("doc-1", file_name, "gs://sample-bucket/documents/doc-1/original.pdf")
    storage_service.blobs["gs://sample-bucket/documents/doc-1/original.pdf"] = b"%PDF-1.4"
    written: list[Path] = []

    class CapturingParser:
        def parse(self, path: str, document_id: str):
            written.append(Path(path).resolve())
            raise RuntimeError("stop after the write")

    monkeypatch.setattr(documents, "PDFDocumentParser", CapturingParser)

    client.post("/api/v1/documents/doc-1/index")

    temp_root = Path(tempfile.gettempdir()).resolve()
    assert len(written) == 1
    assert written[0].parent.parent == temp_root  # <tmp>/<request temp dir>/<file>, never <tmp>/<file> or elsewhere
    assert written[0].suffix == ".pdf"


def test_index_failure_does_not_expose_exception_text() -> None:
    client, firestore_service, storage_service = create_client()
    firestore_service.create_document("doc-2", "broken.pdf", "gs://sample-bucket/documents/doc-2/original.pdf")
    storage_service.blobs["gs://sample-bucket/documents/doc-2/original.pdf"] = b"not a pdf at all"

    assert client.post("/api/v1/documents/doc-2/index").status_code == 500

    error_message = client.get("/api/v1/documents/doc-2").json()["error_message"]
    assert error_message == "indexing_failed"


@pytest.mark.parametrize("session_id", ["victim/messages/x", "a b", "x" * 129])
def test_chat_rejects_malformed_session_ids(session_id: str) -> None:
    with pytest.raises(ValidationError):
        ChatRequest(question="보장 내용은?", session_id=session_id)

    assert ChatRequest(question="보장 내용은?", session_id="demo-session-0123abcd").session_id


def test_session_routes_reject_malformed_session_ids() -> None:
    client, _, _ = create_client()

    assert client.get("/api/v1/sessions/a.b/messages").status_code == 422
    assert client.put("/api/v1/sessions/a.b/documents", json={"selected_document_ids": []}).status_code == 422


def test_tool_errors_hide_unexpected_exception_text() -> None:
    class Leaky(BaseTool):
        name = "leaky"
        description = "raises an unexpected error"

        def execute(self, payload, trace_summary):
            raise OSError("/srv/secret/path is not readable")

    result = Leaky().run({})

    assert result["status"] == "error"
    assert "/srv/secret" not in result["error"]


def test_demo_session_ids_are_not_timestamps() -> None:
    demo_js = (Path(__file__).resolve().parents[1] / "app/static/demo.js").read_text(encoding="utf-8")

    assert "crypto.getRandomValues" in demo_js
    assert "demo-session-${Date.now()}" not in demo_js
