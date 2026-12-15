"""Modern, clean Telegram HTML formatting helpers & persistent 4-button menu."""

from __future__ import annotations

import html
import re
from decimal import Decimal

from telegram import ReplyKeyboardMarkup

DIVIDER = "──────────────────"

# Persistent 4-button bottom menu labels
BTN_PORTFOLIO = "📊 My Portfolio"
BTN_INSIGHTS = "💡 Insights & Risk"
BTN_TAX = "🧾 Tax & Filing"
BTN_ASK_AI = "💬 Ask AI"

MAIN_MENU_KEYBOARD = ReplyKeyboardMarkup(
    [
        [BTN_PORTFOLIO, BTN_INSIGHTS],
        [BTN_TAX, BTN_ASK_AI],
    ],
    resize_keyboard=True,
    is_persistent=True,
    input_field_placeholder="Ask anything about your portfolio or tax...",
)


def esc(val: object) -> str:
    return html.escape(str(val))


def llm_to_html(text: str) -> str:
    """Escape HTML safely, then convert Markdown bold/bullets into clean Telegram HTML."""
    safe = html.escape(text.strip())
    safe = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", safe)
    safe = re.sub(r"(?m)^\s*[\*\-]\s+", "• ", safe)
    return safe


def section(title: str, body: str | list[str]) -> str:
    """Render a clean typographic section without heavy Telegram quote boxes."""
    content = "\n".join(body) if isinstance(body, list) else body
    return f"<b>{title}</b>\n{content}"


def insight_callout(text: str) -> str:
    """Render a crisp plain-English takeaway callout."""
    return f"💡 <b>Key Insight</b>\n{text}"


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
