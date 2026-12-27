"""Application settings."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REQUIRED_RUNTIME_SETTINGS = (
    "VERTEX_AI_PROJECT_ID",
    "VERTEX_AI_EMBEDDING_LOCATION",
    "VERTEX_AI_GENERATION_LOCATION",
    "FIRESTORE_DATABASE",
    "GCS_BUCKET_NAME",
    "GEMINI_MODEL_NAME",
    "EMBEDDING_MODEL_NAME",
)


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables."""

    app_name: str = Field(default="Insurance GenAI Agent API", alias="APP_NAME")
    app_version: str = Field(default="0.1.0", alias="APP_VERSION")
    environment: str = Field(default="local", alias="ENVIRONMENT")

    vertex_ai_project_id: str | None = Field(default=None, alias="VERTEX_AI_PROJECT_ID")
    vertex_ai_location: str | None = Field(default=None, alias="VERTEX_AI_LOCATION")
    vertex_ai_embedding_location: str | None = Field(default=None, alias="VERTEX_AI_EMBEDDING_LOCATION")
    vertex_ai_generation_location: str | None = Field(default=None, alias="VERTEX_AI_GENERATION_LOCATION")
    firestore_database: str | None = Field(default=None, alias="FIRESTORE_DATABASE")
    gcs_bucket_name: str | None = Field(default=None, alias="GCS_BUCKET_NAME")
    gemini_model_name: str | None = Field(default=None, alias="GEMINI_MODEL_NAME")
    embedding_model_name: str | None = Field(default=None, alias="EMBEDDING_MODEL_NAME")

    # local: Firestore/Cloud Storage on disk and models over an OpenAI-compatible endpoint, no GCP account
    backend: Literal["gcp", "local"] = Field(default="gcp", alias="BACKEND")
    local_data_dir: str = Field(default="/tmp/insurance-local", alias="LOCAL_DATA_DIR")
    openai_base_url: str | None = Field(default=None, alias="OPENAI_BASE_URL")
    generation_model_name: str | None = Field(default=None, alias="GENERATION_MODEL_NAME")

    # keycloak: every /api/v1 route needs a bearer token from this realm. disabled: local/test only (refused elsewhere)
    auth_mode: Literal["keycloak", "disabled"] = Field(default="keycloak", alias="AUTH_MODE")
    keycloak_issuer: str | None = Field(default=None, alias="KEYCLOAK_ISSUER")
    keycloak_audience: str | None = Field(default=None, alias="KEYCLOAK_AUDIENCE")
    keycloak_jwks_url: str | None = Field(default=None, alias="KEYCLOAK_JWKS_URL")
    keycloak_demo_client_id: str = Field(default="insurance-demo", alias="KEYCLOAK_DEMO_CLIENT_ID")
    # clients (token azp) whose tokens the API accepts; keeps e.g. a local password-grant client out
    keycloak_allowed_clients: str = Field(default="insurance-demo", alias="KEYCLOAK_ALLOWED_CLIENTS")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    @property
    def missing_required_settings(self) -> list[str]:
        """Return missing runtime settings required for readiness."""
        missing: list[str] = []
        if self.backend == "local":
            required = {
                "OPENAI_BASE_URL": self.openai_base_url,
                "GCS_BUCKET_NAME": self.gcs_bucket_name,
                "EMBEDDING_MODEL_NAME": self.embedding_model_name,
                "GENERATION_MODEL_NAME": self.generation_model_name,
            }
            return [name for name, value in required.items() if not value]
        if not self.vertex_ai_project_id:
            missing.append("VERTEX_AI_PROJECT_ID")
        if not self.effective_embedding_location:
            missing.append("VERTEX_AI_EMBEDDING_LOCATION")
        if not self.effective_generation_location:
            missing.append("VERTEX_AI_GENERATION_LOCATION")
        if not self.firestore_database:
            missing.append("FIRESTORE_DATABASE")
        if not self.gcs_bucket_name:
            missing.append("GCS_BUCKET_NAME")
        if not self.gemini_model_name:
            missing.append("GEMINI_MODEL_NAME")
        if not self.embedding_model_name:
            missing.append("EMBEDDING_MODEL_NAME")
        return missing

    @property
    def effective_jwks_url(self) -> str | None:
        """JWKS endpoint; differs from the issuer when the API reaches Keycloak by an internal hostname."""
        if self.keycloak_jwks_url:
            return self.keycloak_jwks_url
        return f"{self.keycloak_issuer.rstrip('/')}/protocol/openid-connect/certs" if self.keycloak_issuer else None

    @property
    def allowed_client_ids(self) -> frozenset[str]:
        """KEYCLOAK_ALLOWED_CLIENTS as a set (comma separated)."""
        return frozenset(c.strip() for c in self.keycloak_allowed_clients.split(",") if c.strip())

    @property
    def is_ready(self) -> bool:
        """Return True when required runtime settings are present."""
        return not self.missing_required_settings

    @property
    def effective_embedding_location(self) -> str | None:
        """Return embedding location, falling back to shared Vertex AI location."""
        return self.vertex_ai_embedding_location or self.vertex_ai_location

    @property
    def effective_generation_location(self) -> str | None:
        """Return generation location, falling back to shared Vertex AI location."""
        return self.vertex_ai_generation_location or self.vertex_ai_location


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
