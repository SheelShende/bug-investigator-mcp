import asyncio
import os
import uuid
from dataclasses import dataclass

import httpx
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer_scheme = HTTPBearer(auto_error=False)
_jwks_clients: dict[str, jwt.PyJWKClient] = {}


@dataclass(frozen=True)
class AuthUser:
    id: str
    email: str | None = None


def _supabase_url() -> str:
    return os.getenv("SUPABASE_URL", "").strip().rstrip("/")


def _get_jwks_client(supabase_url: str) -> jwt.PyJWKClient:
    jwks_url = f"{supabase_url}/auth/v1/.well-known/jwks.json"
    client = _jwks_clients.get(jwks_url)
    if client is None:
        client = jwt.PyJWKClient(jwks_url, cache_keys=True)
        _jwks_clients[jwks_url] = client
    return client


async def _verify_asymmetric(token: str, supabase_url: str) -> AuthUser:
    client = _get_jwks_client(supabase_url)
    try:
        signing_key = await asyncio.to_thread(client.get_signing_key_from_jwt, token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["ES256", "RS256"],
            audience="authenticated",
            issuer=f"{supabase_url}/auth/v1",
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
        user_id = str(uuid.UUID(claims["sub"]))
        return AuthUser(id=user_id, email=claims.get("email"))
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired session token.")


async def _verify_hs256_via_supabase(token: str, supabase_url: str) -> AuthUser:
    # Supabase recommends verifying legacy HS256 tokens directly against /auth/v1/user
    apikey = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
    if not apikey:
        raise HTTPException(status_code=503, detail="Auth verification is not configured.")
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(
            f"{supabase_url}/auth/v1/user",
            headers={"Authorization": f"Bearer {token}", "apikey": apikey},
        )
    if resp.status_code != 200:
        raise HTTPException(status_code=401, detail="Invalid or expired session token.")
    data = resp.json()
    try:
        user_id = str(uuid.UUID(data["id"]))
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid user identity.")
    return AuthUser(id=user_id, email=data.get("email"))


async def verify_supabase_token(token: str) -> AuthUser:
    supabase_url = _supabase_url()
    if not supabase_url:
        raise HTTPException(status_code=503, detail="Supabase Auth is not configured.")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Malformed authorization token.")

    alg = header.get("alg")
    if alg in {"ES256", "RS256"}:
        return await _verify_asymmetric(token, supabase_url)
    if alg == "HS256":
        return await _verify_hs256_via_supabase(token, supabase_url)
    raise HTTPException(status_code=401, detail="Unsupported token signing algorithm.")


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> AuthUser | None:
    if not credentials or credentials.scheme.lower() != "bearer":
        return None
    return await verify_supabase_token(credentials.credentials)


async def get_current_user(
    user: AuthUser | None = Depends(get_optional_user),
) -> AuthUser:
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required to access private projects.")
    return user