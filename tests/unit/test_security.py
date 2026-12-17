from __future__ import annotations

import uuid
from datetime import timedelta

import jwt
import pytest

from app.auth.passwords import hash_password, verify_password
from app.auth.tokens import create_access_token, decode_access_token
from app.core.config import get_settings
from app.core.crypto import CredentialCipher, CredentialEncryptionError
from app.core.exceptions import AuthenticationError
from app.utils.time import utcnow


class TestPasswords:
    def test_hash_is_argon2_and_verifies(self):
        hashed = hash_password("CorrectHorse42!")
        assert hashed.startswith("$argon2id$")
        assert "CorrectHorse42!" not in hashed
        assert verify_password("CorrectHorse42!", hashed)

    def test_wrong_password_fails(self):
        assert not verify_password("wrong-password-1", hash_password("CorrectHorse42!"))

    def test_malformed_hash_fails_closed(self):
        assert not verify_password("anything", "not-a-hash")

    def test_same_password_produces_different_hashes(self):
        assert hash_password("CorrectHorse42!") != hash_password("CorrectHorse42!")


class TestTokens:
    def setup_method(self):
        self.settings = get_settings()
        self.secret = self.settings.jwt_secret_key.get_secret_value()

    def _claims(self, **overrides):
        now = utcnow()
        claims = {
            "sub": str(uuid.uuid4()),
            "type": "access",
            "iat": now,
            "nbf": now,
            "exp": now + timedelta(minutes=5),
            "iss": self.settings.jwt_issuer,
            "aud": self.settings.jwt_audience,
            "jti": "abc",
        }
        claims.update(overrides)
        return claims

    def test_roundtrip(self):
        customer_id = uuid.uuid4()
        issued = create_access_token(customer_id, self.settings)
        claims = decode_access_token(issued.token, self.settings)
        assert claims.customer_id == customer_id
        assert issued.expires_in == self.settings.jwt_access_token_expire_minutes * 60

    def test_expired_token_rejected(self):
        now = utcnow()
        token = jwt.encode(
            self._claims(iat=now - timedelta(hours=2), nbf=now - timedelta(hours=2),
                         exp=now - timedelta(hours=1)),
            self.secret,
            algorithm="HS256",
        )
        with pytest.raises(AuthenticationError) as exc:
            decode_access_token(token, self.settings)
        assert exc.value.code == "token_expired"

    def test_wrong_secret_rejected(self):
        token = jwt.encode(self._claims(), "another-secret-of-sufficient-length-xxxxxxxx", "HS256")
        with pytest.raises(AuthenticationError):
            decode_access_token(token, self.settings)

    @pytest.mark.parametrize(
        "override", [{"aud": "someone-else"}, {"iss": "evil"}, {"type": "refresh"}, {"sub": "not-a-uuid"}]
    )
    def test_invalid_claims_rejected(self, override):
        token = jwt.encode(self._claims(**override), self.secret, algorithm="HS256")
        with pytest.raises(AuthenticationError):
            decode_access_token(token, self.settings)

    def test_missing_required_claim_rejected(self):
        claims = self._claims()
        del claims["jti"]
        token = jwt.encode(claims, self.secret, algorithm="HS256")
        with pytest.raises(AuthenticationError):
            decode_access_token(token, self.settings)

    def test_alg_none_rejected(self):
        token = jwt.encode(self._claims(), key=None, algorithm="none")
        with pytest.raises(AuthenticationError):
            decode_access_token(token, self.settings)

    def test_garbage_rejected(self):
        with pytest.raises(AuthenticationError):
            decode_access_token("not.a.jwt", self.settings)


class TestCredentialCipher:
    def test_roundtrip_and_ciphertext_hides_plaintext(self):
        cipher = CredentialCipher(CredentialCipher.generate_key())
        token = cipher.encrypt('{"refresh_token": "secret-value"}')
        assert "secret-value" not in token
        assert cipher.decrypt(token) == '{"refresh_token": "secret-value"}'

    def test_wrong_key_fails(self):
        token = CredentialCipher(CredentialCipher.generate_key()).encrypt("x")
        with pytest.raises(CredentialEncryptionError):
            CredentialCipher(CredentialCipher.generate_key()).decrypt(token)
