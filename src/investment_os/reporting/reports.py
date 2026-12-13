"""Visually formatted Telegram HTML Daily & Weekly report builders and deduplicated alert dispatcher."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from investment_os.bot.formatting import DIVIDER, esc, pnl_badge, progress_bar
from investment_os.core.pause import PauseController
from investment_os.db.models import (
    Alert,
    DataIssue,
    DataIssueStatus,
    FxRate,
    Holding,
    InvestorProfile,
    NewsEvent,
    PortfolioSnapshot,
    Recommendation,
    TaxRule,
    Transaction,
    WatchlistItem,
)
from investment_os.engines.portfolio import compute_provisional_xirr, reconcile_latest_snapshot
from investment_os.engines.risk import evaluate_diversification, evaluate_portfolio_risk
from investment_os.providers.freshness import check_data_freshness


def build_daily_report(db: Session) -> str:
    """Build crisp, scannable HTML Daily Report from verified DB records only."""
    summary = reconcile_latest_snapshot(db, persist_findings=False)
    xirr = compute_provisional_xirr(db)
    risk = evaluate_portfolio_risk(db)
    freshness = check_data_freshness(db)
    active_recs = db.query(Recommendation).filter_by(status="active").all()
    recent_news = db.query(NewsEvent).order_by(NewsEvent.event_timestamp.desc()).limit(3).all()
    open_issues = db.query(DataIssue).filter_by(status=DataIssueStatus.OPEN).count()
    fx = db.query(FxRate).filter_by(pair="USD/INR").order_by(FxRate.rate_date.desc()).first()

    now_str = datetime.now(UTC).strftime("%d %b %Y · %H:%M UTC")
    if summary.snapshot_available and summary.total_market_value_usd is not None:
        inr_str = (
            f" (<code>₹{(summary.total_market_value_usd * fx.rate).quantize(Decimal(1)):,}</code>)"
            if fx
            else ""
        )
        xirr_line = (
            f"📈 <b>XIRR (Provisional):</b> <code>{xirr.xirr_pct:+.2f}% p.a.</code> · <i>Bank XIRR: {summary.xirr_status}</i>"
            if xirr.status == "PROVISIONAL" and xirr.xirr_pct is not None
            else f"📈 <b>XIRR:</b> <code>{summary.xirr_status}</code>"
        )
        port_block = (
            "<blockquote>"
            f"💵 <b>Value ({summary.snapshot_date}):</b> <code>${summary.total_market_value_usd:,.2f}</code>{inr_str}\n"
            f"💼 <b>Positions:</b> <code>{summary.positions_count}</code>  |  <b>Largest:</b> <code>{risk.largest_position_ticker}</code> (<code>{risk.largest_position_pct}%</code>)\n"
            f"{xirr_line}"
            "</blockquote>"
        )
    else:
        port_block = "<blockquote>No live holdings snapshot imported yet.</blockquote>"

    risk_block = (
        "<blockquote>"
        + "\n".join(f"⚠️ <b>[{w.severity}]</b> {esc(w.message)}" for w in risk.warnings[:3])
        + "</blockquote>"
        if risk.warnings
        else "<blockquote>✅ No active risk warnings.</blockquote>"
    )

    sig_block = (
        "<blockquote>"
        + "\n".join(
            f"⭐ <b>{r.action.value} {r.ticker}</b> @ <code>${r.verified_price_usd}</code> ({r.confidence})"
            for r in active_recs[:4]
        )
        + "</blockquote>"
        if active_recs
        else "<blockquote>No formal signals active · Tap /discover for ideas.</blockquote>"
    )

    news_block = (
        "<blockquote>"
        + "\n".join(
            f'• <b>[{esc(n.ticker or "MACRO")}]</b> <a href="{esc(n.source_url)}">{esc(n.headline[:95])}</a>'
            for n in recent_news
        )
        + "</blockquote>"
        if recent_news
        else "<blockquote>No recent news cached · Run /sync_market.</blockquote>"
    )

    return (
        f"☀️ <b>INVESTMENT OS — DAILY REPORT</b>\n"
        f"🗓️ <i>{now_str}</i>\n"
        f"{DIVIDER}\n\n"
        f"📊 <b>Portfolio Pulse</b>\n{port_block}\n\n"
        f"🛡️ <b>Risk Radar</b>\n{risk_block}\n\n"
        f"🎯 <b>Signals</b>\n{sig_block}\n\n"
        f"📰 <b>Top Holdings News</b>\n{news_block}\n\n"
        f"{DIVIDER}\n"
        f"📋 <i>Issues: {open_issues} · Stale/Missing prices: {freshness.has_stale_or_missing}</i>\n"
        "<i>Research only · Execute all trades manually.</i>"
    )


def build_weekly_report(db: Session) -> str:
    """Build crisp, visually grouped 14-section HTML Weekly Report."""
    summary = reconcile_latest_snapshot(db, persist_findings=False)
    xirr = compute_provisional_xirr(db)
    risk = evaluate_portfolio_risk(db)
    div = evaluate_diversification(db)
    freshness = check_data_freshness(db)
    active_recs = db.query(Recommendation).filter_by(status="active").all()
    watchlist = db.query(WatchlistItem).all()
    tax_rules = db.query(TaxRule).filter_by(financial_year="FY2026-27").all()
    txns_count = db.query(Transaction).count()
    goal_row = db.query(InvestorProfile).filter_by(field_key="investment_goal").first()
    open_issues = db.query(DataIssue).filter_by(status=DataIssueStatus.OPEN).count()
    fx = db.query(FxRate).filter_by(pair="USD/INR").order_by(FxRate.rate_date.desc()).first()

    latest_snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    holdings = (
        db.query(Holding).filter_by(snapshot_id=latest_snap.id).order_by(Holding.market_value_usd.desc()).all()
        if latest_snap
        else []
    )

    with_pnl = [h for h in holdings if h.unrealised_pnl_usd is not None]
    best = max(with_pnl, key=lambda h: h.unrealised_pnl_usd or Decimal(0)) if with_pnl else None
    worst = min(with_pnl, key=lambda h: h.unrealised_pnl_usd or Decimal(0)) if with_pnl else None

    goal_text = "₹5 Cr by 2030"
    if goal_row and goal_row.field_value.get("target_inr"):
        goal_text = f"₹{goal_row.field_value['target_inr']:,} by {goal_row.field_value.get('target_year')}"

    # Compact top-5 + remaining count so message stays clean & scannable on mobile
    holding_lines = [
        f"• <b>{h.ticker:<5}</b> <code>${h.market_value_usd:,.0f}</code>  {pnl_badge(h.unrealised_pnl_usd)}"
        for h in holdings[:6]
    ]
    if len(holdings) > 6:
        holding_lines.append(f"<i>…+{len(holdings) - 6} more (see /holdings)</i>")

    xirr_txt = (
        f"<code>{xirr.xirr_pct:+.2f}% p.a.</code> (PROVISIONAL trade-only)"
        if xirr.status == "PROVISIONAL" and xirr.xirr_pct is not None
        else f"<code>{summary.xirr_status}</code>"
    )
    inr_goal_bar = ""
    if fx and summary.total_market_value_usd:
        inr_val = (summary.total_market_value_usd * fx.rate).quantize(Decimal(1))
        gp = ((inr_val / Decimal(50000000)) * Decimal(100)).quantize(Decimal("0.1"))
        inr_goal_bar = f" <code>{progress_bar(gp, 8)}</code> <code>{gp}%</code>"

    now_str = datetime.now(UTC).strftime("%d %b %Y")
    return (
        f"📅 <b>INVESTMENT OS — WEEKLY REPORT</b>  •  <i>{now_str}</i>\n"
        f"{DIVIDER}\n\n"
        "<b>📊 Portfolio &amp; Performance</b>\n"
        "<blockquote>"
        f"<b>1. Snapshot:</b> {'<code>$' + f'{summary.total_market_value_usd:,.2f}' + '</code> (' + str(summary.snapshot_date) + ')' if summary.snapshot_available else 'UNAVAILABLE'}\n"
        f"<b>2. Performance / XIRR:</b> {xirr_txt}\n"
        f"<b>3. Top Holdings:</b>\n" + ("\n".join(holding_lines) or "• None loaded") + "\n"
        f"<b>4. Best / Worst:</b> 🏆 {best.ticker if best else '—'} ({pnl_badge(best.unrealised_pnl_usd) if best else '—'}) · "
        f"🔻 {worst.ticker if worst else '—'} ({pnl_badge(worst.unrealised_pnl_usd) if worst else '—'})"
        "</blockquote>\n\n"
        "<b>🌎 Market, Risk &amp; Signals</b>\n"
        "<blockquote>"
        f"<b>5. Market &amp; FX:</b> {'USD/INR ₹' + str(fx.rate) if fx else 'Run /sync_market'}\n"
        "<b>6. Fundamentals:</b> Live FMP &amp; SEC EDGAR active via /discover\n"
        f"<b>7. Risk &amp; Overlap:</b> Effective N=<code>{div.effective_positions_n}</code> · Leverage=<code>{div.total_leverage_multiplier}x</code> · Warnings=<code>{len(risk.warnings)}</code>\n"
        f"<b>8. Opportunities:</b> <code>{len(active_recs)}</code> active signal(s)\n"
        "<b>9. Signals:</b> "
        + (", ".join(f"{r.action.value} {r.ticker}" for r in active_recs) if active_recs else "None · Run /discover")
        + "</blockquote>\n\n"
        "<b>🧾 Tax, Watchlist &amp; Goal</b>\n"
        "<blockquote>"
        f"<b>10. Tax (FY2026-27):</b> <code>{len(tax_rules)}</code> versioned rules · CA review advised\n"
        f"<b>11. Watchlist:</b> {', '.join(w.ticker for w in watchlist) or 'Empty (use /discover)'}\n"
        f"<b>12. Behaviour:</b> <code>{txns_count}</code> trades tracked · review thesis before selling\n"
        f"<b>13. Goal ({goal_text}):</b>{inr_goal_bar or ' Run /goal for trajectory'}\n"
        f"<b>14. Health Rating:</b> <code>PROVISIONAL</code> (issues={open_issues}, stale={freshness.has_stale_or_missing})"
        "</blockquote>\n\n"
        "<i>Decision-support only · Not a SEBI/SEC registered advisor.</i>"
    )


async def dispatch_pending_alerts(
    db: Session,
    send_fn: Callable[[str], Awaitable[None]],
    dedup_window_hours: int = 24,
    redis_client=None,
) -> int:
    """Send unsent alerts via Telegram, honoring global pause and deduplicating by dedup_key."""
    if PauseController(db=db, redis_client=redis_client).is_global_paused():
        return 0

    cutoff = datetime.now(UTC) - timedelta(hours=dedup_window_hours)
    pending = (
        db.query(Alert)
        .filter_by(sent_via_telegram=False)
        .order_by(Alert.created_at.asc())
        .all()
    )
    sent_count = 0
    for alert in pending:
        already_sent = (
            db.query(Alert)
            .filter(
                Alert.dedup_key == alert.dedup_key,
                Alert.sent_via_telegram.is_(True),
                Alert.sent_at >= cutoff,
            )
            .first()
        )
        if already_sent is not None:
            continue

        text = (
            f"🚨 <b>[{alert.severity.value}] {esc(alert.title)}</b>\n"
            f"<blockquote><b>Why it matters:</b> {esc(alert.why_it_matters)}\n"
            f"<b>Action required:</b> {esc(alert.action_required)}</blockquote>"
        )
        await send_fn(text)
        alert.sent_via_telegram = True
        alert.sent_at = datetime.now(UTC)
        db.commit()
        sent_count += 1
    return sent_count
