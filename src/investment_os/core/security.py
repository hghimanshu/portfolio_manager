"""Security utilities: field encryption and Telegram allowlist enforcement."""

from cryptography.fernet import Fernet, InvalidToken


class SecurityConfigError(RuntimeError):
    """Raised when mandatory security configuration is missing or invalid."""


class FieldEncryptor:
    """Symmetric Fernet encryption for sensitive database fields."""

    def __init__(self, key: str) -> None:
        if not key:
            raise SecurityConfigError("FIELD_ENCRYPTION_KEY must be set to encrypt/decrypt data.")
        try:
            self._fernet = Fernet(key.encode("utf-8"))
        except Exception as exc:
            raise SecurityConfigError("Invalid FIELD_ENCRYPTION_KEY format.") from exc

    @staticmethod
    def generate_key() -> str:
        """Generate a new URL-safe base64-encoded 32-byte Fernet key."""
        return Fernet.generate_key().decode("utf-8")

    def encrypt(self, plaintext: str) -> str:
        """Encrypt a UTF-8 string into a Fernet token string."""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, token: str) -> str:
        """Decrypt a Fernet token string back into UTF-8 plaintext."""
        try:
            return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise SecurityConfigError("Failed to decrypt field: invalid token or key.") from exc


def validate_allowlist_non_empty(allowed_ids: set[int]) -> None:
    """Fail closed if no authorised Telegram user IDs are configured."""
    if not allowed_ids:
        raise SecurityConfigError(
            "TELEGRAM_ALLOWED_USER_IDS is empty. Refusing to start Telegram interface (fail-closed)."
        )


def is_user_authorized(user_id: int | None, allowed_ids: set[int]) -> bool:
    """Return True iff user_id is present and in the non-empty allowlist."""
    if user_id is None or not allowed_ids:
        return False
    return user_id in allowed_ids
