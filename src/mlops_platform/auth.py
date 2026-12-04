"""API tokens, roles, and audit records for the control API (MF-042).

Roles are ordered: ``viewer`` < ``operator`` < ``admin``.

- viewer: read projects, runs, models, deployments, and operations.
- operator: also create projects, train, register, promote, deploy, stop,
  and predict.
- admin: also read the audit log and approve releases.

Tokens are random strings shown once when created. Only their SHA-256 hash
is stored, so a leaked database does not reveal usable tokens. Create them
with ``mlops auth create-token NAME --role operator``.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import Literal

from mlops_platform.errors import MLOPsError
from mlops_platform.store import PlatformStore

Role = Literal["viewer", "operator", "admin"]
ROLES: tuple[Role, ...] = ("viewer", "operator", "admin")
TOKEN_PREFIX = "mlops_"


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


def create_token(store: PlatformStore, name: str, role: Role) -> str:
    """Create a token, store its hash, and return the token (shown once)."""
    if role not in ROLES:
        raise MLOPsError(f"Role must be one of: {', '.join(ROLES)}.")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    store.add_token(name, role, hash_token(token))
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
    raise AuthenticationError("The API token is not valid or was revoked.")
