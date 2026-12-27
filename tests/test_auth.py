"""Keycloak bearer-token auth and session ownership."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.api.chat import get_firestore_service
from app.core.config import Settings, get_settings
from app.core.security import TokenVerifier, get_token_verifier
from app.main import create_app

ISSUER = "http://keycloak.test/realms/insurance"
AUDIENCE = "insurance-api"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(sub: str = "user-a", *, roles: tuple[str, ...] = (), key=KEY, **overrides: Any) -> str:
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": AUDIENCE, "sub": sub, "iat": now, "exp": now + 300,
              "preferred_username": sub, "azp": "insurance-demo", "realm_access": {"roles": list(roles)}}
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})


def bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


class SessionStore:
    """In-memory sessions with the same claim semantics as GCPFirestoreService."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}

    def get_session_context(self, session_id: str) -> dict[str, Any] | None:
        return self.sessions.get(session_id)

    def claim_session(self, session_id: str, owner_id: str) -> str | None:
        self.sessions.setdefault(session_id, {"session_id": session_id, "owner_id": owner_id})
        return self.sessions[session_id].get("owner_id")

    def get_session_messages(self, session_id: str) -> list[dict[str, Any]]:
        return list(self.sessions.get(session_id, {}).get("messages", []))

    def get_document(self, document_id: str) -> dict[str, Any] | None:
        return None

    def update_session_context(self, session_id: str, **fields: Any) -> dict[str, Any]:
        session = self.sessions.setdefault(session_id, {"session_id": session_id})
        session.update({k: v for k, v in fields.items() if v is not None})
        return session


@pytest.fixture
def client() -> tuple[TestClient, SessionStore]:
    app = create_app()
    store = SessionStore()
    settings = Settings(AUTH_MODE="keycloak", KEYCLOAK_ISSUER=ISSUER, KEYCLOAK_AUDIENCE=AUDIENCE)
    public_key = KEY.public_key()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_token_verifier] = lambda: TokenVerifier(
        ISSUER, AUDIENCE, lambda _token: public_key, allowed_clients=frozenset({"insurance-demo"}))
    app.dependency_overrides[get_firestore_service] = lambda: store
    return TestClient(app), store


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", "/api/v1/sessions/s1/messages"), ("put", "/api/v1/sessions/s1/documents"), ("get", "/api/v1/documents"),
     ("post", "/api/v1/chat"), ("post", "/api/v1/feedback"), ("get", "/api/v1/admin/statistics")],
)
def test_api_requires_a_token(client, method: str, path: str) -> None:
    http, _ = client

    assert getattr(http, method)(path).status_code == 401


def test_health_and_demo_stay_public(client) -> None:
    http, _ = client

    assert http.get("/health").status_code == 200
    assert http.get("/demo").status_code == 200


def test_hs256_with_the_public_key_as_secret_is_rejected(client) -> None:
    # classic algorithm confusion: sign HS256 with the RSA public key, hoping the server reuses it as an HMAC secret
    http, _ = client
    pem = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)

    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    now = int(time.time())
    signing_input = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()) + "." + b64(json.dumps(
        {"iss": ISSUER, "aud": AUDIENCE, "sub": "user-a", "iat": now, "exp": now + 300}).encode())
    forged = signing_input + "." + b64(hmac.new(pem, signing_input.encode(), hashlib.sha256).digest())

    assert http.get("/api/v1/documents", headers=bearer(forged)).status_code == 401


@pytest.mark.parametrize(
    "bad",
    [
        token(key=OTHER_KEY),
        token(exp=int(time.time()) - 600, iat=int(time.time()) - 900),
        token(aud="account"),
        token(iss="http://evil.test/realms/insurance"),
        token(azp="insurance-dev-cli"),
        jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "sub": "user-a", "exp": int(time.time()) + 300}, None, algorithm="none"),
        "not-a-jwt",
    ],
    ids=["other-key", "expired", "wrong-audience", "wrong-issuer", "dev-cli-client", "alg-none", "garbage"],
)
def test_invalid_tokens_are_rejected(client, bad: str) -> None:
    http, _ = client

    assert http.get("/api/v1/documents", headers=bearer(bad)).status_code == 401


