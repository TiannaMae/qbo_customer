from cryptography.fernet import Fernet

from hub.config import settings

_fernet = Fernet(settings.encryption_key.encode())


def encrypt(plaintext: str) -> bytes:
    return _fernet.encrypt(plaintext.encode())


def decrypt(ciphertext: bytes) -> str:
    return _fernet.decrypt(ciphertext).decode()
