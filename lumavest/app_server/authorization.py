"""Tenant and principal authorization for the LASP App Server.

The protocol layer must not infer identity from a client-supplied payload.
Transports provide an authenticated principal context, while this module
decides whether that principal may operate on the resolved tenant and scope.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from .protocol import ProtocolError


COMMAND_SCOPES: dict[str, str] = {
    "initialize": "app:connect",
    "session.open": "session:write",
    "session.resume": "session:read",
    "session.close": "session:write",
    "session.archive": "session:write",
    "session.clone": "session:write",
    "task.submit": "task:write",
    "task.resume": "task:write",
    "task.get": "task:read",
    "task.interrupt": "task:write",
    "task.steer": "task:write",
    "task.events.replay": "task:read",
    "task.events.subscribe": "task:read",
    "approval.respond": "approval:write",
    "audit.query": "audit:read",
    "audit.status": "audit:read",
    "audit.integrity": "audit:admin",
    "audit.maintain": "audit:admin",
}


class AuthorizationDenied(ProtocolError):
    """Raised internally when the policy rejects a command."""

    def __init__(self, decision: "AuthorizationDecision") -> None:
        super().__init__(decision.reason)
        self.decision = decision


@dataclass(frozen=True)
class AuthorizationContext:
    """Identity and claims supplied by the transport boundary."""

    principal_id: str = "anonymous"
    tenant_id: str = "global"
    authenticated: bool = False
    roles: frozenset[str] = field(default_factory=frozenset)
    scopes: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def from_value(cls, value: "AuthorizationContext | Mapping[str, Any] | None") -> "AuthorizationContext":
        if value is None:
            return cls()
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("authorization context must be an object")
        roles = value.get("roles", ())
        scopes = value.get("scopes", ())
        if isinstance(roles, str):
            roles = (roles,)
        if isinstance(scopes, str):
            scopes = (scopes,)
        return cls(
            principal_id=str(value.get("principalId", value.get("principal_id", "anonymous")) or "anonymous"),
            tenant_id=str(value.get("tenantId", value.get("tenant_id", "global")) or "global"),
            authenticated=bool(value.get("authenticated", False)),
            roles=frozenset(str(item) for item in roles if str(item).strip()),
            scopes=frozenset(str(item) for item in scopes if str(item).strip()),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "principalId": self.principal_id,
            "tenantId": self.tenant_id,
            "authenticated": self.authenticated,
            "roles": sorted(self.roles),
            "scopes": sorted(self.scopes),
        }


@dataclass(frozen=True)
class AuthorizationDecision:
    """Serializable result of one policy decision."""

    allowed: bool
    reason: str
    policy: str
    required_scope: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "policy": self.policy,
            "requiredScope": self.required_scope,
        }


class AuthorizationPolicy(Protocol):
    def authorize(
        self,
        *,
        command: str,
        tenant_id: str,
        requested_tenant_id: str | None,
        context: AuthorizationContext,
    ) -> AuthorizationDecision:
        """Return a fail-closed decision for one command."""


class TenantAuthorizationPolicy:
    """Static, deterministic tenant policy suitable for local and service use.

    mode=disabled preserves embedded single-tenant behavior. Production
    deployments should use mode=enforce and configure every principal
    explicitly. A grant has the shape tenants, roles and scopes; * is accepted
    only as an explicit operator-controlled wildcard.
    """

    def __init__(
        self,
        *,
        mode: str = "disabled",
        principal_grants: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> None:
        if mode not in {"disabled", "enforce"}:
            raise ValueError("authorization mode must be disabled or enforce")
        self.mode = mode
        self.principal_grants = {
            str(principal): {
                "tenants": self._values(grant.get("tenants", ())),
                "roles": self._values(grant.get("roles", ())),
                "scopes": self._values(grant.get("scopes", ())),
            }
            for principal, grant in (principal_grants or {}).items()
            if isinstance(grant, Mapping)
        }

    @staticmethod
    def _values(value: Any) -> frozenset[str]:
        if isinstance(value, str):
            value = (value,)
        if not isinstance(value, (list, tuple, set, frozenset)):
            return frozenset()
        return frozenset(str(item).strip() for item in value if str(item).strip())

    def authorize(
        self,
        *,
        command: str,
        tenant_id: str,
        requested_tenant_id: str | None,
        context: AuthorizationContext,
    ) -> AuthorizationDecision:
        required_scope = COMMAND_SCOPES.get(command)
        if self.mode == "disabled":
            return AuthorizationDecision(True, "authorization_disabled", "disabled", required_scope)
        if not context.authenticated:
            return AuthorizationDecision(False, "authentication_required", "tenant_policy", required_scope)

        grant = self.principal_grants.get(context.principal_id)
        if grant is None:
            return AuthorizationDecision(False, "principal_not_granted", "tenant_policy", required_scope)

        effective_tenant = str(tenant_id or "global")
        requested = str(requested_tenant_id or "").strip()
        bound_tenant = str(context.tenant_id or "global").strip()
        if (
            bound_tenant not in {"", "global", "*"}
            and effective_tenant not in {"global", bound_tenant}
        ):
            return AuthorizationDecision(False, "principal_tenant_mismatch", "tenant_policy", required_scope)
        if requested and requested != "global" and effective_tenant != "global" and requested != effective_tenant:
            return AuthorizationDecision(False, "tenant_scope_mismatch", "tenant_policy", required_scope)

        allowed_tenants = grant["tenants"]
        allowed_scopes = grant["scopes"]
        if "admin" in grant["roles"]:
            allowed_tenants = frozenset({"*"})
            allowed_scopes = frozenset({"*"})
        elif "operator" in grant["roles"]:
            allowed_scopes = allowed_scopes | frozenset({
                "app:connect", "session:read", "task:read", "audit:read",
            })
        if "*" not in allowed_tenants and effective_tenant not in allowed_tenants:
            return AuthorizationDecision(False, "tenant_not_granted", "tenant_policy", required_scope)

        if required_scope and "*" not in allowed_scopes and required_scope not in allowed_scopes:
            return AuthorizationDecision(False, "scope_not_granted", "tenant_policy", required_scope)

        return AuthorizationDecision(True, "policy_allowed", "tenant_policy", required_scope)


__all__ = [
    "AuthorizationDenied",
    "AuthorizationContext",
    "AuthorizationDecision",
    "AuthorizationPolicy",
    "COMMAND_SCOPES",
    "TenantAuthorizationPolicy",
]
