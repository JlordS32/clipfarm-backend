"""AES-256-GCM sealing of stored secrets, bound to the secret's name."""

import hashlib
import hmac
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32
NONCE_BYTES = 12
_KEY_CHECK_LABEL = b"clipfarm-secrets-key-check-v1"
_VALUE_LABEL = b"clipfarm-secret-value-v1:"
_VALUE_FINGERPRINT_CHARACTERS = 8


class SecretDecryptionError(ValueError):
    pass


def new_master_key() -> bytes:
    return AESGCM.generate_key(bit_length=KEY_BYTES * 8)


def seal(key: bytes, name: str, value: str) -> tuple[bytes, bytes]:
    """Encrypt with a fresh nonce. The name is associated data, so a row moved under another name fails."""
    nonce = os.urandom(NONCE_BYTES)
    return nonce, AESGCM(key).encrypt(nonce, value.encode("utf-8"), name.encode("utf-8"))


def unseal(key: bytes, name: str, nonce: bytes, ciphertext: bytes) -> str:
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, name.encode("utf-8")).decode("utf-8")
    except (InvalidTag, UnicodeDecodeError):
        raise SecretDecryptionError("Stored secret could not be decrypted") from None


def key_fingerprint(key: bytes) -> str:
    return hmac.new(key, _KEY_CHECK_LABEL, hashlib.sha256).hexdigest()


def value_fingerprint(key: bytes, value: str) -> str:
    digest = hmac.new(key, _VALUE_LABEL + value.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest[:_VALUE_FINGERPRINT_CHARACTERS]
