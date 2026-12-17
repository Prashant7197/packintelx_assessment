"""Symmetric encryption for third-party credentials stored at rest (Gmail OAuth tokens).

* Fernet = AES-128-CBC + HMAC-SHA256 (authenticated: tampering is detected on decrypt).
* ``CREDENTIALS_ENCRYPTION_KEY`` may hold several comma-separated keys for rotation: the first
  key encrypts, every key can decrypt (``MultiFernet``). ``rotate`` re-encrypts with the newest.
* Plaintext tokens only exist in memory while a request needs them; they never reach the
  database, API responses, logs or n8n workflow inputs.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class CredentialEncryptionError(Exception):
    """Raised when credentials cannot be encrypted/decrypted (bad key or tampered data)."""


class CredentialCipher:
    def __init__(self, keys: str) -> None:
        try:
            fernets = [Fernet(k.strip().encode()) for k in keys.split(",") if k.strip()]
        except (ValueError, TypeError) as exc:
            raise CredentialEncryptionError("Invalid CREDENTIALS_ENCRYPTION_KEY") from exc
        if not fernets:
            raise CredentialEncryptionError("CREDENTIALS_ENCRYPTION_KEY is empty")
        self._fernet = MultiFernet(fernets)

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode()

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise CredentialEncryptionError("Stored credentials could not be decrypted") from exc

    def rotate(self, token: str) -> str:
        """Re-encrypt ciphertext with the primary (first) key."""
        try:
            return self._fernet.rotate(token.encode()).decode()
        except InvalidToken as exc:
            raise CredentialEncryptionError("Stored credentials could not be decrypted") from exc
