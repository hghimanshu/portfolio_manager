"""Interactive Tabbed Card UI for Investment OS Telegram AI responses.

Converts LLM replies into crisp, mobile-friendly tabbed cards:
  [● 📌 Summary]  [📊 Numbers]  [✅ Next Steps]
Tapping any tab edits the message in-place so users never face a 40-line wall of text.
"""

from __future__ import annotations

import contextlib
import json
import re
import uuid
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from redis.exceptions import RedisError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from investment_os.bot.formatting import DIVIDER, esc, llm_to_html


class MetricRow(BaseModel):
    label: str
    value: str


class TabbedAnswer(BaseModel):
    title: str = "💠 Investment OS"
    tldr: str = ""
    summary_bullets: list[str] = Field(default_factory=list)
    metrics: list[MetricRow] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    tab_labels: dict[str, str] = Field(default_factory=dict)


class TabCardStore:
    """Short-lived Redis/in-memory store for interactive Telegram tabbed AI cards."""

    def __init__(self, redis_client: Any = None, ttl_seconds: int = 7200) -> None:
        self._redis = redis_client
        self._ttl = ttl_seconds
        self._local: dict[str, str] = {}

    def _key(self, card_id: str) -> str:
        return f"investment_os:tab_card:{card_id}"

    def save(self, card: TabbedAnswer) -> str:
        card_id = uuid.uuid4().hex[:10]
        raw = card.model_dump_json()
        if self._redis is not None:
            with contextlib.suppress(RedisError, OSError):
                self._redis.set(self._key(card_id), raw, ex=self._ttl)
                return card_id
        # Keep in-memory fallback bounded
        if len(self._local) > 200:
            self._local.pop(next(iter(self._local)))
        self._local[card_id] = raw
        return card_id

    def get(self, card_id: str) -> TabbedAnswer | None:
        raw: str | None = None
        if self._redis is not None:
            with contextlib.suppress(RedisError, OSError):
                val = self._redis.get(self._key(card_id))
                if val:
                    raw = val.decode("utf-8") if isinstance(val, bytes) else str(val)
        if raw is None:
            raw = self._local.get(card_id)
        if not raw:
            return None
        try:
            return TabbedAnswer.model_validate_json(raw)
        except (ValidationError, ValueError):
            return None


def _extract_partial_json_fields(text: str) -> TabbedAnswer | None:
    """Recover clean fields if an LLM JSON response was truncated before the closing brace."""
    title_m = re.search(r'"title"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    tldr_m = re.search(r'"tldr"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    if not (title_m or tldr_m):
        return None

    def _unescape(s: str) -> str:
        return s.replace('\\"', '"').replace("\\n", " ").strip()

    def _extract_string_array(key: str) -> list[str]:
        m = re.search(rf'"{key}"\s*:\s*\[([^\]]*)', text)
        if not m:
            return []
        return [_unescape(item) for item in re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))[:5] if item.strip()]

    metrics: list[MetricRow] = []
    m_block = re.search(r'"metrics"\s*:\s*\[([^\]]*)', text)
    if m_block:
        for lbl, val in re.findall(
            r'"label"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"value"\s*:\s*"((?:[^"\\]|\\.)*)"',
            m_block.group(1),
        )[:6]:
            metrics.append(MetricRow(label=_unescape(lbl), value=_unescape(val)))

    return TabbedAnswer(
        title=_unescape(title_m.group(1))[:60] if title_m else "💬 Investment OS",
        tldr=_unescape(tldr_m.group(1)) if tldr_m else "",
        summary_bullets=_extract_string_array("summary_bullets"),
        metrics=metrics,
        next_steps=_extract_string_array("next_steps"),
    )


