"""Keycloak bearer-token authentication, roles and session ownership."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import Settings, get_settings

ALGORITHMS = ["RS256"]  # Keycloak realm default; never accept a symmetric algorithm for these tokens

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    """The authenticated caller."""

    sub: str
    username: str | None = None
    roles: frozenset[str] = field(default_factory=frozenset)
    auth_disabled: bool = False


LOCAL_PRINCIPAL = Principal(sub="local-dev", username="local-dev", roles=frozenset({"admin", "uploader"}), auth_disabled=True)


class TokenVerifier:
    """Validate a Keycloak access token: RS256 signature, issuer, audience, expiry."""

    def __init__(self, issuer: str, audience: str, signing_key_for: Callable[[str], Any],
                 allowed_clients: frozenset[str] = frozenset()) -> None:
        self.issuer = issuer
        self.audience = audience
        self.allowed_clients = allowed_clients
        self._signing_key_for = signing_key_for

    def verify(self, token: str) -> Principal:
        if jwt.get_unverified_header(token).get("alg") not in ALGORITHMS:
            raise jwt.InvalidAlgorithmError("unexpected token algorithm")
        claims = jwt.decode(
            token,
            self._signing_key_for(token),
            algorithms=ALGORITHMS,
            audience=self.audience,
            issuer=self.issuer,
            leeway=30,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
        if self.allowed_clients and claims.get("azp") not in self.allowed_clients:
            raise jwt.InvalidTokenError("token was issued to a client this API does not accept")
        roles = set(claims.get("realm_access", {}).get("roles", []))
        roles |= set(claims.get("resource_access", {}).get(self.audience, {}).get("roles", []))
        return Principal(sub=claims["sub"], username=claims.get("preferred_username"), roles=frozenset(roles))


@lru_cache(maxsize=4)
def _jwks_client(jwks_url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=300, timeout=5)


def get_token_verifier(settings: Settings = Depends(get_settings)) -> TokenVerifier | None:
    """Return the realm's verifier, or None when auth is disabled."""
    if settings.auth_mode == "disabled":
        return None
    client = _jwks_client(settings.effective_jwks_url)
    return TokenVerifier(settings.keycloak_issuer, settings.keycloak_audience,
                         lambda token: client.get_signing_key_from_jwt(token).key,
                         allowed_clients=settings.allowed_client_ids)


def get_current_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    verifier: TokenVerifier | None = Depends(get_token_verifier),
) -> Principal:
    """Authenticate the request. Raises 401 for a missing or invalid token."""
    if verifier is None:
        return LOCAL_PRINCIPAL
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="A valid bearer token is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized
    try:
        return verifier.verify(credentials.credentials)
    except jwt.PyJWKClientConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The identity provider is unavailable.") from exc
    except jwt.PyJWTError as exc:
        raise unauthorized from exc


def require_role(role: str) -> Callable[..., Principal]:
    """Dependency factory: the caller must hold `role` (realm role or client role on the API)."""

    def dependency(principal: Principal = Depends(get_current_principal)) -> Principal:
        if role not in principal.roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"The '{role}' role is required.")
        return principal

    return dependency


def authorize_session(firestore_service: Any, session_id: str, principal: Principal, *, claim: bool) -> None:
    """Allow only the session's owner. A write to an unknown session claims it for the caller.

    Another owner's session and an ownerless (pre-auth) session both answer 404, the same as a session
    that does not exist, so ids cannot be probed.
    """
    if principal.auth_disabled:
        return
    context = firestore_service.get_session_context(session_id)
    if context is None:
        if not claim:
            return  # nothing to read; reading must not create or claim anything
        owner = firestore_service.claim_session(session_id, principal.sub)
    else:
        owner = context.get("owner_id")
    if owner != principal.sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")


def check_auth_settings(settings: Settings) -> None:
    """Fail at startup instead of serving an unprotected or unverifiable API."""
    if settings.auth_mode == "disabled":
        # ENVIRONMENT defaults to "local", so require it to be set on purpose: a deploy that omits it stays protected
        if "environment" not in settings.model_fields_set or settings.environment not in ("local", "test"):
            raise RuntimeError("AUTH_MODE=disabled needs ENVIRONMENT explicitly set to local or test.")
        return
    missing = [name for name, value in (("KEYCLOAK_ISSUER", settings.keycloak_issuer),
                                        ("KEYCLOAK_AUDIENCE", settings.keycloak_audience)) if not value]
    if missing:
        raise RuntimeError(f"AUTH_MODE=keycloak needs {', '.join(missing)}.")