def test_sessions_belong_to_the_first_writer(client) -> None:
    http, store = client
    alice, mallory = bearer(token("alice")), bearer(token("mallory"))
    selection = {"selected_document_ids": [], "search_scope": "all"}

    assert http.put("/api/v1/sessions/s1/documents", json=selection, headers=alice).status_code == 200
    store.sessions["s1"]["messages"] = [{"message_id": "m1", "role": "user", "content": "alice's question", "created_at": "t"}]

    assert http.get("/api/v1/sessions/s1/messages", headers=alice).json()["messages"][0]["content"] == "alice's question"
    # another user learns nothing: same 404 as a session that does not exist
    assert http.get("/api/v1/sessions/s1/messages", headers=mallory).status_code == 404
    assert http.get("/api/v1/sessions/s1/documents", headers=mallory).status_code == 404
    assert http.put("/api/v1/sessions/s1/documents", json={**selection, "search_scope": "selected"},
                    headers=mallory).status_code == 404
    assert store.sessions["s1"]["owner_id"] == "alice"
    assert store.sessions["s1"].get("search_scope") == "all"


def test_reading_an_unknown_session_does_not_claim_it(client) -> None:
    http, store = client

    assert http.get("/api/v1/sessions/fresh/messages", headers=bearer(token("alice"))).json()["messages"] == []
    assert "fresh" not in store.sessions


def test_sessions_without_an_owner_are_not_handed_out(client) -> None:
    http, store = client
    store.sessions["legacy"] = {"session_id": "legacy", "messages": [{"message_id": "m0", "role": "user", "content": "old", "created_at": "t"}]}

    assert http.get("/api/v1/sessions/legacy/messages", headers=bearer(token("alice"))).status_code == 404


def test_admin_routes_need_the_admin_role(client) -> None:
    http, _ = client

    assert http.get("/api/v1/admin/statistics", headers=bearer(token("alice"))).status_code == 403
    assert http.get("/api/v1/admin/statistics", headers=bearer(token("root", roles=("admin",)))).status_code == 200


def test_document_writes_need_the_uploader_role(client) -> None:
    http, _ = client
    pdf = {"file": ("policy.pdf", b"%PDF-1.4", "application/pdf")}

    assert http.post("/api/v1/documents/upload", files=pdf, headers=bearer(token("alice"))).status_code == 403
    assert http.post("/api/v1/documents/doc-1/index", headers=bearer(token("alice"))).status_code == 403


def test_disabled_auth_is_refused_outside_local(monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main, "get_settings", lambda: Settings(ENVIRONMENT="production", AUTH_MODE="disabled"))
    with pytest.raises(RuntimeError, match="AUTH_MODE=disabled"):
        main.create_app()


def test_keycloak_mode_needs_issuer_and_audience(monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main, "get_settings", lambda: Settings(ENVIRONMENT="production", AUTH_MODE="keycloak"))
    with pytest.raises(RuntimeError, match="KEYCLOAK_ISSUER"):
        main.create_app()


def test_demo_login_config_is_public_and_secret_free(client) -> None:
    http, _ = client

    config = http.get("/demo/auth-config.json").json()

    assert config == {"mode": "keycloak", "issuer": ISSUER, "client_id": "insurance-demo"}


def test_demo_login_config_in_disabled_mode() -> None:
    http = TestClient(create_app())  # conftest runs the suite with AUTH_MODE=disabled

    assert http.get("/demo/auth-config.json").json() == {"mode": "disabled"}
    assert "/static/auth.js" in http.get("/demo").text


def test_disabled_auth_needs_an_explicit_local_environment(monkeypatch) -> None:
    # ENVIRONMENT defaults to "local": a deploy that forgets it must not slip through with auth off
    import app.main as main

    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setattr(main, "get_settings", lambda: Settings(AUTH_MODE="disabled"))
    with pytest.raises(RuntimeError, match="ENVIRONMENT"):
        main.create_app()


def test_demo_page_sends_a_strict_csp(client) -> None:
    http, _ = client

    csp = http.get("/demo").headers["content-security-policy"]

    assert "script-src 'self'" in csp
    assert "connect-src 'self' http://keycloak.test" in csp
    assert "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp


def test_demo_keeps_tokens_in_memory_only() -> None:
    auth_js = (Path(__file__).resolve().parents[1] / "app/static/auth.js").read_text(encoding="utf-8")

    assert "TOKENS_KEY" not in auth_js  # only the short-lived PKCE verifier crosses the redirect in sessionStorage


def test_realm_import_is_locked_down() -> None:
    realm = json.loads((Path(__file__).resolve().parents[1] / "infra/keycloak/insurance-realm.json").read_text())
    clients = {c["clientId"]: c for c in realm["clients"]}
    demo = clients["insurance-demo"]

    assert demo["publicClient"] and not demo["directAccessGrantsEnabled"] and not demo["implicitFlowEnabled"]
    assert demo["attributes"]["pkce.code.challenge.method"] == "S256"
    assert demo["redirectUris"] == ["http://localhost:8080/demo"]
    assert demo["attributes"]["post.logout.redirect.uris"] == "http://localhost:8080/demo"
    assert not any(c.get("directAccessGrantsEnabled") for name, c in clients.items() if name != "insurance-dev-cli")
