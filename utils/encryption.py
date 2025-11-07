import base64
import logging
import os
import threading
from abc import ABC, abstractmethod
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, hmac, padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.hazmat.primitives import constant_time
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding, rsa
from cryptography.hazmat.primitives.asymmetric import utils as asym_utils

from werkzeug.security import generate_password_hash, check_password_hash

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class SingletonMeta(type):
    """
    Thread-safe implementation of Singleton.
    """
    _instances = {}
    _lock: threading.Lock = threading.Lock()

    def __call__(cls, *args, **kwargs):
        # Double-checked locking pattern
        if cls not in cls._instances:
            with cls._lock:
                if cls not in cls._instances:
                    instance = super().__call__(*args, **kwargs)
                    cls._instances[cls] = instance
        return cls._instances[cls]


class EncryptionKeyManager(metaclass=SingletonMeta):
    """
    Singleton class to manage encryption keys securely.
    Supports key loading, rotation, and retrieval.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._symmetric_key: Optional[bytes] = None
        self._private_key = None
        self._public_key = None
        self._load_keys()

    def _load_keys(self):
        """
        Load keys from environment variables or secure storage.
        For demo purposes, keys are loaded from environment variables.
        """
        with self._lock:
            try:
                sym_key_b64 = os.getenv("CARPOOL_SYMMETRIC_KEY")
                if sym_key_b64:
                    self._symmetric_key = base64.b64decode(sym_key_b64)
                    if len(self._symmetric_key) not in (16, 24, 32):
                        raise ValueError("Invalid symmetric key length")
                else:
                    raise ValueError("Symmetric key not found in environment")

                private_key_pem = os.getenv("CARPOOL_PRIVATE_KEY_PEM")
                public_key_pem = os.getenv("CARPOOL_PUBLIC_KEY_PEM")
                if private_key_pem and public_key_pem:
                    self._private_key = serialization.load_pem_private_key(
                        private_key_pem.encode("utf-8"),
                        password=None,
                        backend=default_backend(),
                    )
                    self._public_key = serialization.load_pem_public_key(
                        public_key_pem.encode("utf-8"),
                        backend=default_backend(),
                    )
                else:
                    logger.warning("Asymmetric keys not found in environment; asymmetric encryption disabled")
            except Exception as e:
                logger.error(f"Failed to load encryption keys: {e}")
                raise

    def get_symmetric_key(self) -> bytes:
        with self._lock:
            if not self._symmetric_key:
                raise RuntimeError("Symmetric key not loaded")
            return self._symmetric_key

    def get_private_key(self):
        with self._lock:
            if not self._private_key:
                raise RuntimeError("Private key not loaded")
            return self._private_key

    def get_public_key(self):
        with self._lock:
            if not self._public_key:
                raise RuntimeError("Public key not loaded")
            return self._public_key

    def rotate_symmetric_key(self, new_key_b64: str):
        """
        Rotate symmetric key securely.
        """
        with self._lock:
            new_key = base64.b64decode(new_key_b64)
            if len(new_key) not in (16, 24, 32):
                raise ValueError("Invalid new symmetric key length")
            self._symmetric_key = new_key
            logger.info("Symmetric key rotated successfully")

    def rotate_asymmetric_keys(self, new_private_pem: str, new_public_pem: str):
        """
        Rotate asymmetric keys securely.
        """
        with self._lock:
            new_private_key = serialization.load_pem_private_key(
                new_private_pem.encode("utf-8"),
                password=None,
                backend=default_backend(),
            )
            new_public_key = serialization.load_pem_public_key(
                new_public_pem.encode("utf-8"),
                backend=default_backend(),
            )
            self._private_key = new_private_key
            self._public_key = new_public_key
            logger.info("Asymmetric keys rotated successfully")


class EncryptionStrategy(ABC):
    """
    Abstract base class for encryption strategies.
    """

    @abstractmethod
    def encrypt(self, plaintext: bytes) -> bytes:
        pass

    @abstractmethod
    def decrypt(self, ciphertext: bytes) -> bytes:
        pass


class AESEncryptionStrategy(EncryptionStrategy):
    """
    AES-GCM encryption strategy for symmetric encryption.
    """

    def __init__(self, key: bytes):
        if len(key) not in (16, 24, 32):
            raise ValueError("AES key must be 128, 192, or 256 bits")
        self._key = key

    def encrypt(self, plaintext: bytes) -> bytes:
        try:
            iv = os.urandom(12)  # 96-bit nonce for GCM
            encryptor = Cipher(
                algorithms.AES(self._key),
                modes.GCM(iv),
                backend=default_backend(),
            ).encryptor()
            ciphertext = encryptor.update(plaintext) + encryptor.finalize()
            return iv + encryptor.tag + ciphertext
        except Exception as e:
            logger.error(f"AES encryption failed: {e}")
            raise

    def decrypt(self, ciphertext: bytes) -> bytes:
        try:
            if len(ciphertext) < 28:
                raise ValueError("Ciphertext too short for AES-GCM")
            iv = ciphertext[:12]
            tag = ciphertext[12:28]
            actual_ciphertext = ciphertext[28:]
            decryptor = Cipher(
                algorithms.AES(self._key),
                modes.GCM(iv, tag),
                backend=default_backend(),
            ).decryptor()
            plaintext = decryptor.update(actual_ciphertext) + decryptor.finalize()
            return plaintext
        except InvalidTag:
            logger.warning("AES decryption failed due to invalid authentication tag")
            raise
        except Exception as e:
            logger.error(f"AES decryption failed: {e}")
            raise


class PasswordHasher:
    """
    Provides secure password hashing and verification using PBKDF2.
    """

    @staticmethod
    def hash_password(password: str) -> str:
        if not password:
            raise ValueError("Password must not be empty")
        # Using werkzeug's generate_password_hash with pbkdf2:sha256
        return generate_password_hash(password, method="pbkdf2:sha256", salt_length=16)

    @staticmethod
    def verify_password(stored_hash: str, password: str) -> bool:
        if not stored_hash or not password:
            return False
        return check_password_hash(stored_hash, password)


class RSAEncryptionStrategy(EncryptionStrategy):
    """
    RSA encryption strategy for asymmetric encryption.
    Supports OAEP padding with SHA256.
    """

    def __init__(self, public_key, private_key=None):
        self._public_key = public_key
        self._private_key = private_key

    def encrypt(self, plaintext: bytes) -> bytes:
        if not self._public_key:
            raise RuntimeError("Public key not available for encryption")
        try:
            ciphertext = self._public_key.encrypt(
                plaintext,
                asym_padding.OAEP(
                    mgf=asym_padding.MGF1(algorithm=hashes.SHA256()),
                    algorithm=hashes.SHA256(),
                    label=None,
                ),
            )
            return ciphertext
        except Exception as e:
            logger.error(f"RSA encryption failed: {e}")
            raise

    def decrypt(self, ciphertext: bytes) -> bytes:
        if not self._private_key:
            raise RuntimeError("Private key not available for decryption")
        try:
            plaintext = self._private_key.decrypt(
                ciphertext,
                asym_padding.OAEP(
                    mgf=asym_padding.MGF1(algorithm=hashes.SHA256()),
                    algorithm=hashes.SHA256(),
                    label=None,
                ),
            )
            return plaintext
        except Exception as e:
            logger.error(f"RSA decryption failed: {e}")
            raise


class EncryptionFacade:
    """
    Facade to abstract cryptographic operations.
    Supports pluggable encryption algorithms via strategy pattern.
    """

    def __init__(self):
        self._key_manager = EncryptionKeyManager()
        self._symmetric_strategy = AESEncryptionStrategy(self._key_manager.get_symmetric_key())
        # Asymmetric strategy is optional; may be None if keys not loaded
        try:
            self._asymmetric_strategy = RSAEncryptionStrategy(
                self._key_manager.get_public_key(),
                self._key_manager.get_private_key(),
            )
        except RuntimeError:
            self._asymmetric_strategy = None

    def encrypt_password(self, password: str) -> str:
        """
        Hash password securely for storage.
        """
        return PasswordHasher.hash_password(password)

    def verify_password(self, stored_hash: str, password: str) -> bool:
        """
        Verify password against stored hash.
        """
        return PasswordHasher.verify_password(stored_hash, password)

    def encrypt_data_symmetric(self, data: bytes) -> bytes:
        """
        Encrypt data using symmetric AES-GCM.
        """
        return self._symmetric_strategy.encrypt(data)

    def decrypt_data_symmetric(self, encrypted_data: bytes) -> bytes:
        """
        Decrypt data using symmetric AES-GCM.
        """
        return self._symmetric_strategy.decrypt(encrypted_data)

    def encrypt_data_asymmetric(self, data: bytes) -> bytes:
        """
        Encrypt data using asymmetric RSA.
        """
        if not self._asymmetric_strategy:
            raise RuntimeError("Asymmetric encryption not configured")
        return self._asymmetric_strategy.encrypt(data)

    def decrypt_data_asymmetric(self, encrypted_data: bytes) -> bytes:
        """
        Decrypt data using asymmetric RSA.
        """
        if not self._asymmetric_strategy:
            raise RuntimeError("Asymmetric decryption not configured")
        return self._asymmetric_strategy.decrypt(encrypted_data)

    def rotate_symmetric_key(self, new_key_b64: str):
        """
        Rotate symmetric key and update strategy.
        """
        self._key_manager.rotate_symmetric_key(new_key_b64)
        self._symmetric_strategy = AESEncryptionStrategy(self._key_manager.get_symmetric_key())

    def rotate_asymmetric_keys(self, new_private_pem: str, new_public_pem: str):
        """
        Rotate asymmetric keys and update strategy.
        """
        self._key_manager.rotate_asymmetric_keys(new_private_pem, new_public_pem)
        self._asymmetric_strategy = RSAEncryptionStrategy(
            self._key_manager.get_public_key(),
            self._key_manager.get_private_key(),
        )