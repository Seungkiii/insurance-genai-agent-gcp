"""Demo web UI routes."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from app.core.config import Settings, get_settings

router = APIRouter()

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


@router.get("/demo", include_in_schema=False)
def demo_page(settings: Settings = Depends(get_settings)) -> FileResponse:
    """Serve the static chatbot demo page with a strict CSP (the page renders model output via innerHTML)."""
    connect = "'self'"
    if settings.auth_mode == "keycloak" and settings.keycloak_issuer:
        issuer = urlsplit(settings.keycloak_issuer)
        connect += f" {issuer.scheme}://{issuer.netloc}"  # token endpoint (fetch); login itself is a navigation
    csp = (f"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src {connect}; "
           "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
    return FileResponse(STATIC_DIR / "demo.html", headers={"Content-Security-Policy": csp})


@router.get("/demo/auth-config.json", include_in_schema=False)
def demo_auth_config(settings: Settings = Depends(get_settings)) -> dict[str, str]:
    """Public login settings for the demo page (no secrets: the demo is a public PKCE client)."""
    if settings.auth_mode == "disabled":
        return {"mode": "disabled"}
    return {"mode": "keycloak", "issuer": settings.keycloak_issuer or "", "client_id": settings.keycloak_demo_client_id}
