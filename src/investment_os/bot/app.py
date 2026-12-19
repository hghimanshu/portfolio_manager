"""Telegram Bot application entrypoint."""

import logging

import redis
from telegram.error import NetworkError, TimedOut
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

from investment_os.bot.handlers.core import build_core_handlers
from investment_os.bot.handlers.intelligence import (
    build_callback_handler,
    build_document_upload_handler,
    build_intelligence_handlers,
)
from investment_os.bot.handlers.phase9 import build_phase9_handlers
from investment_os.bot.handlers.pro_tools import build_pro_tools_handlers
from investment_os.bot.handlers.v3_tools import build_v3_handlers
from investment_os.bot.middleware import require_authorized_user
from investment_os.bot.tab_ui import TabCardStore
from investment_os.core.config import Settings, get_settings
from investment_os.core.logging import configure_logging
from investment_os.core.security import SecurityConfigError, validate_allowlist_non_empty
from investment_os.db.base import get_session_factory

logger = logging.getLogger(__name__)


async def _bot_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log Telegram network/handler errors cleanly without crashing polling."""
    err = context.error
    if isinstance(err, (NetworkError, TimedOut)):
        logger.warning("Transient Telegram network error: %s", err)
        return
    logger.exception("Unhandled Telegram bot error: %s", err)


def create_bot_application(settings: Settings) -> Application:
    """Build the Telegram Application with fail-closed allowlist enforcement."""
    validate_allowlist_non_empty(settings.allowed_telegram_user_ids)
    if not settings.telegram_bot_token:
        raise SecurityConfigError("TELEGRAM_BOT_TOKEN must be set.")

    try:
        r_client = redis.from_url(settings.redis_url, socket_connect_timeout=2)
    except (redis.RedisError, OSError):
        r_client = None

    req = HTTPXRequest(
        http_version="1.1",
        connect_timeout=15.0,
        read_timeout=30.0,
        write_timeout=30.0,
        pool_timeout=10.0,
    )
    get_updates_req = HTTPXRequest(
        http_version="1.1",
        connect_timeout=15.0,
        read_timeout=35.0,
        write_timeout=30.0,
        pool_timeout=10.0,
    )
    app = (
        Application.builder()
        .token(settings.telegram_bot_token)
        .request(req)
        .get_updates_request(get_updates_req)
        .build()
    )
    guard = require_authorized_user(settings.allowed_telegram_user_ids)
    session_factory = get_session_factory()
    tab_store = TabCardStore(redis_client=r_client)
    handlers = {
        **build_core_handlers(session_factory, redis_client=r_client),
        **build_intelligence_handlers(session_factory, redis_client=r_client, tab_store=tab_store),
        **build_phase9_handlers(session_factory),
        **build_pro_tools_handlers(session_factory),
        **build_v3_handlers(session_factory, redis_client=r_client, tab_store=tab_store),
    }

    for cmd_name, fn in handlers.items():
        app.add_handler(CommandHandler(cmd_name, guard(fn)))

    app.add_handler(
        MessageHandler(
            filters.Document.ALL,
            guard(build_document_upload_handler(session_factory)),
        )
    )
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            guard(handlers["ask"]),
        )
    )
    app.add_handler(
        CallbackQueryHandler(
            guard(build_callback_handler(session_factory, redis_client=r_client, tab_store=tab_store))
        )
    )

    app.add_error_handler(_bot_error_handler)
    return app


def main() -> None:
    """Start Telegram bot via long polling."""
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info("Starting Investment OS Telegram Bot...")
    app = create_bot_application(settings)
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
