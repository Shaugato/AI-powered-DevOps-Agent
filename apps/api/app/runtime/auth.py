from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import httpx
import jwt
from fastapi import Depends, Header, HTTPException, Request, status

from app.config import Settings


@dataclass(slots=True)
class UserProfile:
    subject: str
    display_name: str
    role: str


async def _fetch_oidc_material(settings: Settings) -> tuple[dict, list[dict]]:
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(f"{settings.oidc_issuer_url.rstrip('/')}/.well-known/openid-configuration")
        response.raise_for_status()
        metadata = response.json()
        jwks_response = await client.get(metadata["jwks_uri"])
        jwks_response.raise_for_status()
        keys = jwks_response.json().get("keys", [])
    return metadata, keys


def _map_role(payload: dict, settings: Settings) -> str:
    explicit_role = str(payload.get("role", "")).strip().lower()
    if explicit_role in {"admin", "architect", "reviewer", "viewer"}:
        return explicit_role

    email = str(payload.get("email", "")).strip().lower()
    hosted_domain = str(payload.get("hd", "")).strip().lower()
    email_domain = email.split("@", 1)[1] if "@" in email else ""
    if settings.oidc_allowed_domains:
        if hosted_domain not in settings.oidc_allowed_domains and email_domain not in settings.oidc_allowed_domains:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="OIDC account domain is not allowed.")

    if email in settings.oidc_admin_emails:
        return "admin"
    if email in settings.oidc_architect_emails:
        return "architect"
    if email in settings.oidc_reviewer_emails:
        return "reviewer"
    return settings.oidc_default_role or "viewer"


async def _verify_oidc_token(token: str, settings: Settings) -> UserProfile:
    if not settings.oidc_issuer_url:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="OIDC issuer not configured.")
    metadata, keys = await _fetch_oidc_material(settings)
    header = jwt.get_unverified_header(token)
    key = None
    for candidate in keys:
        if candidate.get("kid") == header.get("kid"):
            key = jwt.PyJWK.from_dict(candidate).key
            break
    if key is None and keys:
        key = jwt.PyJWK.from_dict(keys[0]).key
    if key is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="OIDC signing keys are unavailable.")

    payload = jwt.decode(
        token,
        key=key,
        audience=settings.oidc_audience or None,
        issuer=metadata.get("issuer") or settings.oidc_issuer_url,
        algorithms=["RS256"],
    )
    display_name = payload.get("name") or payload.get("preferred_username") or payload.get("email") or "OIDC User"
    role = _map_role(payload, settings)
    return UserProfile(
        subject=str(payload.get("sub", "unknown")),
        display_name=str(display_name),
        role=role,
    )


async def current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    x_demo_user: str | None = Header(default=None),
    x_demo_role: str | None = Header(default=None),
) -> UserProfile:
    settings: Settings = request.app.state.settings
    if settings.auth_mode == "demo":
        return UserProfile(
            subject=x_demo_user or "demo-user",
            display_name=x_demo_user or "Demo Architect",
            role=x_demo_role or "architect",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token.")
    token = authorization.split(" ", 1)[1]
    return await _verify_oidc_token(token, settings)


def require_role(*allowed_roles: str) -> Callable[[UserProfile], UserProfile]:
    async def dependency(user: UserProfile = Depends(current_user)) -> UserProfile:
        if user.role not in allowed_roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role.")
        return user

    return dependency
