from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import PyJWKClientConnectionError

from app.core.config import Settings


@dataclass(frozen=True)
class Identity:
    subject: UUID
    session_id: UUID


class SupabaseVerifier:
    def __init__(self, settings: Settings):
        self.issuer = settings.supabase_issuer
        self.audience = settings.supabase_audience
        self.keys = (
            jwt.PyJWKClient(f"{self.issuer}/.well-known/jwks.json", timeout=4, lifespan=300)
            if self.issuer
            else None
        )

    def verify(self, token: str) -> Identity:
        if not self.keys:
            raise HTTPException(503)
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") not in ("ES256", "RS256") or not isinstance(
                header.get("kid"), str
            ):
                raise ValueError
            key = self.keys.get_signing_key(header["kid"])
            if key.algorithm_name != header["alg"]:
                raise ValueError
            claims = jwt.decode(
                token,
                key.key,
                algorithms=[key.algorithm_name],
                issuer=self.issuer,
                audience=self.audience,
                options={"require": ["iss", "aud", "exp", "iat", "sub", "session_id", "role"]},
            )
            if claims["role"] != "authenticated" or claims.get("is_anonymous"):
                raise ValueError
            return Identity(UUID(claims["sub"]), UUID(str(claims["session_id"])))
        except PyJWKClientConnectionError:
            raise HTTPException(503) from None
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
            raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"}) from None


def verified_identity(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
) -> Identity:
    if not credentials or len(credentials.credentials) > 16384:
        raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"})
    verifier: SupabaseVerifier = request.app.state.verifier
    actor = verifier.verify(credentials.credentials)
    request.app.state.account_budget.check(actor.subject)
    return actor


Actor = Annotated[Identity, Depends(verified_identity)]
