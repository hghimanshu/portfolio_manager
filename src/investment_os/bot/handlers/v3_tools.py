"""V3 Telegram handlers: Watchdog Supervisor (/supervisor), Price Alerts, Living Thesis & Earnings Briefs."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import ContextTypes

from investment_os.bot.formatting import DIVIDER, esc
from investment_os.bot.tab_ui import TabCardStore, render_tabbed_card
from investment_os.core.config import get_settings
from investment_os.engines.chat_tools import gather_live_tool_context
from investment_os.engines.earnings_brief import (
    build_earnings_brief_card,
    fetch_upcoming_held_earnings,
)
from investment_os.engines.price_alerts import (
    add_price_alert,
    delete_price_alert,
    list_price_alerts,
)
from investment_os.engines.supervisor import (
    build_supervisor_tabbed_card,
    run_supervisor_audit,
)
from investment_os.engines.thesis import (
    build_thesis_tabbed_card,
    load_all_theses,
    save_thesis,
)
from investment_os.providers.base import ProviderError
from investment_os.providers.llm.clients import build_llm_client


def build_v3_handlers(
    session_factory: Callable[[], Session],
    redis_client=None,
    tab_store: TabCardStore | None = None,
):
    """Build Watchdog Supervisor, Price Alerts, Thesis Tracker & Earnings Brief commands."""
    cards = tab_store or TabCardStore(redis_client=redis_client)

    async def supervisor_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """1-glance Watchdog Mission Control (3 interactive tabs: Overview / Agents / Feeds)."""
        with session_factory() as db:
            report = run_supervisor_audit(db, redis_client=redis_client, settings=get_settings())
        card = build_supervisor_tabbed_card(report)
        card_id = cards.save(card)
        msg_html, kb = render_tabbed_card(card, card_id, active_tab="summary")
        await update.effective_message.reply_text(msg_html, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def alert_price_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Manage custom price & FX triggers: /alert_price NVDA < 115 | list | del <id>."""
        raw = (update.effective_message.text or "").strip()
        args = raw.split(maxsplit=1)[1].strip() if " " in raw else "list"

        with session_factory() as db:
            if args.lower() in ("list", ""):
                rules = list_price_alerts(db, active_only=True)
                if not rules:
                    msg = (
                        f"💠 <b>Custom Price &amp; FX Alerts</b>\n{DIVIDER}\n"
                        "No active triggers set yet.\n\n"
                        "▸ Set one with: <code>/alert_price NVDA &lt; 115</code>\n"
                        "▸ Or FX alert: <code>/alert_price USDINR &gt; 86</code>\n"
                        "▸ Or just type in chat: <i>\"Alert me if AAPL drops below 210\"</i>"
                    )
                else:
                    lines = [
                        f"▸ <code>{r.id}</code>  <b>{esc(r.symbol)}</b> {esc(r.operator)} "
                        f"<code>{'₹' if r.symbol == 'USDINR' else '$'}{r.target}</code>"
                        for r in rules
                    ]
                    msg = (
                        f"💠 <b>Active Price &amp; FX Alerts ({len(rules)})</b>\n{DIVIDER}\n"
                        + "\n".join(lines)
                        + "\n\n<i>Remove with <code>/alert_price del ID</code> · Checked every 30 min.</i>"
                    )
                await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)
                return

            if args.lower().startswith("del "):
                rid = args.split(maxsplit=1)[1].strip()
                ok = delete_price_alert(db, rid)
                reply = f"🟢 Removed alert <code>{esc(rid)}</code>." if ok else f"🟡 Alert <code>{esc(rid)}</code> not found."
                await update.effective_message.reply_text(reply, parse_mode=ParseMode.HTML)
                return

            m = re.match(r"^([A-Za-z/]{1,8})\s*([<>])\s*[\$₹]?([0-9]+(?:\.[0-9]+)?)$", args)
            if not m:
                await update.effective_message.reply_text(
                    "🟡 Usage: <code>/alert_price NVDA &lt; 115</code> or <code>/alert_price USDINR &gt; 86</code>",
                    parse_mode=ParseMode.HTML,
                )
                return
            try:
                rule = add_price_alert(db, m.group(1), m.group(2), Decimal(m.group(3)))
            except (ValueError, InvalidOperation) as exc:
                await update.effective_message.reply_text(f"🔴 {esc(exc)}", parse_mode=ParseMode.HTML)
                return

        unit = "₹" if rule.symbol == "USDINR" else "$"
        await update.effective_message.reply_text(
            f"🟢 <b>Alert Set</b> (ID <code>{rule.id}</code>)\n{DIVIDER}\n"
            f"▸ Trigger: <b>{esc(rule.symbol)}</b> {esc(rule.operator)} <code>{unit}{rule.target}</code>\n"
            "▸ Checked automatically every 30 minutes.",
            parse_mode=ParseMode.HTML,
        )

    async def thesis_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """View or AI-draft a living Bull/Bear/Invalidation thesis: /thesis [TICKER]."""
        raw = (update.effective_message.text or "").strip()
        parts = raw.split(maxsplit=1)

        with session_factory() as db:
            all_t = load_all_theses(db)
            if len(parts) < 2:
                if not all_t:
                    msg = (
                        f"💠 <b>Living Investment Theses</b>\n{DIVIDER}\n"
                        "No stock theses saved yet.\n\n"
                        "▸ Run <code>/thesis NVDA</code> to generate a Claude CIO Bull/Bear/Invalidation card.\n"
                        "▸ Update triggers anytime with <code>/thesis_set NVDA &lt;trigger&gt;</code>."
                    )
                else:
                    lines = [
                        f"▸ <b>{esc(t.ticker)}</b> (<i>{esc(t.conviction)}</i>) — {esc(t.invalidation_trigger[:65])}"
                        for t in all_t.values()
                    ]
                    msg = (
                        f"💠 <b>Living Investment Theses ({len(all_t)})</b>\n{DIVIDER}\n"
                        + "\n".join(lines)
                        + "\n\n<i>Run <code>/thesis TICKER</code> to inspect or refresh any stock.</i>"
                    )
                await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)
                return

            ticker = parts[1].strip().upper()
            existing = all_t.get(ticker)
            if existing is not None:
                card = build_thesis_tabbed_card(db, existing)
                cid = cards.save(card)
                msg_html, kb = render_tabbed_card(card, cid, active_tab="summary")
                await update.effective_message.reply_text(msg_html, parse_mode=ParseMode.HTML, reply_markup=kb)
                return

        # Draft a fresh living thesis using Claude Sonnet + live tool data
        if getattr(update, "effective_chat", None) and context and getattr(context, "bot", None):
            await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

        cfg = get_settings()
        with session_factory() as db:
            live_ctx = await asyncio.to_thread(gather_live_tool_context, db, ticker, cfg)

        llm = build_llm_client(cfg)
        bull = f"Core growth & competitive moat thesis for {ticker}."
        bear = "Valuation compression or execution risk."
        invalidation = "Sustained margin contraction or loss of market leadership over 2 consecutive quarters."
        conviction = "Medium"
        try:
            res = await asyncio.to_thread(
                llm.generate,
                system_prompt=(
                    "You are a disciplined Wall Street CIO. Return STRICT JSON ONLY:\n"
                    '{"conviction":"High|Medium|Low","bull_case":"<=18 words","bear_case":"<=18 words","invalidation_trigger":"<=20 words"}\n'
                    "Never invent prices or claim to execute trades."
                ),
                user_prompt=f"Draft a crisp living investment thesis for {ticker}.\nLive data:\n{live_ctx or 'None'}",
                tier="cloud_primary",
            )
            if res.available and res.text:
                m = re.search(r"\{[\s\S]*\}", res.text)
                if m:
                    data = json.loads(m.group(0))
                    bull = str(data.get("bull_case") or bull)
                    bear = str(data.get("bear_case") or bear)
                    invalidation = str(data.get("invalidation_trigger") or invalidation)
                    conviction = str(data.get("conviction") or conviction)
        except (ProviderError, ValueError, json.JSONDecodeError):
            pass

        with session_factory() as db:
            saved = save_thesis(
                db,
                ticker,
                bull_case=bull,
                bear_case=bear,
                invalidation_trigger=invalidation,
                conviction=conviction,
                source="claude_cio_draft",
            )
            card = build_thesis_tabbed_card(db, saved)

        cid = cards.save(card)
        msg_html, kb = render_tabbed_card(card, cid, active_tab="summary")
        await update.effective_message.reply_text(msg_html, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def thesis_set_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Update invalidation trigger for a ticker: /thesis_set NVDA <invalidation trigger>."""
        raw = (update.effective_message.text or "").strip()
        parts = raw.split(maxsplit=2)
        if len(parts) < 3:
            await update.effective_message.reply_text(
                "🟡 Usage: <code>/thesis_set NVDA Gross margins drop below 65% for 2 quarters</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        ticker, trigger_text = parts[1].strip().upper(), parts[2].strip()
        with session_factory() as db:
            existing = load_all_theses(db).get(ticker)
            saved = save_thesis(
                db,
                ticker,
                bull_case=existing.bull_case if existing else f"User-tracked thesis for {ticker}",
                bear_case=existing.bear_case if existing else "Monitor earnings & competitive risk",
                invalidation_trigger=trigger_text,
                conviction=existing.conviction if existing else "Medium",
                source="user_updated",
            )
            card = build_thesis_tabbed_card(db, saved)
        cid = cards.save(card)
        msg_html, kb = render_tabbed_card(card, cid, active_tab="steps")
        await update.effective_message.reply_text(msg_html, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def earnings_brief_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Interactive 3-tab Pre-Earnings Briefing for held US stocks."""
        cfg = get_settings()
        with session_factory() as db:
            items = await asyncio.to_thread(fetch_upcoming_held_earnings, db, cfg, days_ahead=30)
        card = build_earnings_brief_card(items)
        cid = cards.save(card)
        msg_html, kb = render_tabbed_card(card, cid, active_tab="summary")
        if kb is None:
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("💠 System Mission Control", callback_data="nav:supervisor")]]
            )
        await update.effective_message.reply_text(msg_html, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def sips_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Show active recurring SIP schedule, monthly commitment, and Live MTM delta."""
        from investment_os.engines.sip_schedule import compute_live_mtm_overlay

        with session_factory() as db:
            mtm = compute_live_mtm_overlay(db)
        sip_sum = mtm["sip_summary"]
        items = sip_sum["sips"]
        if not items:
            await update.effective_message.reply_text(
                f"💠 <b>Recurring SIP Schedule</b>\n{DIVIDER}\n"
                "No active SIPs configured yet.\n\n"
                "▸ Add one: <code>/sip_add NVDA 2000 monthly 2026-12-25 INR</code>\n"
                "▸ Or drop a SIP <code>.csv</code> file directly in chat.",
                parse_mode=ParseMode.HTML,
            )
            return

        weekly = [s for s in items if s["frequency"] == "weekly"]
        monthly = [s for s in items if s["frequency"] == "monthly"]
        lines = [
            f"💠 <b>Active SIP Schedule ({sip_sum['active_count']} SIPs)</b>\n{DIVIDER}",
            f"▸ Weekly: <code>₹{sip_sum['weekly_total_inr']:,.0f}/wk</code> · Monthly: <code>₹{sip_sum['monthly_only_total_inr']:,.0f}/mo</code>",
            f"▸ Total Commitment: <b><code>₹{sip_sum['monthly_equivalent_inr']:,.0f}/mo</code></b> (~<code>${sip_sum['monthly_equivalent_usd']:,.0f}</code>)",
            (
                f"▸ Live MTM US Value: <code>${mtm['live_mtm_total_usd']:,.2f}</code> "
                f"(Snapshot <code>{mtm['snapshot_date']}</code>: <code>${mtm['snapshot_total_usd']:,.2f}</code> · "
                f"+<code>{mtm['est_sip_runs_total']}</code> est. SIP run(s))\n"
            ),
        ]
        if weekly:
            lines.append("<b>Weekly SIPs</b>")
            for s in weekly:
                cur_sym = "₹" if s["currency"] == "INR" else "$"
                lines.append(
                    f"▸ <b>{esc(s['ticker'])}</b> · <code>{cur_sym}{s['amount']:,.0f}</code> · Next <code>{s['next_installment_date']}</code>"
                )
        if monthly:
            lines.append("\n<b>Monthly SIPs</b>")
            for s in monthly:
                cur_sym = "₹" if s["currency"] == "INR" else "$"
                lines.append(
                    f"▸ <b>{esc(s['ticker'])}</b> · <code>{cur_sym}{s['amount']:,.0f}</code> · Next <code>{s['next_installment_date']}</code>"
                )
        lines.append("\n<i>Manage: /sip_add · /sip_remove &lt;ticker&gt; · Official .xlsx upload auto-reconciles.</i>")
        await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def sip_add_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Add or update a recurring SIP: /sip_add NVDA 2000 monthly 2026-12-25 [INR|USD]."""
        from datetime import date as _date
        from decimal import Decimal, InvalidOperation

        from investment_os.engines.sip_schedule import upsert_sip_rule

        parts = (update.effective_message.text or "").strip().split()
        if len(parts) < 5:
            await update.effective_message.reply_text(
                "🟡 Usage: <code>/sip_add NVDA 2000 monthly 2026-12-25 INR</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        ticker = parts[1].upper()
        try:
            amount = Decimal(parts[2].replace("₹", "").replace("$", "").replace(",", ""))
            next_dt = _date.fromisoformat(parts[4])
        except (InvalidOperation, ValueError):
            await update.effective_message.reply_text(
                "🔴 Invalid amount or date (use YYYY-MM-DD).",
                parse_mode=ParseMode.HTML,
            )
            return
        freq = parts[3].lower()
        currency = parts[5].upper() if len(parts) > 5 else "INR"
        try:
            with session_factory() as db:
                saved = upsert_sip_rule(
                    db,
                    ticker=ticker,
                    amount=amount,
                    frequency=freq,
                    next_installment_date=next_dt,
                    currency=currency,
                )
        except ValueError as exc:
            await update.effective_message.reply_text(f"🔴 {esc(str(exc))}", parse_mode=ParseMode.HTML)
            return
        cur_sym = "₹" if saved.currency == "INR" else "$"
        await update.effective_message.reply_text(
            f"🟢 <b>SIP Saved</b>\n{DIVIDER}\n"
            f"▸ <b>{esc(saved.ticker)}</b> · <code>{cur_sym}{saved.amount:,.0f}</code> ({saved.frequency})\n"
            f"▸ Next Installment: <code>{saved.next_installment_date.isoformat()}</code>",
            parse_mode=ParseMode.HTML,
        )

    async def sip_remove_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Remove a recurring SIP by ticker or ID: /sip_remove GRAB."""
        from investment_os.engines.sip_schedule import remove_sip_rule

        parts = (update.effective_message.text or "").strip().split()
        if len(parts) < 2:
            await update.effective_message.reply_text(
                "🟡 Usage: <code>/sip_remove TICKER_OR_ID</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        target = parts[1].strip()
        with session_factory() as db:
            removed = remove_sip_rule(db, target)
        if removed:
            await update.effective_message.reply_text(
                f"🟢 Removed SIP matching <code>{esc(target.upper())}</code>.",
                parse_mode=ParseMode.HTML,
            )
        else:
            await update.effective_message.reply_text(
                f"🟡 No active SIP found matching <code>{esc(target.upper())}</code>.",
                parse_mode=ParseMode.HTML,
            )

    async def alpha_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Benchmark Alpha (PME): compare exact US trade history vs S&P 500 (VOO) & QQQ."""
        from investment_os.engines.benchmark import compute_benchmark_pme

        with session_factory() as db:
            rep = compute_benchmark_pme(db)
        if not rep.comparisons:
            await update.effective_message.reply_text(
                "🟡 No US trades/holdings found yet for Benchmark Alpha.",
                parse_mode=ParseMode.HTML,
            )
            return
        lines = [
            f"💠 <b>Benchmark Alpha (PME · {rep.as_of_date})</b>\n{DIVIDER}",
            f"▸ Actual US Portfolio: <b><code>${rep.actual_us_value_usd:,.2f}</code></b>",
            f"▸ Net Cash Invested: <code>${rep.total_net_invested_usd:,.2f}</code>\n",
        ]
        for c in rep.comparisons:
            if c.status != "AVAILABLE":
                lines.append(f"🟡 <b>{esc(c.benchmark_name)}</b>: {esc(c.missing_reason or 'Unavailable')}")
                continue
            icon = "🟢" if c.alpha_usd >= 0 else "🔴"
            sign = "+" if c.alpha_usd >= 0 else ""
            lines.append(
                f"{icon} <b>vs {esc(c.benchmark_name)}</b> ({c.trades_replayed} trades replayed)\n"
                f"   ▸ Same cashflows in {c.benchmark_ticker}: <code>${c.benchmark_value_usd:,.2f}</code>\n"
                f"   ▸ Alpha: <b><code>{sign}${c.alpha_usd:,.2f} ({sign}{c.alpha_pct}%)</code></b>"
            )
        await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def rebalance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """12-Month SIP Drift Projection & Tax-Free Cashflow Rebalancing Plan."""
        from investment_os.engines.rebalancer import compute_sip_drift_and_rebalance

        with session_factory() as db:
            rep = compute_sip_drift_and_rebalance(db)
        lines = [
            f"💠 <b>12-Month SIP Drift &amp; Tax-Free Rebalancer</b>\n{DIVIDER}",
            f"▸ Current Net Worth: <code>₹{rep.current_net_worth_inr:,.0f}</code>",
            f"▸ Active SIP Pace: <code>₹{rep.total_monthly_sip_inr:,.0f}/mo</code> → 12m Est. <code>₹{rep.projected_12m_net_worth_inr:,.0f}</code>\n",
        ]
        for r in rep.rows:
            icon = "🟡" if abs(r.drift_12m_pct) > 4 else "🟢"
            lines.append(
                f"{icon} <b>{esc(r.bucket)}</b>: Now <code>{r.current_weight_pct}%</code> → "
                f"12m <code>{r.projected_12m_weight_pct}%</code> (Target <code>{r.target_weight_pct}%</code>)\n"
                f"   ▸ SIP: <code>₹{r.monthly_sip_inr:,.0f}/mo</code> → Rec <code>₹{r.recommended_monthly_sip_inr:,.0f}/mo</code>"
            )
        lines.append("\n<b>Tax-Free Action Plan (Zero Selling)</b>")
        for tip in rep.summary_advice:
            lines.append(f"▸ {esc(tip)}")
        await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def ltcg_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """FIFO 24-Month LTCG Holding-Period Countdown for all open US lots."""
        from investment_os.engines.tax_filing import compute_fifo_ltcg_countdown

        with session_factory() as db:
            rep = compute_fifo_ltcg_countdown(db)
        lines = [
            f"💠 <b>FIFO {rep.holding_months_rule}-Month LTCG Countdown</b>\n{DIVIDER}",
            f"▸ LTCG Eligible: <b><code>${rep.total_ltcg_value_usd:,.2f}</code></b>  |  STCG: <code>${rep.total_stcg_value_usd:,.2f}</code>",
            f"▸ Lots Unlocking within 60d: <code>{rep.unlocking_within_60d_count}</code>\n",
        ]
        if rep.unlocking_soon_lots:
            lines.append("<b>⏳ Unlocking Soon (Don't Sell Early!)</b>")
            for lot in rep.unlocking_soon_lots[:6]:
                lines.append(
                    f"▸ <b>{esc(lot.ticker)}</b> · <code>{lot.remaining_qty}</code> sh · "
                    f"<code>{lot.days_to_ltcg}d</code> left → <code>{lot.ltcg_unlock_date}</code>"
                )
            lines.append("")
        lines.append("<b>By Ticker</b>")
        for t in rep.by_ticker[:12]:
            nxt = f"Next {t.next_unlock_date} ({t.days_to_next_unlock}d)" if t.next_unlock_date else "All LTCG"
            lines.append(
                f"▸ <b>{esc(t.ticker)}</b>: LTCG <code>${t.ltcg_value_usd:,.0f}</code> · "
                f"STCG <code>${t.stcg_value_usd:,.0f}</code> · <i>{nxt}</i>"
            )
        lines.append(f"\n<i>{esc(rep.rule_source)}</i>")
        await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def lrs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Show FY LRS Remittance & 20% TCS headroom tracker."""
        from investment_os.engines.tax_filing import compute_lrs_tcs_summary

        with session_factory() as db:
            s = compute_lrs_tcs_summary(db)
        status_icon = "🔴" if s["tcs_triggered"] else "🟢"
        lines = [
            f"💠 <b>LRS &amp; 20% TCS Tracker ({s['financial_year']})</b>\n{DIVIDER}",
            f"{status_icon} Remitted FY: <b><code>₹{s['fy_remitted_inr']:,.0f}</code></b> / <code>₹{s['tcs_threshold_inr']:,.0f}</code> (<code>{s['used_pct']}%</code>)",
            f"▸ Headroom before {s['tcs_rate_pct']:.0f}% TCS: <code>₹{s['headroom_before_tcs_inr']:,.0f}</code>",
            f"▸ USD Remitted: <code>${s['fy_remitted_usd']:,.2f}</code>  |  TCS Paid: <code>₹{s['fy_tcs_paid_inr']:,.0f}</code>",
            "\n<i>Log wire:</i> <code>/lrs_add 2026-12-19 100000 92.30 [tcs_inr]</code>",
        ]
        await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def lrs_add_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Log an LRS bank remittance: /lrs_add YYYY-MM-DD AMOUNT_INR FX_RATE [TCS_INR]."""
        from datetime import date as _date

        from investment_os.engines.tax_filing import add_lrs_remittance

        parts = (update.effective_message.text or "").strip().split()
        if len(parts) < 4:
            await update.effective_message.reply_text(
                "🟡 Usage: <code>/lrs_add 2026-12-19 100000 92.30 [tcs_inr]</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        try:
            dt = _date.fromisoformat(parts[1])
            amt = Decimal(parts[2].replace(",", ""))
            fx = Decimal(parts[3])
            tcs = Decimal(parts[4].replace(",", "")) if len(parts) > 4 else Decimal(0)
        except (ValueError, InvalidOperation):
            await update.effective_message.reply_text("🔴 Invalid date, amount, or FX rate.", parse_mode=ParseMode.HTML)
            return
        with session_factory() as db:
            saved = add_lrs_remittance(db, remittance_date=dt, amount_inr=amt, fx_rate=fx, tcs_paid_inr=tcs)
        await update.effective_message.reply_text(
            f"🟢 <b>LRS Wire Logged</b>\n{DIVIDER}\n"
            f"▸ Date: <code>{saved.remittance_date}</code> · <code>₹{saved.amount_inr:,.0f}</code> @ <code>₹{saved.fx_rate}/$</code> = <code>${saved.usd_received:,.2f}</code>",
            parse_mode=ParseMode.HTML,
        )

    async def export_fa_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Generate & send CA-ready Calendar-Year Schedule FA CSV directly in Telegram."""
        import io

        from investment_os.engines.tax_filing import (
            build_schedule_fa_export,
            render_schedule_fa_csv,
        )

        parts = (update.effective_message.text or "").strip().split()
        cy = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        with session_factory() as db:
            data = build_schedule_fa_export(db, calendar_year=cy)
        csv_text = render_schedule_fa_csv(data)
        year = data["calendar_year"]
        bio = io.BytesIO(csv_text.encode("utf-8"))
        bio.name = f"schedule_fa_CY{year}.csv"
        await update.effective_message.reply_document(
            document=bio,
            filename=f"schedule_fa_CY{year}.csv",
            caption=(
                f"🧾 ITR-2 Schedule FA (Table A3 · CY {year}) — {data['count']} US securities\n"
                f"FX Basis: {data['fx_basis']} (@ ₹{data['fx_rate_used']}/$)\n"
                "Provisional working paper — review with your Chartered Accountant before filing."
            ),
        )

    return {
        "supervisor": supervisor_cmd,
        "alert_price": alert_price_cmd,
        "thesis": thesis_cmd,
        "thesis_set": thesis_set_cmd,
        "earnings_brief": earnings_brief_cmd,
        "sips": sips_cmd,
        "sip_add": sip_add_cmd,
        "sip_remove": sip_remove_cmd,
        "alpha": alpha_cmd,
        "rebalance": rebalance_cmd,
        "ltcg": ltcg_cmd,
        "lrs": lrs_cmd,
        "lrs_add": lrs_add_cmd,
        "export_fa": export_fa_cmd,
    }
