"""Unit tests for the auth/security layer (C1, H5, M1)."""
import time

import jwt
import pytest

from app.core import security
from app.core.config import Settings


class TestAccessToken:
    def test_round_trip(self):
        token = security.create_access_token("user-123")
        assert security.decode_access_token(token) == "user-123"

    def test_tampered_token_rejected(self):
        token = security.create_access_token("user-123")
        assert security.decode_access_token(token + "x") is None

    def test_wrong_secret_rejected(self):
        forged = jwt.encode({"sub": "attacker", "type": "access"}, "wrong-secret", algorithm="HS256")
        assert security.decode_access_token(forged) is None

    def test_non_access_type_rejected(self):
        sneaky = jwt.encode(
            {"sub": "user-123", "type": "refresh"}, security.settings.secret_key, algorithm="HS256"
        )
        assert security.decode_access_token(sneaky) is None

    def test_expired_token_rejected(self):
        now = int(time.time())
        expired = jwt.encode(
            {"sub": "user-123", "type": "access", "iat": now - 100, "exp": now - 10},
            security.settings.secret_key,
            algorithm="HS256",
        )
        assert security.decode_access_token(expired) is None


class TestRefreshToken:
    def test_generated_tokens_are_unique(self):
        assert security.generate_refresh_token() != security.generate_refresh_token()

    def test_hash_is_deterministic_and_not_plaintext(self):
        tok = security.generate_refresh_token()
        h = security.hash_refresh_token(tok)
        assert h == security.hash_refresh_token(tok)
        assert h != tok
        assert len(h) == 64  # sha256 hex


class TestSecretKeyValidation:
    def test_placeholder_rejected(self):
        with pytest.raises(ValueError):
            Settings(
                secret_key="your-secret-key-here",
                database_url="x",
                google_client_id="x",
                google_client_secret="x",
                groq_api_key="x",
            )

    def test_short_key_rejected(self):
        with pytest.raises(ValueError):
            Settings(
                secret_key="tooshort",
                database_url="x",
                google_client_id="x",
                google_client_secret="x",
                groq_api_key="x",
            )
