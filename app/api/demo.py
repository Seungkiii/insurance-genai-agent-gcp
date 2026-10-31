"""Demo web UI routes."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from app.core.config import Settings, get_settings

router = APIRouter()

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


@router.get("/demo", include_in_schema=False)
def demo_page() -> FileResponse:
    """Serve the static chatbot demo page."""
    return FileResponse(STATIC_DIR / "demo.html")


@router.get("/demo/auth-config.json", include_in_schema=False)
def demo_auth_config(settings: Settings = Depends(get_settings)) -> dict[str, str]:
    """Public login settings for the demo page (no secrets: the demo is a public PKCE client)."""
    if settings.auth_mode == "disabled":
        return {"mode": "disabled"}
    return {"mode": "keycloak", "issuer": settings.keycloak_issuer or "", "client_id": settings.keycloak_demo_client_id}
