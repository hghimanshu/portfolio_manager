"""Tests for Telegram bot allowlist middleware and core handlers."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from investment_os.bot.app import create_bot_application
from investment_os.bot.handlers.core import build_core_handlers
from investment_os.bot.middleware import require_authorized_user
from investment_os.core.config import Settings
from investment_os.core.pause import PauseController
from investment_os.core.security import SecurityConfigError
from investment_os.db.models import AuditLog


def _fake_update(user_id: int, text: str = "/start"):
    msg = SimpleNamespace(text=text, reply_text=AsyncMock())
    user = SimpleNamespace(id=user_id, username=f"user_{user_id}")
    return SimpleNamespace(effective_user=user, effective_message=msg)


def test_bot_refuses_to_start_with_empty_allowlist():
    s = Settings(TELEGRAM_BOT_TOKEN="123:fake", TELEGRAM_ALLOWED_USER_IDS="")
    with pytest.raises(SecurityConfigError):
        create_bot_application(s)


@pytest.mark.asyncio
async def test_unauthorized_user_is_blocked_and_audited(db_session_factory):
    handlers = build_core_handlers(db_session_factory, redis_client=None)
    audit_calls = []

    def fake_audit(uid, uname, cmd):
        audit_calls.append((uid, uname, cmd))
        with db_session_factory() as db:
            db.add(
                AuditLog(
                    actor=f"unauthorized:{uid}",
                    action="telegram_access_denied",
                    entity_type="telegram_bot",
                    entity_id=str(uid),
                    details={"username": uname, "command": cmd},
                )
            )
            db.commit()

    guarded = require_authorized_user({111}, audit_fn=fake_audit)(handlers["start"])
    update = _fake_update(999, "/start")
    await guarded(update, None)

    update.effective_message.reply_text.assert_not_awaited()
    assert len(audit_calls) == 1
    assert audit_calls[0][0] == 999


@pytest.mark.asyncio
async def test_authorized_user_can_start_and_toggle_pause(db_session_factory):
    handlers = build_core_handlers(db_session_factory, redis_client=None)
    guard = require_authorized_user({111})

    update_start = _fake_update(111, "/start")
    await guard(handlers["start"])(update_start, None)
    reply_start = update_start.effective_message.reply_text.call_args[0][0]
    assert "Investment OS" in reply_start and "ACTIVE" in reply_start
    assert "Zero Trading Permissions" in reply_start

    update_pause = _fake_update(111, "/pause_all")
    await guard(handlers["pause_all"])(update_pause, None)
    with db_session_factory() as db:
        assert PauseController(db=db).is_global_paused() is True

    update_resume = _fake_update(111, "/resume_all")
    await guard(handlers["resume_all"])(update_resume, None)
    with db_session_factory() as db:
        assert PauseController(db=db).is_global_paused() is False
