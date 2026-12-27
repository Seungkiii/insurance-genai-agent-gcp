"""Document upload and metadata routers."""

from __future__ import annotations

import logging
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from uuid import uuid4
from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.api.chat import require_local_settings
from app.core.config import Settings, get_settings
from app.core.security import require_role
from app.rag.chunker import chunk_document
from app.rag.embedder import DummyEmbedder, Embedder, VertexAIEmbedder
from app.rag.index_store import IndexStore
from app.rag.metadata import classify_document_type, classify_product_type
from app.rag.parser import PDFDocumentParser
from app.schemas.document_schema import (
    DocumentIndexResponse,
    DocumentListResponse,
    DocumentRecord,
    DocumentUploadResponse,
)
from app.services.document_context_service import derive_product_name
from app.services import local_backend
from app.services.firestore_service import FirestoreService, GCPFirestoreService
from app.services.gcp_storage_service import GCPStorageService, StorageService
from app.services.vertex_ai_service import VertexAIEmbeddingService

logger = logging.getLogger(__name__)

router = APIRouter()


def safe_file_name(file_name: str) -> str:
    """Reduce a client-supplied file name to its last path component, so it can never leave a directory."""
    name = PurePosixPath(file_name.replace("\\", "/")).name
    return name if name not in ("", ".", "..") else "document.pdf"


def get_storage_service(settings: Settings = Depends(get_settings)) -> StorageService:
    """Return the storage service implementation."""
    if settings.backend == "local":
        require_local_settings(settings)
        return GCPStorageService(settings.gcs_bucket_name or "", client=local_backend.storage_client(settings.local_data_dir))
    if not settings.gcs_bucket_name:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GCS_BUCKET_NAME is not configured.",
        )
    return GCPStorageService(bucket_name=settings.gcs_bucket_name)


def get_firestore_service(settings: Settings = Depends(get_settings)) -> FirestoreService:
    """Return the Firestore service implementation."""
    if settings.backend == "local":
        require_local_settings(settings)
        return GCPFirestoreService(database="local", client=local_backend.firestore_client(settings.local_data_dir))
    if not settings.firestore_database:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="FIRESTORE_DATABASE is not configured.",
        )
    return GCPFirestoreService(database=settings.firestore_database)


def get_embedder(settings: Settings = Depends(get_settings)) -> Embedder:
    """Return the embedding implementation."""
    if settings.backend == "local":
        require_local_settings(settings)
        return local_backend.OpenAICompatibleEmbeddingService(settings.openai_base_url or "", settings.embedding_model_name or "")
    if (
        settings.vertex_ai_project_id
        and settings.effective_embedding_location
        and settings.embedding_model_name
    ):
        service = VertexAIEmbeddingService(
            project_id=settings.vertex_ai_project_id,
            location=settings.effective_embedding_location or "",
            model_name=settings.embedding_model_name,
        )
        return VertexAIEmbedder(service)
    return DummyEmbedder()


@router.post("/documents/upload", response_model=DocumentUploadResponse, dependencies=[Depends(require_role("uploader"))])
async def upload_document(
    file: UploadFile = File(...),
    storage_service: StorageService = Depends(get_storage_service),
    firestore_service: FirestoreService = Depends(get_firestore_service),
) -> DocumentUploadResponse:
    """Upload a PDF to Cloud Storage and persist document status in Firestore."""
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF files are allowed.",
        )

    document_id = str(uuid4())
    file_name_only = safe_file_name(file.filename)
    content = await file.read()
    gcs_uri = storage_service.upload_document(
        document_id=document_id,
        file_name=file_name_only,
        content=content,
        content_type=file.content_type or "application/pdf",
    )
    record = firestore_service.create_document(
        document_id=document_id,
        file_name=file_name_only,
        gcs_uri=gcs_uri,
        status="uploaded",
        document_name=file_name_only,
        product_name=derive_product_name(file_name_only),
    )
    document_type = classify_document_type("", file_name_only)
    product_type = classify_product_type("", file_name_only)
    firestore_service.update_document_status(
        document_id,
        "uploaded",
        document_type=document_type,
        product_type=product_type,
    )

    return DocumentUploadResponse(
        document_id=record["document_id"],
        file_name=record["file_name"],
        status=record["status"],
        gcs_uri=record["gcs_uri"],
        product_type=product_type,
        document_type=document_type,
    )


@router.get("/documents", response_model=DocumentListResponse, response_model_exclude_none=True)
def list_documents(
    firestore_service: FirestoreService = Depends(get_firestore_service),
) -> DocumentListResponse:
    """List uploaded document metadata records."""
    documents = [DocumentRecord(**record) for record in firestore_service.list_documents()]
    return DocumentListResponse(documents=documents)


@router.get("/documents/{document_id}", response_model=DocumentRecord, response_model_exclude_none=True)
def get_document(
    document_id: str,
    firestore_service: FirestoreService = Depends(get_firestore_service),
) -> DocumentRecord:
    """Fetch a single document metadata record."""
    record = firestore_service.get_document(document_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    return DocumentRecord(**record)


@router.post(
    "/documents/{document_id}/index",
    response_model=DocumentIndexResponse,
    dependencies=[Depends(require_role("uploader"))],
)
def index_document(
    document_id: str,
    firestore_service: FirestoreService = Depends(get_firestore_service),
    storage_service: StorageService = Depends(get_storage_service),
    embedder: Embedder = Depends(get_embedder),
) -> DocumentIndexResponse:
    """Parse an uploaded PDF, build chunks, create embeddings, and persist index artifacts."""
    record = firestore_service.get_document(document_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    firestore_service.update_document_status(document_id, "indexing", error_message=None)

    try:
        pdf_bytes = storage_service.download_bytes(record["gcs_uri"])
        with TemporaryDirectory() as temp_dir:
            pdf_path = Path(temp_dir) / safe_file_name(record["file_name"])
            pdf_path.write_bytes(pdf_bytes)

            parser = PDFDocumentParser()
            parsed_document = parser.parse(str(pdf_path), document_id=document_id)

        chunks = chunk_document(parsed_document)
        embeddings = embedder.embed_texts([chunk.content for chunk in chunks])
        normalized_section_counts = dict(Counter(chunk.normalized_section for chunk in chunks))

        index_store = IndexStore(storage_service)
        index_store.save_chunks(document_id, chunks)
        index_store.save_embeddings(document_id, chunks, embeddings)

        updated = firestore_service.update_document_status(
            document_id,
            "indexed",
            error_message=None,
            chunk_count=len(chunks),
            indexed_at=datetime.now(timezone.utc).isoformat(),
            product_type=parsed_document.product_type,
            document_type=parsed_document.document_type,
            product_name=record.get("product_name") or derive_product_name(record["file_name"]),
            document_name=record.get("document_name", record["file_name"]),
        )
        response_record = updated or record
        return DocumentIndexResponse(
            document_id=response_record["document_id"],
            file_name=response_record["file_name"],
            gcs_uri=response_record["gcs_uri"],
            status=response_record["status"],
            chunks=response_record.get("chunk_count", len(chunks)),
            chunk_count=response_record.get("chunk_count", len(chunks)),
            product_type=response_record.get("product_type", parsed_document.product_type),
            document_type=response_record.get("document_type", parsed_document.document_type),
            normalized_section_counts=normalized_section_counts,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("document_indexing_failed", extra={"document_id": document_id})
        firestore_service.update_document_status(
            document_id,
            "failed",
            error_message="indexing_failed",
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Document indexing failed.",
        ) from exc
