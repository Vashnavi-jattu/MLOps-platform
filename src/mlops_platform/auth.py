"""API tokens, roles, and audit records for the control API (MF-042).

Roles are ordered: ``viewer`` < ``operator`` < ``admin``.

- viewer: read projects, runs, models, deployments, and operations.
- operator: also create projects, train, register, promote, deploy, stop,
  and predict.
- admin: also read the audit log and approve releases.

Tokens are random strings shown once when created. Only their SHA-256 hash
is stored, so a leaked database does not reveal usable tokens. Tokens expire
after 90 days unless created with ``--expires-days 0`` (MF-076). Create them
with ``mlops auth create-token NAME --role operator``.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from mlops_platform.errors import MLOPsError
from mlops_platform.store import PlatformStore

Role = Literal["viewer", "operator", "admin"]
ROLES: tuple[Role, ...] = ("viewer", "operator", "admin")
TOKEN_PREFIX = "mlops_"
DEFAULT_TOKEN_DAYS = 90


class AuthenticationError(MLOPsError):
    """No valid token was presented."""

    code = "unauthenticated"


class PermissionDeniedError(MLOPsError):
    """The token's role is not allowed to perform this action."""

    code = "forbidden"
    exit_code = 4


@dataclass(frozen=True)
class Principal:
    name: str
    role: Role

    def allows(self, required: Role) -> bool:
        return ROLES.index(self.role) >= ROLES.index(required)


ANONYMOUS_READER = Principal("anonymous", "viewer")
# Used only when authentication is explicitly disabled for local development.
LOCAL_ADMIN = Principal("local-dev", "admin")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_token(
    store: PlatformStore,
    name: str,
    role: Role,
    expires_in_days: int | None = DEFAULT_TOKEN_DAYS,
) -> str:
    """Create a token, store its hash, and return the token (shown once).

    ``expires_in_days`` of None or 0 makes a token that never expires.
    """
    if role not in ROLES:
        raise MLOPsError(f"Role must be one of: {', '.join(ROLES)}.")
    if expires_in_days is not None and expires_in_days < 0:
        raise MLOPsError("Token expiry must be 0 (never) or a positive number of days.")
    expires_at = None
    if expires_in_days:
        expires_at = (
            (datetime.now(UTC) + timedelta(days=expires_in_days))
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    store.add_token(name, role, hash_token(token), expires_at)
    return token


def authenticate(store: PlatformStore, token: str) -> Principal:
    """Return who a bearer token belongs to, or raise AuthenticationError."""
    if not token.startswith(TOKEN_PREFIX):
        raise AuthenticationError("The API token is not valid.")
    digest = hash_token(token)
    for record in store.active_tokens():
        # Constant-time comparison avoids leaking matches through timing.
        if hmac.compare_digest(record["token_hash"], digest):
            return Principal(record["name"], record["role"])
    raise AuthenticationError("The API token is not valid, expired, or was revoked.")
