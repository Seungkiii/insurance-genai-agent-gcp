"""BACKEND=local: the GCP service classes over local clients, and the OpenAI-compatible model services."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi import HTTPException

from app.api.chat import get_firestore_service, get_storage_service
from app.core.config import Settings
from app.core.exceptions import ModelServiceError
from app.services.firestore_service import GCPFirestoreService
from app.services.gcp_storage_service import GCPStorageService
from app.services.local_backend import (
    LocalFirestoreClient,
    LocalStorageClient,
    OpenAICompatibleEmbeddingService,
    OpenAICompatibleGenerationService,
)


def test_sessions_keep_their_owner_and_messages_survive_a_restart(tmp_path):
    path = tmp_path / "firestore.json"
    service = GCPFirestoreService(database="local", client=LocalFirestoreClient(path))
    assert service.claim_session("s1", "alice") == "alice"
    assert service.claim_session("s1", "mallory") == "alice"
    service.save_chat_interaction("s1", "질문", "답", [], 10, current_design={"selected_document_ids": ["d1"]})
    service.create_document("d1", "a.pdf", "gs://b/documents/d1/original.pdf")
    service.update_document_status("d1", "indexed", chunk_count=3)

    again = GCPFirestoreService(database="local", client=LocalFirestoreClient(path))
    assert [m["role"] for m in again.get_session_messages("s1")] == ["user", "assistant"]
    assert again.get_session_context("s1")["owner_id"] == "alice"
    assert again.get_document("d1")["status"] == "indexed"
    assert again.get_document("d1")["chunk_count"] == 3
    assert again.update_document_status("missing", "indexed") is None


def test_storage_round_trip_and_no_escape_from_the_bucket(tmp_path):
    storage = GCPStorageService("bucket", client=LocalStorageClient(tmp_path))
    uri = storage.upload_document("d1", "a.pdf", b"%PDF", "application/pdf")
    assert storage.download_bytes(uri) == b"%PDF"
    storage.upload_jsonl("indexes/d1.jsonl", [{"a": 1}, {"b": "두"}])
    assert storage.download_bytes("gs://bucket/indexes/d1.jsonl").decode().splitlines()[1] == '{"b": "두"}'
    with pytest.raises(ValueError):
        storage.download_bytes("gs://bucket/../../etc/passwd")


def test_model_services_speak_the_openai_api():
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        if request.url.path == "/v1/embeddings":
            return httpx.Response(200, json={"data": [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "답변"}}]})

    client = httpx.Client(transport=httpx.MockTransport(answer))
    assert OpenAICompatibleEmbeddingService("http://e/", "emb", client).embed_texts(["a", "b"]) == [[1.0], [2.0]]
    assert OpenAICompatibleGenerationService("http://e", "gen", client).generate_text("p") == "답변"
    assert seen[0] == ("/v1/embeddings", {"model": "emb", "input": ["a", "b"]})
    assert seen[1][1]["messages"] == [{"role": "user", "content": "p"}]


def test_local_backend_needs_its_own_settings_not_gcp_ones(tmp_path):
    partial = Settings(BACKEND="local", LOCAL_DATA_DIR=str(tmp_path), GCS_BUCKET_NAME="b")
    assert partial.missing_required_settings == ["OPENAI_BASE_URL", "EMBEDDING_MODEL_NAME", "GENERATION_MODEL_NAME"]
    with pytest.raises(HTTPException) as raised:
        get_firestore_service(partial)
    assert raised.value.status_code == 503

    full = Settings(BACKEND="local", LOCAL_DATA_DIR=str(tmp_path), GCS_BUCKET_NAME="b", OPENAI_BASE_URL="http://e",
                    EMBEDDING_MODEL_NAME="emb", GENERATION_MODEL_NAME="gen")
    assert full.is_ready
    assert get_firestore_service(full).claim_session("s1", "alice") == "alice"
    assert get_storage_service(full).upload_jsonl("x.jsonl", []) == "gs://b/x.jsonl"


def test_a_model_server_that_fails_is_a_model_service_error():
    down = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(504)))
    with pytest.raises(ModelServiceError):
        OpenAICompatibleGenerationService("http://e", "gen", down).generate_text("p")
    with pytest.raises(ModelServiceError):
        OpenAICompatibleEmbeddingService("http://e", "emb", down).embed_texts(["a"])
