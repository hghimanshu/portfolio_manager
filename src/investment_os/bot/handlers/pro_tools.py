"""Pro Tools Telegram commands: /goal, /simulate, /tax_harvest, /estate_tax, /earnings, /confirm_splits, /set_profile."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy.orm import Session
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from investment_os.bot.formatting import DIVIDER, esc, progress_bar
from investment_os.core.config import get_settings
from investment_os.db.models import (
    Holding,
    InvestorProfile,
    MarketPrice,
    PortfolioSnapshot,
    UserFeedback,
    WatchlistItem,
)
from investment_os.engines.analytics import (
    confirm_known_splits,
    evaluate_goal_trajectory,
    evaluate_us_estate_tax,
    scan_tax_loss_harvesting,
    simulate_trade,
)
from investment_os.providers.india.amfi import reprice_indian_mfs_from_amfi
from investment_os.reporting.reports import build_daily_report, build_weekly_report

_ALLOWED_PROFILE_KEYS = {
    "lrs_remittance_details": "LRS remittance history (FY2026-27)",
    "carried_forward_capital_losses": "Carried-forward capital losses (INR)",
    "target_allocation": "Target equity/debt/gold allocation",
    "monthly_investable_inr": "Monthly SIP amount (INR)",
    "emergency_fund_months": "Emergency fund (months)",
}


def build_pro_tools_handlers(session_factory: Callable[[], Session]):
    """Build visual, plain-English handlers for all 7 institutional pro tools."""

    async def goal_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            g = evaluate_goal_trajectory(db)
        pct = ((g.current_net_worth_inr / g.target_inr) * Decimal(100)).quantize(Decimal("0.1"))
        msg = (
            f"🎯 <b>Goal Trajectory — ₹5 Cr by {g.target_year}</b>\n"
            "<i>Tracks how your current wealth + monthly SIP compounds toward your goal.</i>\n"
            f"{DIVIDER}\n"
            "<blockquote>"
            f"• <b>Base Wealth:</b> <code>₹{g.current_net_worth_inr:,}</code>  |  <b>SIP:</b> <code>₹{g.monthly_sip_inr:,}/mo</code>\n"
            f"• <b>Time Left:</b> <code>{g.years_left} yrs</code>\n"
            f"• <b>Progress:</b> <code>{progress_bar(pct, 10)}</code> <code>{pct}%</code>"
            "</blockquote>\n\n"
            "📈 <b>Projected Corpus by 2030:</b>\n"
            "<blockquote>"
            f"• At <b>12% CAGR:</b> <code>₹{g.projected_12pct_inr:,}</code>\n"
            f"• At <b>15% CAGR:</b> <code>₹{g.projected_15pct_inr:,}</code>\n"
            f"• At <b>18% CAGR:</b> <code>₹{g.projected_18pct_inr:,}</code>\n"
            f"⚡ <b>SIP needed at 15% CAGR:</b> <code>₹{g.required_monthly_sip_at_15pct_inr:,}/mo</code>"
            "</blockquote>\n"
            f"<i>{esc(g.note)}</i>"
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)

    async def simulate_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        parts = (update.effective_message.text or "").split()
        if len(parts) < 4 or parts[1].upper() not in ("BUY", "SELL"):
            await update.effective_message.reply_text(
                "🧪 <b>Pre-Trade What-If Simulator</b>\n"
                "<i>Previews risk &amp; Indian tax impact before you place a trade manually.</i>\n"
                f"{DIVIDER}\n"
                "<blockquote>Usage:\n"
                "• <code>/simulate BUY NVDA 500</code> ($500 buy)\n"
                "• <code>/simulate SELL AAPL 400</code> ($400 trim)</blockquote>",
                parse_mode=ParseMode.HTML,
            )
            return
        side = parts[1].upper()
        ticker = parts[2].upper()
        try:
            amount = Decimal(parts[3])
            if amount <= 0:
                raise InvalidOperation
        except InvalidOperation:
            await update.effective_message.reply_text("⛔ Enter a positive USD amount.", parse_mode=ParseMode.HTML)
            return

        with session_factory() as db:
            sim = simulate_trade(db, side, ticker, amount)  # type: ignore[arg-type]

        status_badge = "⚠️ RISK CHALLENGE" if sim.risk_challenged else "✅ WITHIN LIMITS"
        msg = (
            f"🧪 <b>Trade Simulation: {sim.side} {sim.ticker} (${sim.amount_or_qty:,.2f})</b>\n"
            "<i>Previews post-trade weight, concentration &amp; FIFO tax-lot status.</i>\n"
            f"{DIVIDER}\n"
            "<blockquote>"
            f"• <b>Current Position:</b> <code>${sim.current_mv_usd:,.2f}</code>\n"
            f"• <b>Projected Weight:</b> <code>{sim.projected_weight_pct}%</code> ({status_badge})\n"
            f"• <b>Risk Check:</b> {esc(sim.risk_note)}\n"
            f"• <b>India Tax Lens:</b> {esc(sim.tax_note)}"
            "</blockquote>\n"
            "<i>Simulation only — no trade was placed.</i>"
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)

    async def tax_harvest_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            rep = scan_tax_loss_harvesting(db)

        if not rep.candidates:
            body = "<blockquote>✅ No significant unrealized losses (&gt;$25) found to harvest.</blockquote>"
        else:
            rows = [
                f"🔴 <b>{c.ticker}</b>: Loss <code>-${c.unrealised_loss_usd:,.2f}</code> "
                f"(<code>-₹{c.unrealised_loss_inr:,}</code>) · MV <code>${c.market_value_usd:,.2f}</code>"
                for c in rep.candidates
            ]
            body = "<blockquote>" + "\n".join(rows) + "</blockquote>"

        msg = (
            f"🧾 <b>Tax-Loss Harvesting Scanner</b>\n"
            "<i>Finds losing positions you could book before March 31 to offset Indian capital gains tax.</i>\n"
            f"{DIVIDER}\n"
            f"💰 <b>Total Harvestable Loss:</b> <code>-${rep.total_harvestable_loss_usd:,.2f}</code> "
            f"(<code>-₹{rep.total_harvestable_loss_inr:,}</code>)\n\n"
            f"{body}\n\n"
            f"<i>{esc(rep.note)}</i>"
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)

    async def estate_tax_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            rep = evaluate_us_estate_tax(db)

        badge = {"LOW": "🟢 SAFE", "WATCH": "🟡 WATCH", "HIGH": "🔴 ACTION NEEDED"}[rep.risk_level]
        msg = (
            f"🏛️ <b>US Estate Tax Radar ($60,000 Limit)</b>\n"
            "<i>Tracks your US-situs holdings against the $60k Non-Resident Alien estate tax threshold.</i>\n"
            f"{DIVIDER}\n"
            "<blockquote>"
            f"• <b>US-Situs Exposure:</b> <code>${rep.us_situs_value_usd:,.2f}</code> / <code>$60,000</code>\n"
            f"• <b>Limit Used:</b> <code>{progress_bar(rep.used_pct, 10)}</code> <code>{rep.used_pct}%</code>  ({badge})\n"
            f"• <b>Safe Headroom:</b> <code>${rep.headroom_usd:,.2f}</code>"
            "</blockquote>\n\n"
            f"💡 {esc(rep.guidance)}"
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)

    async def earnings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Show upcoming 30-day earnings for holdings & check watchlist price targets."""
        settings = get_settings()
        with session_factory() as db:
            snap = (
                db.query(PortfolioSnapshot)
                .filter_by(source="indmoney_holdings_report")
                .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
                .first()
            )
            held = (
                {h.ticker for h in db.query(Holding).filter_by(snapshot_id=snap.id).all()}
                if snap
                else set()
            )
            watched = db.query(WatchlistItem).all()
            target_hits: list[str] = []
            for w in watched:
                if w.target_buy_price_usd is None:
                    continue
                mp = (
                    db.query(MarketPrice)
                    .filter_by(ticker=w.ticker)
                    .order_by(MarketPrice.fetched_at.desc())
                    .first()
                )
                if mp and mp.close <= w.target_buy_price_usd:
                    target_hits.append(
                        f"🎯 <b>{w.ticker}</b> hit target! Live <code>${mp.close:,.2f}</code> ≤ Target <code>${w.target_buy_price_usd:,.2f}</code>"
                    )

        earnings_lines: list[str] = []
        if settings.finnhub_api_key and held:
            today = date.today()
            end = today + timedelta(days=35)
            try:
                async with httpx.AsyncClient(timeout=12.0) as client:
                    resp = await client.get(
                        "https://finnhub.io/api/v1/calendar/earnings",
                        params={
                            "from": today.isoformat(),
                            "to": end.isoformat(),
                            "token": settings.finnhub_api_key,
                        },
                    )
                if resp.status_code == 200:
                    cal = resp.json().get("earningsCalendar") or []
                    for item in cal:
                        sym = str(item.get("symbol", "")).upper()
                        if sym in held:
                            earnings_lines.append(
                                f"🗓️ <b>{sym}</b> — <code>{item.get('date')}</code> (Est EPS: <code>{item.get('epsEstimate', '—')}</code>)"
                            )
            except httpx.HTTPError:
                pass

        e_block = (
            "<blockquote>" + "\n".join(earnings_lines[:8]) + "</blockquote>"
            if earnings_lines
            else "<blockquote>No held-stock earnings scheduled in the next 35 days.</blockquote>"
        )
        t_block = (
            "<blockquote>" + "\n".join(target_hits) + "</blockquote>"
            if target_hits
            else "<blockquote>No watchlist price targets triggered yet.</blockquote>"
        )
        msg = (
            f"📅 <b>Earnings Calendar &amp; Price Targets</b>\n"
            "<i>Alerts you to upcoming earnings for your holdings &amp; watchlist buy targets.</i>\n"
            f"{DIVIDER}\n"
            f"<b>Upcoming Earnings (Next 35 Days):</b>\n{e_block}\n\n"
            f"<b>Watchlist Target Price Triggers:</b>\n{t_block}"
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)

    async def confirm_splits_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else "unknown"
        with session_factory() as db:
            res = confirm_known_splits(db, actor=f"user:{user_id}")
        msg = (
            f"✅ <b>Historical Splits Confirmed</b>\n"
            "<i>Applies verified splits (NVDA 10:1, GSAT 1:15 rev, TQQQ 2:1, USD 2x 2:1) &amp; clears matched mismatches.</i>\n"
            f"{DIVIDER}\n"
            "<blockquote>"
            f"• Confirmed splits added: <code>{res['confirmed_added']}</code>\n"
            f"• Ledger mismatch issues resolved: <code>{res['resolved_issues']}</code>"
            "</blockquote>\n"
            "Check /portfolio or /data_status to see your clean reconciliation!"
        )
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("📊 Check Portfolio", callback_data="nav:portfolio")]]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def set_profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        parts = (update.effective_message.text or "").split(maxsplit=2)
        if len(parts) < 3 or parts[1].strip() not in _ALLOWED_PROFILE_KEYS:
            keys_help = "\n".join(f"• <code>{k}</code> — {v}" for k, v in _ALLOWED_PROFILE_KEYS.items())
            await update.effective_message.reply_text(
                f"📝 <b>Update Investor Profile</b>\n"
                "<i>Saves missing profile details (like LRS or losses) so tax &amp; goal engines stay accurate.</i>\n"
                f"{DIVIDER}\n"
                f"<blockquote>{keys_help}</blockquote>\n"
                "Example: <code>/set_profile carried_forward_capital_losses 0</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        key = parts[1].strip()
        val_raw = parts[2].strip()
        parsed_val: object = int(val_raw) if val_raw.isdigit() else val_raw

        with session_factory() as db:
            row = db.query(InvestorProfile).filter_by(field_key=key).first()
            now = datetime.now(UTC)
            if row is None:
                db.add(
                    InvestorProfile(
                        field_key=key,
                        field_value={"value": parsed_val},
                        source="telegram_user_update",
                        last_confirmed_at=now,
                        needs_reconfirmation=False,
                    )
                )
            else:
                row.field_value = {"value": parsed_val}
                row.source = "telegram_user_update"
                row.last_confirmed_at = now
                row.needs_reconfirmation = False
            db.commit()

        await update.effective_message.reply_text(
            f"✅ Saved profile field <code>{esc(key)}</code> = <code>{esc(parsed_val)}</code>.",
            parse_mode=ParseMode.HTML,
        )

    async def daily_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            msg = build_daily_report(db)
        await update.effective_message.reply_text(
            msg, parse_mode=ParseMode.HTML, disable_web_page_preview=True
        )

    async def weekly_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            msg = build_weekly_report(db)
        await update.effective_message.reply_text(
            msg, parse_mode=ParseMode.HTML, disable_web_page_preview=True
        )

    async def journal_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        parts = (update.effective_message.text or "").split(maxsplit=2)
        if len(parts) < 3:
            with session_factory() as db:
                recent = (
                    db.query(UserFeedback)
                    .filter_by(feedback_type="decision_journal")
                    .order_by(UserFeedback.created_at.desc())
                    .limit(5)
                    .all()
                )
            lines = [f"• {esc(r.user_note)}" for r in recent]
            await update.effective_message.reply_text(
                f"📓 <b>Decision Journal</b>\n"
                "<i>Logs why you bought/sold a stock so Agent 7 can score discipline vs FOMO.</i>\n"
                f"{DIVIDER}\n"
                "<blockquote>" + ("\n".join(lines) or "No entries yet.") + "</blockquote>\n"
                "Add one: <code>/journal NVDA Adding on pullback for AI data center moat</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        ticker = parts[1].strip().upper()
        note = parts[2].strip()
        with session_factory() as db:
            db.add(
                UserFeedback(
                    feedback_type="decision_journal",
                    user_note=f"[{ticker}] {note}",
                    actual_action_taken={"ticker": ticker, "note": note},
                )
            )
            db.commit()
        await update.effective_message.reply_text(
            f"✅ Logged in Decision Journal for <b>{esc(ticker)}</b>:\n<blockquote>{esc(note)}</blockquote>",
            parse_mode=ParseMode.HTML,
        )

    async def reprice_mf_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(
            "🔄 <i>Fetching latest official AMFI NAVs to reprice your Indian Mutual Funds...</i>",
            parse_mode=ParseMode.HTML,
        )
        with session_factory() as db:
            res = await reprice_indian_mfs_from_amfi(db)
        msg = (
            f"🇮🇳 <b>Indian Mutual Fund AMFI Reprice</b>\n"
            "<i>Updates your Indian MF values automatically from official daily AMFI NAVs.</i>\n"
            f"{DIVIDER}\n"
            "<blockquote>"
            f"• Funds repriced: <code>{res['updated']}</code>\n"
            f"• Updated MF Total: <code>₹{res['total_value_inr']}</code>"
            "</blockquote>"
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)

    return {
        "goal": goal_cmd,
        "simulate": simulate_cmd,
        "tax_harvest": tax_harvest_cmd,
        "estate_tax": estate_tax_cmd,
        "earnings": earnings_cmd,
        "confirm_splits": confirm_splits_cmd,
        "set_profile": set_profile_cmd,
        "daily": daily_cmd,
        "weekly": weekly_cmd,
        "journal": journal_cmd,
        "reprice_mf": reprice_mf_cmd,
    }
