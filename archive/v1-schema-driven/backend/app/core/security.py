"""Caller identity. Identity always comes from headers or a verified token, never from the request body.

- AUTH_MODE=development (local/test only): `X-Dev-User` and `X-Dev-Tenant` headers, with demo defaults.
- AUTH_MODE=jwt: `Authorization: Bearer <JWT>`, verified against the issuer's JWKS.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

import jwt
from fastapi import Request

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import tenant_id_var

_ID_RE = re.compile(r"^[A-Za-z0-9_.@:-]{1,128}$")


@dataclass(frozen=True)
class Identity:
    user_id: str
    tenant_id: str


def _unauthorized(message: str = "Sign in to continue.") -> AppError:
    return AppError(ErrorCode.UNAUTHORIZED, message, status_code=401)


class JwtVerifier:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._jwks = jwt.PyJWKClient(settings.jwt_jwks_url, cache_keys=True, lifespan=3600)

    async def verify(self, token: str) -> Identity:
        try:
            signing_key = await asyncio.to_thread(self._jwks.get_signing_key_from_jwt, token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "RS384", "RS512", "ES256", "ES384"],
                audience=self._settings.jwt_audience,
                issuer=self._settings.jwt_issuer,
                options={"require": ["exp", "iat", "sub"]},
            )
        except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
            raise _unauthorized("Your sign-in is not valid. Sign in again.") from exc
        user_id = str(claims.get("sub", ""))
        tenant_id = str(claims.get(self._settings.jwt_tenant_claim, ""))
        if not (_ID_RE.match(user_id) and _ID_RE.match(tenant_id)):
            raise _unauthorized("Your sign-in is missing a user or tenant.")
        return Identity(user_id=user_id, tenant_id=tenant_id)


async def get_identity(request: Request) -> Identity:
    settings: Settings = request.app.state.settings
    if settings.auth_mode == "development":
        if not settings.is_dev_like:
            raise _unauthorized("Development sign-in is disabled in this environment.")
        user_id = request.headers.get("x-dev-user", "demo-user")
        tenant_id = request.headers.get("x-dev-tenant", "demo-tenant")
        if not (_ID_RE.match(user_id) and _ID_RE.match(tenant_id)):
            raise _unauthorized("Invalid development identity headers.")
        identity = Identity(user_id=user_id, tenant_id=tenant_id)
    else:
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            raise _unauthorized()
        verifier: JwtVerifier = request.app.state.jwt_verifier
        identity = await verifier.verify(header[7:].strip())
    tenant_id_var.set(identity.tenant_id)
    return identity
