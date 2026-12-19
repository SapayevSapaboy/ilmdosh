"""Encryption of everything that is kept: files, secrets of the panel, copies of the database.

AES-256-GCM. Every purpose has its own key, made from ENCRYPTION_KEY of the settings.
"""

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import Settings

MAGIC = b"ILMD\x01"
TEXT_PREFIX = "v1:"
_NONCE = 12


class DecryptionError(Exception):
    """Not encrypted, encrypted with another key, damaged, or put in a wrong place."""


class Cipher:
    def __init__(self, key: bytes, purpose: str) -> None:
        derived = HKDF(SHA256(), 32, salt=None, info=f"ilmdosh:{purpose}".encode()).derive(key)
        self._aead = AESGCM(derived)

    def encrypt(self, data: bytes, place: str) -> bytes:
        """The place (a key, a login) is checked later: contents cannot be exchanged."""
        nonce = os.urandom(_NONCE)
        return MAGIC + nonce + self._aead.encrypt(nonce, data, place.encode())

    def decrypt(self, data: bytes, place: str) -> bytes:
        start = len(MAGIC)
        if not data.startswith(MAGIC) or len(data) < start + _NONCE:
            raise DecryptionError
        nonce, body = data[start : start + _NONCE], data[start + _NONCE :]
        try:
            return self._aead.decrypt(nonce, body, place.encode())
        except InvalidTag:
            raise DecryptionError from None

    def encrypt_text(self, value: str, place: str) -> str:
        return TEXT_PREFIX + base64.b64encode(self.encrypt(value.encode(), place)).decode()

    def decrypt_text(self, value: str, place: str) -> str:
        if not value.startswith(TEXT_PREFIX):
            raise DecryptionError
        return self.decrypt(base64.b64decode(value.removeprefix(TEXT_PREFIX)), place).decode()


def cipher_of(settings: Settings, purpose: str) -> Cipher:
    return Cipher(bytes.fromhex(settings.encryption_key.get_secret_value()), purpose)


def panel_cipher(settings: Settings) -> Cipher:
    return cipher_of(settings, "panel")
