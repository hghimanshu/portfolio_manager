"""Synchronous Telegram push helper for Celery Beat scheduled reports & alerts."""

from __future__ import annotations

import logging

import httpx

from investment_os.core.config import Settings

logger = logging.getLogger(__name__)


def send_telegram_to_allowed_users(
    text: str,
    settings: Settings,
    parse_mode: str | None = "HTML",
    transport: httpx.BaseTransport | None = None,
) -> int:
    """Send a Telegram message to all allowlisted user IDs (never sends if token/ids empty)."""
    if not settings.telegram_bot_token or not settings.allowed_telegram_user_ids:
        return 0

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    sent = 0
    with httpx.Client(transport=transport, timeout=20.0) as client:
        for chat_id in sorted(settings.allowed_telegram_user_ids):
            payload: dict[str, object] = {"chat_id": chat_id, "text": text}
            if parse_mode:
                payload["parse_mode"] = parse_mode
            try:
                resp = client.post(url, json=payload)
                if resp.status_code == 200:
                    sent += 1
                else:
                    logger.warning("Telegram push failed (%s): %s", resp.status_code, resp.text[:150])
            except httpx.HTTPError as exc:
                logger.warning("Telegram push network error: %s", exc)
    return sent