def parse_tabbed_answer(raw_text: str) -> TabbedAnswer:
    """Parse structured JSON from the LLM, or auto-format plain text into crisp short bullets."""
    # Strip markdown code fences (```json ... ```) cleanly
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE).strip()
    match = re.search(r"\{[\s\S]*\}", cleaned)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict) and (data.get("tldr") or data.get("summary_bullets")):
                metrics_raw = data.get("metrics") or []
                metrics: list[MetricRow] = []
                for m in metrics_raw[:6]:
                    if isinstance(m, dict) and m.get("label") and m.get("value") is not None:
                        metrics.append(MetricRow(label=str(m["label"]), value=str(m["value"])))
                return TabbedAnswer(
                    title=str(data.get("title") or "💬 Investment OS").strip()[:60],
                    tldr=str(data.get("tldr") or "").strip(),
                    summary_bullets=[str(b).strip() for b in (data.get("summary_bullets") or [])[:5] if str(b).strip()],
                    metrics=metrics,
                    next_steps=[str(s).strip() for s in (data.get("next_steps") or [])[:5] if str(s).strip()],
                )
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

    # Recover cleanly if JSON was truncated mid-stream (never leak raw JSON into Telegram!)
    if '"title"' in cleaned or '"tldr"' in cleaned or cleaned.startswith("{"):
        recovered = _extract_partial_json_fields(cleaned)
        if recovered is not None:
            return recovered

    # Fallback: split plain text into concise scannable lines (never a 40-line wall)
    lines = [
        re.sub(r"^\s*[\*\-•\d\.]+\s*", "", ln).strip()
        for ln in cleaned.splitlines()
        if ln.strip()
    ]
    if len(lines) == 1 and len(lines[0]) > 140:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", lines[0]) if s.strip()]
        tldr = sentences[0]
        bullets = sentences[1:5]
    else:
        tldr = lines[0] if lines else "Here is what I found."
        bullets = lines[1:5]

    return TabbedAnswer(
        title="💬 Investment OS",
        tldr=tldr,
        summary_bullets=bullets,
    )


def render_tabbed_card(
    card: TabbedAnswer,
    card_id: str,
    active_tab: str = "summary",
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Render a single active tab of a TabbedAnswer + interactive tab switcher buttons."""
    lbl_summary = card.tab_labels.get("summary", "📌 Summary")
    lbl_numbers = card.tab_labels.get("numbers", "📊 Numbers")
    lbl_steps = card.tab_labels.get("steps", "✅ Next Steps")

    available_tabs: list[tuple[str, str]] = [("summary", lbl_summary)]
    if card.metrics:
        available_tabs.append(("numbers", lbl_numbers))
    if card.next_steps:
        available_tabs.append(("steps", lbl_steps))

    valid_keys = {k for k, _ in available_tabs}
    if active_tab not in valid_keys:
        active_tab = "summary"

    title_html = esc(card.title)
    if active_tab == "summary":
        body_parts: list[str] = []
        if card.tldr:
            body_parts.append(llm_to_html(card.tldr))
        if card.summary_bullets:
            body_parts.append("\n".join(f"• {llm_to_html(b)}" for b in card.summary_bullets))
        header = f"<b>{title_html}</b>"
        body = "\n\n".join(body_parts) or "<i>No summary details.</i>"

    elif active_tab == "numbers":
        header = f"<b>{title_html}</b>  ·  <i>{esc(lbl_numbers)}</i>"
        rows = [
            f"• <b>{esc(m.label)}:</b> <code>{esc(m.value)}</code>"
            for m in card.metrics
        ]
        body = "\n".join(rows) if rows else "<i>No breakdown available.</i>"

    else:  # steps
        header = f"<b>{title_html}</b>  ·  <i>{esc(lbl_steps)}</i>"
        rows = [
            f"<b>{i}.</b> {llm_to_html(step)}"
            for i, step in enumerate(card.next_steps, start=1)
        ]
        body = "\n".join(rows) if rows else "<i>No follow-up actions needed.</i>"

    msg = f"{header}\n{DIVIDER}\n{body}"

    if len(available_tabs) <= 1:
        return msg, None

    tab_buttons = [
        InlineKeyboardButton(
            f"● {label}" if key == active_tab else label,
            callback_data=f"tab:{card_id}:{key}",
        )
        for key, label in available_tabs
    ]
    return msg, InlineKeyboardMarkup([tab_buttons])
