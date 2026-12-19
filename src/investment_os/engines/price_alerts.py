"""Custom Price & FX Alert Engine (stored in user_preferences, checked by Celery).

Supports US stock price triggers (e.g. NVDA < 115, AAPL > 250) and USD/INR FX triggers
(USDINR > 86). Strictly uses Decimal arithmetic and 1-time deduplicated firing.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from investment_os.db.models import Alert, AlertSeverity, FxRate, MarketPrice, UserPreference

PREF_KEY = "custom_price_alerts"


class PriceAlertRule(BaseModel):
    id: str
    symbol: str  # e.g. NVDA, AAPL, USDINR
    operator: str  # "<" or ">"
    target: Decimal
    active: bool = True
    created_at: str
    triggered_at: str | None = None
    last_checked_price: Decimal | None = None


def _load_rules(db: Session) -> list[PriceAlertRule]:
    pref = db.query(UserPreference).filter_by(key=PREF_KEY).first()
    if pref is None or not isinstance(pref.value, dict):
        return []
    raw_items = pref.value.get("rules", [])
    return [PriceAlertRule.model_validate(item) for item in raw_items if isinstance(item, dict)]


def _save_rules(db: Session, rules: list[PriceAlertRule]) -> None:
    payload = {"rules": [r.model_dump(mode="json") for r in rules]}
    pref = db.query(UserPreference).filter_by(key=PREF_KEY).first()
    if pref is None:
        db.add(UserPreference(key=PREF_KEY, value=payload))
    else:
        pref.value = payload
    db.commit()


def add_price_alert(db: Session, symbol: str, operator: str, target: Decimal) -> PriceAlertRule:
    sym = symbol.strip().upper().replace("/", "")
    if operator not in ("<", ">"):
        raise ValueError("Operator must be '<' or '>'.")
    if target <= 0:
        raise ValueError("Target price must be positive.")

    rules = _load_rules(db)
    rule = PriceAlertRule(
        id=uuid.uuid4().hex[:6],
        symbol=sym,
        operator=operator,
        target=target.quantize(Decimal("0.01")),
        active=True,
        created_at=datetime.now(UTC).isoformat(),
    )
    rules.append(rule)
    _save_rules(db, rules)
    return rule


def list_price_alerts(db: Session, *, active_only: bool = True) -> list[PriceAlertRule]:
    rules = _load_rules(db)
    return [r for r in rules if (r.active or not active_only)]


def delete_price_alert(db: Session, rule_id: str) -> bool:
    rules = _load_rules(db)
    kept = [r for r in rules if r.id != rule_id.strip()]
    if len(kept) == len(rules):
        return False
    _save_rules(db, kept)
    return True


def parse_natural_price_alert(text: str) -> tuple[str, str, Decimal] | None:
    """Detect natural-language price/FX alerts like 'Alert me if NVDA drops below 115'."""
    low = text.lower().strip()
    if not any(w in low for w in ("alert me", "notify me", "ping me", "tell me when", "tell me if")):
        return None

    stop = {"me", "if", "when", "the", "my", "price", "stock", "of", "for", "is", "to"}
    pattern = re.compile(
        r"\b(usd/?inr|[a-z]{1,5})\b\s+(?:price\s+)?(drops? below|falls? below|below|under|<|rises? above|goes? above|crosses?|above|over|>)\s*[\$₹]?\s*([0-9]+(?:\.[0-9]+)?)"
    )
    for m in pattern.finditer(low):
        sym = m.group(1).upper().replace("/", "")
        if sym.lower() in stop:
            continue
        op_phrase = m.group(2)
        op = "<" if any(k in op_phrase for k in ("below", "under", "<")) else ">"
        try:
            target = Decimal(m.group(3))
        except InvalidOperation:
            continue
        return sym, op, target
    return None


def evaluate_price_alerts(db: Session) -> list[dict[str, Any]]:
    """Evaluate active custom alerts against latest verified prices/FX and fire 1-time alerts."""
    rules = _load_rules(db)
    fired: list[dict[str, Any]] = []
    changed = False
    now = datetime.now(UTC)

    for rule in rules:
        if not rule.active:
            continue
        current: Decimal | None = None
        if rule.symbol == "USDINR":
            fx = db.query(FxRate).filter_by(pair="USD/INR").order_by(FxRate.rate_date.desc()).first()
            if fx is not None:
                current = fx.rate
        else:
            px = (
                db.query(MarketPrice)
                .filter_by(ticker=rule.symbol)
                .order_by(MarketPrice.price_timestamp.desc())
                .first()
            )
            if px is not None:
                current = px.close

        if current is None:
            continue

        rule.last_checked_price = current
        hit = (current <= rule.target) if rule.operator == "<" else (current >= rule.target)
        if hit:
            rule.active = False
            rule.triggered_at = now.isoformat()
            changed = True
            unit = "₹" if rule.symbol == "USDINR" else "$"
            dedup_key = hashlib.sha256(f"PRICE_ALERT|{rule.id}|{rule.symbol}|{rule.target}".encode()).hexdigest()
            if db.query(Alert).filter_by(dedup_key=dedup_key).first() is None:
                db.add(
                    Alert(
                        dedup_key=dedup_key,
                        severity=AlertSeverity.HIGH,
                        alert_type="custom_price_alert",
                        ticker=None if rule.symbol == "USDINR" else rule.symbol,
                        title=f"Price Target Hit: {rule.symbol} {rule.operator} {unit}{rule.target}",
                        why_it_matters=f"Latest verified price for {rule.symbol} is {unit}{current:.2f} (trigger: {rule.operator} {unit}{rule.target}).",
                        action_required=f"Review {rule.symbol} and decide manually whether to act.",
                    )
                )
            fired.append(
                {
                    "id": rule.id,
                    "symbol": rule.symbol,
                    "operator": rule.operator,
                    "target": str(rule.target),
                    "current": str(current),
                }
            )

    if changed:
        _save_rules(db, rules)
    return fired
