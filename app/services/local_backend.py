"""Local stand-ins for the GCP services (BACKEND=local): no cloud account needed.

Firestore and Cloud Storage keep the app's own service classes (GCPFirestoreService, GCPStorageService) and swap
only their client, so the stored shape and the session-ownership rules are the same code as on GCP.
Embeddings and generation go to an OpenAI-compatible endpoint (llama.cpp, Ollama, a gateway).
"""

from __future__ import annotations

import json
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from google.api_core.exceptions import AlreadyExists, NotFound

from app.core.exceptions import ModelServiceError


class _Snapshot:
    def __init__(self, data: dict[str, Any] | None) -> None:
        self.exists = data is not None
        self._data = data

    def to_dict(self) -> dict[str, Any] | None:
        return dict(self._data) if self._data is not None else None


class _Document:
    def __init__(self, client: LocalFirestoreClient, path: str) -> None:
        self._client, self._path = client, path

    def get(self) -> _Snapshot:
        return _Snapshot(self._client._docs.get(self._path))

    def set(self, payload: dict[str, Any], merge: bool = False) -> None:
        with self._client._lock:
            base = self._client._docs.get(self._path, {}) if merge else {}
            self._client._docs[self._path] = {**base, **payload}
            self._client._save()

    def create(self, payload: dict[str, Any]) -> None:
        with self._client._lock:
            if self._path in self._client._docs:
                raise AlreadyExists(self._path)
            self._client._docs[self._path] = dict(payload)
            self._client._save()

    def update(self, payload: dict[str, Any]) -> None:
        with self._client._lock:
            if self._path not in self._client._docs:
                raise NotFound(self._path)
            self._client._docs[self._path].update(payload)
            self._client._save()

    def collection(self, name: str) -> _Collection:
        return _Collection(self._client, f"{self._path}/{name}")


class _Collection:
    def __init__(self, client: LocalFirestoreClient, path: str, order: str | None = None) -> None:
        self._client, self._path, self._order = client, path, order

    def document(self, document_id: str | None = None) -> _Document:
        return _Document(self._client, f"{self._path}/{document_id or uuid4().hex}")

    def order_by(self, field: str) -> _Collection:
        return _Collection(self._client, self._path, field)

    def stream(self) -> list[_Snapshot]:
        prefix = self._path + "/"
        rows = [d for p, d in self._client._docs.items() if p.startswith(prefix) and "/" not in p[len(prefix):]]
        if self._order:
            rows.sort(key=lambda d: str(d.get(self._order, "")))
        return [_Snapshot(d) for d in rows]


class LocalFirestoreClient:
    """The part of google.cloud.firestore.Client the app uses, kept in one JSON file."""

    # shortcut: one file per process; replicas don't share it, so run one replica (or move to Postgres) before scaling
    def __init__(self, path: Path) -> None:
        self._file = path
        self._lock = threading.RLock()
        self._docs: dict[str, dict[str, Any]] = json.loads(path.read_text()) if path.exists() else {}

    def collection(self, name: str) -> _Collection:
        return _Collection(self, name)

    def _save(self) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._docs, ensure_ascii=False))
        tmp.replace(self._file)  # a crash mid-write leaves the previous file whole


class _Blob:
    def __init__(self, root: Path, name: str) -> None:
        path = (root / name).resolve()
        if not path.is_relative_to(root.resolve()):  # names come from stored URIs: never leave the bucket folder
            raise ValueError(f"blob outside the bucket: {name}")
        self._path = path

    def upload_from_string(self, data: str | bytes, content_type: str | None = None) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_bytes(data.encode() if isinstance(data, str) else data)

    def download_as_bytes(self) -> bytes:
        if not self._path.exists():
            raise NotFound(str(self._path))
        return self._path.read_bytes()


class _Bucket:
    def __init__(self, root: Path) -> None:
        self._root = root

    def blob(self, name: str) -> _Blob:
        return _Blob(self._root, name)


class LocalStorageClient:
    """The part of google.cloud.storage.Client the app uses: gs://<bucket>/<name> is <root>/<bucket>/<name>."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def bucket(self, name: str) -> _Bucket:
        return _Bucket(self._root / name)


@lru_cache(maxsize=None)
def firestore_client(data_dir: str) -> LocalFirestoreClient:
    """One client per process, so every request sees the same records."""
    return LocalFirestoreClient(Path(data_dir) / "firestore.json")


def storage_client(data_dir: str) -> LocalStorageClient:
    return LocalStorageClient(Path(data_dir) / "storage")


class OpenAICompatibleEmbeddingService:
    """Embedder over /v1/embeddings."""

    def __init__(self, base_url: str, model: str, client: httpx.Client | None = None) -> None:
        self.base_url, self.model = base_url.rstrip("/"), model
        self._client = client or httpx.Client(timeout=120)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        try:
            response = self._client.post(f"{self.base_url}/v1/embeddings", json={"model": self.model, "input": texts})
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelServiceError(f"embeddings at {self.base_url}: {exc}") from exc
        rows = sorted(response.json()["data"], key=lambda row: row["index"])
        return [row["embedding"] for row in rows]


class OpenAICompatibleGenerationService:
    """generate_text over /v1/chat/completions, in place of VertexAIGenerationService."""

    def __init__(self, base_url: str, model: str, client: httpx.Client | None = None) -> None:
        self.base_url, self.model = base_url.rstrip("/"), model
        self._client = client or httpx.Client(timeout=300)

    def generate_text(self, prompt: str) -> str:
        try:
            response = self._client.post(
                f"{self.base_url}/v1/chat/completions",
                json={"model": self.model, "messages": [{"role": "user", "content": prompt}]},
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelServiceError(f"generation at {self.base_url}: {exc}") from exc
        return response.json()["choices"][0]["message"]["content"]
