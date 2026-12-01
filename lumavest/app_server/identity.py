"""Trusted bearer identity adapters for the LASP App Server.

JWT verification is deliberately optional and lazy. The OIDC adapter never
decodes an unsigned token or trusts client-supplied claims without signature,
issuer, audience and expiry validation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hmac import compare_digest
from threading import RLock
from time import monotonic
from typing import Any, Callable, Mapping, Protocol

from .authorization import AuthorizationContext


OIDC_ASYMMETRIC_ALGORITHMS = frozenset(
    {
        "RS256", "RS384", "RS512",
        "PS256", "PS384", "PS512",
        "ES256", "ES384", "ES512",
        "EdDSA",
    }
)


class IdentityError(ValueError):
    """Raised when a bearer credential cannot be mapped to a trusted identity."""


class BearerIdentityProvider(Protocol):
    def resolve_bearer(self, token: str) -> AuthorizationContext:
        """Validate one bearer token and return trusted claims."""


@dataclass(frozen=True)
class StaticBearerIdentityProvider:
    """Small deterministic provider useful for local worker deployments."""

    token: str
    principal_id: str = "worker"
    tenant_id: str = "global"

    def resolve_bearer(self, token: str) -> AuthorizationContext:
        if not token or not compare_digest(token, self.token):
            raise IdentityError("invalid bearer token")
        return AuthorizationContext(
            principal_id=self.principal_id,
            tenant_id=self.tenant_id,
            authenticated=True,
            scopes=frozenset({"*"}),
        )


@dataclass
class JwtBearerIdentityProvider:
    """OIDC JWT verifier backed by a remote JWKS endpoint.

    PyJWT and cryptography remain optional dependencies. Constructing the
    provider is safe without them; resolving a token fails closed with a
    clear error until the OIDC extra is installed.
    """

    issuer: str
    audience: str
    jwks_url: str
    algorithms: tuple[str, ...] = ("RS256",)
    leeway_sec: int = 30
    jwks_cache_ttl_sec: int = 300
    jwks_timeout_sec: int = 5
    jwt_module: Any | None = None
    jwk_client: Any | None = None
    client_factory: Callable[..., Any] | None = None
    clock: Callable[[], float] = monotonic
    _jwk_client_created_at: float = field(default=0.0, init=False, repr=False)
    _managed_jwk_client: bool = field(default=False, init=False, repr=False)
    _client_lock: RLock = field(default_factory=RLock, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        invalid_algorithms = set(self.algorithms) - OIDC_ASYMMETRIC_ALGORITHMS
        if not self.algorithms or invalid_algorithms:
            raise ValueError(
                "OIDC JWT algorithms must be asymmetric: "
                + ", ".join(sorted(invalid_algorithms or {"missing"}))
            )
        if self.jwks_cache_ttl_sec < 1 or self.jwks_timeout_sec < 1:
            raise ValueError("OIDC JWKS cache TTL and timeout must be positive")
        if self.jwk_client is not None:
            self._jwk_client_created_at = self.clock()

    def refresh_jwks(self) -> None:
        """Drop the local JWKS client so the next request reloads signing keys."""
        with self._client_lock:
            self.jwk_client = None
            self._jwk_client_created_at = 0.0
            self._managed_jwk_client = False

    def _build_jwk_client(self, jwt_module: Any) -> Any:
        builder = self.client_factory or jwt_module.PyJWKClient
        kwargs = {
            "cache_jwk_set": True,
            "lifespan": max(1, int(self.jwks_cache_ttl_sec)),
            "timeout": max(1, int(self.jwks_timeout_sec)),
        }
        try:
            return builder(self.jwks_url, **kwargs)
        except TypeError:
            # Test doubles and older PyJWT releases may only accept the URI.
            return builder(self.jwks_url)

    def _get_jwk_client(self, jwt_module: Any) -> Any:
        now = self.clock()
        with self._client_lock:
            if self.jwk_client is not None and (
                not self._managed_jwk_client
                or now - self._jwk_client_created_at < max(1, self.jwks_cache_ttl_sec)
            ):
                return self.jwk_client
            try:
                client = self._build_jwk_client(jwt_module)
            except Exception as exc:  # noqa: BLE001 - provider boundary
                raise IdentityError("OIDC JWKS client could not be initialized") from exc
            self.jwk_client = client
            self._jwk_client_created_at = now
            self._managed_jwk_client = True
            return client

    def resolve_bearer(self, token: str) -> AuthorizationContext:
        if not isinstance(token, str) or not token.strip() or len(token) > 16_384:
            raise IdentityError("invalid bearer token")
        jwt_module = self.jwt_module
        if jwt_module is None:
            try:
                import jwt as jwt_module  # type: ignore[import-not-found]
            except ImportError as exc:
                raise IdentityError(
                    "OIDC JWT verification requires the app-server-oidc extra"
                ) from exc
        client = self._get_jwk_client(jwt_module)
        try:
            signing_key = client.get_signing_key_from_jwt(token)
            claims = jwt_module.decode(
                token,
                signing_key.key,
                algorithms=list(self.algorithms),
                issuer=self.issuer,
                audience=self.audience,
                leeway=self.leeway_sec,
                options={"require": ["exp", "iss", "sub"]},
            )
        except Exception as exc:  # noqa: BLE001 - normalize provider errors
            raise IdentityError("OIDC JWT validation failed") from exc
        if not isinstance(claims, Mapping):
            raise IdentityError("OIDC JWT claims must be an object")
        return self._context_from_claims(claims)

    @staticmethod
    def _context_from_claims(claims: Mapping[str, Any]) -> AuthorizationContext:
        principal_id = str(claims.get("sub") or "").strip()
        if not principal_id:
            raise IdentityError("OIDC JWT is missing sub")
        tenant_id = str(
            claims.get("tenant_id")
            or claims.get("tenantId")
            or claims.get("tenant")
            or "global"
        ).strip() or "global"
        roles = claims.get("roles", ())
        if not roles and isinstance(claims.get("realm_access"), Mapping):
            roles = claims["realm_access"].get("roles", ())
        scopes = claims.get("scope", claims.get("scp", ()))
        if isinstance(roles, str):
            roles = roles.split()
        if isinstance(scopes, str):
            scopes = scopes.split()
        return AuthorizationContext(
            principal_id=principal_id,
            tenant_id=tenant_id,
            authenticated=True,
            roles=frozenset(str(item) for item in roles or () if str(item).strip()),
            scopes=frozenset(str(item) for item in scopes or () if str(item).strip()),
        )


def build_identity_provider(settings: Any) -> BearerIdentityProvider | None:
    """Build the configured identity adapter without exposing credentials."""
    mode = str(getattr(settings, "authorization_identity_mode", "local") or "local")
    if mode != "oidc":
        return None
    issuer = str(getattr(settings, "oidc_issuer", "") or "").strip()
    audience = str(getattr(settings, "oidc_audience", "") or "").strip()
    jwks_url = str(getattr(settings, "oidc_jwks_url", "") or "").strip()
    if not issuer or not audience or not jwks_url:
        raise ValueError("OIDC mode requires issuer, audience and jwks_url")
    algorithms = tuple(
        str(item).strip()
        for item in (getattr(settings, "oidc_algorithms", None) or ["RS256"])
        if str(item).strip()
    )
    if not algorithms:
        raise ValueError("OIDC mode requires at least one signing algorithm")
    invalid_algorithms = set(algorithms) - OIDC_ASYMMETRIC_ALGORITHMS
    if invalid_algorithms:
        raise ValueError(
            "OIDC JWT algorithms must be asymmetric: "
            + ", ".join(sorted(invalid_algorithms))
        )
    return JwtBearerIdentityProvider(
        issuer=issuer,
        audience=audience,
        jwks_url=jwks_url,
        algorithms=algorithms,
        leeway_sec=int(getattr(settings, "oidc_leeway_sec", 30)),
        jwks_cache_ttl_sec=int(getattr(settings, "oidc_jwks_cache_ttl_sec", 300)),
        jwks_timeout_sec=int(getattr(settings, "oidc_jwks_timeout_sec", 5)),
    )


__all__ = [
    "BearerIdentityProvider",
    "IdentityError",
    "JwtBearerIdentityProvider",
    "StaticBearerIdentityProvider",
    "build_identity_provider",
]
