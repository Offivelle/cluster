"""Password-based encryption for chat history and backups.

The key is derived from the password with scrypt and a random salt; data is
encrypted with Fernet (AES with an integrity check). The password is never
stored; a wrong password simply fails to decrypt.
"""

from __future__ import annotations

import base64
import os

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

SALT_BYTES = 16
_MAGIC = b"ORCHARD1"


def derive(password: str, salt: bytes) -> Fernet:
    if not password:
        raise ValueError("a password is needed")
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def seal(data: bytes, password: str) -> bytes:
    """Self-contained encrypted blob: magic, salt, then the token."""
    salt = os.urandom(SALT_BYTES)
    return _MAGIC + salt + derive(password, salt).encrypt(data)


def open_sealed(blob: bytes, password: str) -> bytes:
    if not blob.startswith(_MAGIC):
        raise ValueError("this is not an Offivelle Cluster backup")
    salt = blob[len(_MAGIC):len(_MAGIC) + SALT_BYTES]
    try:
        return derive(password, salt).decrypt(blob[len(_MAGIC) + SALT_BYTES:])
    except InvalidToken:
        raise ValueError("wrong password, or the file is damaged") from None
