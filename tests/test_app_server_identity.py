import unittest
from types import SimpleNamespace

from lumavest.app_server import (
    IdentityError,
    JwtBearerIdentityProvider,
    build_identity_provider,
)


class _Key:
    key = "verified-key"


class _JwkClient:
    def get_signing_key_from_jwt(self, token):
        assert token == "signed-token"
        return _Key()


class _Jwt:
    def decode(self, token, key, **kwargs):
        assert token == "signed-token"
        assert key == "verified-key"
        assert kwargs["issuer"] == "https://issuer.example"
        assert kwargs["audience"] == "lumavest"
        return {
            "sub": "user-1",
            "tenant_id": "tenant-a",
            "roles": ["operator"],
            "scope": "task:read audit:read",
        }


class AppServerIdentityTests(unittest.TestCase):
    def test_oidc_provider_maps_verified_claims(self):
        provider = JwtBearerIdentityProvider(
            issuer="https://issuer.example",
            audience="lumavest",
            jwks_url="https://issuer.example/.well-known/jwks.json",
            jwt_module=_Jwt(),
            jwk_client=_JwkClient(),
        )
        context = provider.resolve_bearer("signed-token")
        self.assertEqual(context.principal_id, "user-1")
        self.assertEqual(context.tenant_id, "tenant-a")
        self.assertEqual(context.roles, {"operator"})
        self.assertEqual(context.scopes, {"task:read", "audit:read"})
        self.assertTrue(context.authenticated)

    def test_oidc_provider_rejects_missing_subject(self):
        provider = JwtBearerIdentityProvider(
            issuer="https://issuer.example",
            audience="lumavest",
            jwks_url="https://issuer.example/.well-known/jwks.json",
            jwt_module=SimpleNamespace(
                decode=lambda *_args, **_kwargs: {"tenant_id": "tenant-a"},
            ),
            jwk_client=_JwkClient(),
        )
        with self.assertRaises(IdentityError):
            provider.resolve_bearer("signed-token")

    def test_oidc_provider_requires_complete_configuration(self):
        with self.assertRaises(ValueError):
            build_identity_provider(
                SimpleNamespace(
                    authorization_identity_mode="oidc",
                    oidc_issuer="",
                    oidc_audience="lumavest",
                    oidc_jwks_url="https://issuer.example/jwks",
                )
            )

    def test_oidc_provider_refreshes_managed_client_after_ttl(self):
        now = [100.0]
        clients = []

        def build_client(_url, **_kwargs):
            client = _JwkClient()
            clients.append(client)
            return client

        provider = JwtBearerIdentityProvider(
            issuer="https://issuer.example",
            audience="lumavest",
            jwks_url="https://issuer.example/.well-known/jwks.json",
            jwt_module=_Jwt(),
            client_factory=build_client,
            jwks_cache_ttl_sec=10,
            clock=lambda: now[0],
        )
        provider.resolve_bearer("signed-token")
        now[0] = 111.0
        provider.resolve_bearer("signed-token")
        self.assertEqual(len(clients), 2)

    def test_oidc_provider_can_force_key_refresh(self):
        provider = JwtBearerIdentityProvider(
            issuer="https://issuer.example",
            audience="lumavest",
            jwks_url="https://issuer.example/.well-known/jwks.json",
            jwt_module=_Jwt(),
            jwk_client=_JwkClient(),
        )
        provider.refresh_jwks()
        self.assertIsNone(provider.jwk_client)

    def test_oidc_provider_rejects_symmetric_algorithm(self):
        with self.assertRaises(ValueError):
            JwtBearerIdentityProvider(
                issuer="https://issuer.example",
                audience="lumavest",
                jwks_url="https://issuer.example/.well-known/jwks.json",
                algorithms=("HS256",),
            )


if __name__ == "__main__":
    unittest.main()
