"""Telegram allowlist enforcement and audit logging."""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from telegram import Update
from telegram.ext import ContextTypes

from investment_os.core.security import is_user_authorized
from investment_os.db.base import get_session_factory
from investment_os.db.models import AuditLog

logger = logging.getLogger(__name__)


def record_unauthorized_attempt(user_id: int | None, username: str | None, command: str) -> None:
    """Persist an audit log entry for an unauthorised Telegram access attempt."""
    try:
        session_factory = get_session_factory()
        with session_factory() as db:
            db.add(
                AuditLog(
                    actor=f"unauthorized:{user_id}",
                    action="telegram_access_denied",
                    entity_type="telegram_bot",
                    entity_id=str(user_id),
                    details={"username": username, "command": command[:120]},
                )
            )
            db.commit()
    except Exception:
        logger.exception("Failed to write unauthorized Telegram attempt to audit_logs.")


def require_authorized_user(
    allowed_ids: set[int],
    audit_fn: Callable[[int | None, str | None, str], None] = record_unauthorized_attempt,
):
    """Decorator enforcing Telegram user allowlist on every command/message handler."""

    def decorator(
        handler: Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[Any]],
    ) -> Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[Any]]:
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Any:
            user = update.effective_user
            user_id = user.id if user else None
            username = user.username if user else None

            if not is_user_authorized(user_id, allowed_ids):
                text = update.effective_message.text if update.effective_message else ""
                logger.warning(
                    "Blocked unauthorized Telegram user",
                    extra={"actor": f"unauthorized:{user_id}"},
                )
                audit_fn(user_id, username, text or "<non-text>")
                return None

            return await handler(update, context)

        return wrapper

    return decorator
