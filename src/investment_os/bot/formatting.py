"""Visual formatting helpers for engaging Telegram HTML messages."""

from __future__ import annotations

import html
import re
from decimal import Decimal

DIVIDER = "━━━━━━━━━━━━━━━━━━"


def esc(val: object) -> str:
    return html.escape(str(val))


def llm_to_html(text: str) -> str:
    """Escape HTML safely, then convert Markdown **bold** into Telegram <b>bold</b>."""
    safe = html.escape(text.strip())
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", safe)


def progress_bar(pct: Decimal | float, width: int = 10) -> str:
    """Render a crisp Unicode progress bar for percentages (0-100+)."""
    clamped = max(0.0, min(100.0, float(pct)))
    filled = round((clamped / 100.0) * width)
    return "█" * filled + "░" * (width - filled)


def pnl_badge(val: Decimal | None) -> str:
    if val is None:
        return "⚪ —"
    icon = "🟢" if val >= 0 else "🔴"
    return f"{icon} <code>${val:+,.2f}</code>"
