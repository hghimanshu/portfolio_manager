"""Core Telegram commands with clean typography & persistent 4-button bottom menu."""

import html
from collections.abc import Callable

from sqlalchemy.orm import Session
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from investment_os.bot.formatting import DIVIDER, MAIN_MENU_KEYBOARD, insight_callout, section
from investment_os.core.pause import PauseController
from investment_os.db.models import (
    DataImport,
    DataIssue,
    DataIssueStatus,
    InvestorProfile,
    SecurityMaster,
)


def build_core_handlers(session_factory: Callable[[], Session], redis_client=None):
    """Create visually polished core Telegram command handlers."""

    async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            paused = PauseController(db=db, redis_client=redis_client).is_global_paused()
            unconfirmed = db.query(InvestorProfile).filter_by(needs_reconfirmation=True).count()
            universe = [
                s.ticker
                for s in db.query(SecurityMaster).filter_by(in_phase1_universe=True, is_active=True).all()
            ]
        state_label = "PAUSED" if paused else "ACTIVE"
        state_icon = "⏸️" if paused else "🟢"
        tickers_str = " · ".join(f"<code>{t}</code>" for t in sorted(universe)) or "Not seeded"
        msg = (
            f"{state_icon} <b>Investment OS</b>  ·  <i>{state_label}</i>\n"
            f"{DIVIDER}\n"
            "Your personal multi-agent wealth &amp; India–US tax copilot.\n"
            "🛡️ <b>Zero Trading Permissions</b> — decision-support only; you execute every trade.\n\n"
            f"🎯 <b>Core Watchlist:</b> {tickers_str}\n"
            f"📝 <b>Profile fields to confirm:</b> <code>{unconfirmed}</code>\n\n"
            f"{insight_callout('Use the 4 buttons below anytime, just type a question in plain English, or forward an INDmoney .xlsx report to sync.')}"
        )
        await update.effective_message.reply_text(
            msg,
            parse_mode=ParseMode.HTML,
            reply_markup=MAIN_MENU_KEYBOARD,
        )

    async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = (
            f"📚 <b>Investment OS — Quick Guide</b>\n{DIVIDER}\n"
            f"{section('📊 Portfolio &amp; Wealth', [
                '• /portfolio — Value (USD/INR), P&amp;L, return &amp; key insight',
                '• /holdings — Positions grouped by Stocks, ETFs &amp; Leveraged',
                '• /assets — Combined Net Worth across US + India + Gold (INR)',
                '• /insights — Plain-English wealth, risk &amp; opportunity summary',
                '• /diversification — Concentration, overlap &amp; correlation',
                '• /goal — Progress toward your long-term target &amp; required SIP',
            ])}\n\n"
            f"{section('🔭 Discovery &amp; Market', [
                '• /discover — 3 vetted US stocks with live Finnhub + FMP data',
                '• /discover_india — Live AMFI Mutual Fund NAV/CAGR &amp; NSE ideas',
                '• /discover_etfs · /discover_bonds — ETFs, gold &amp; tax-smart bonds',
                '• /watchlist — Saved watchlist with 1-tap remove',
                '• /sync_market · /market · /news · /earnings',
            ])}\n\n"
            f"{section('🛡️ Risk, Tax &amp; AI Chat', [
                '• <b>Just type naturally!</b> (or /ask) — Memory-backed AI chat',
                '• /clear_chat — Reset conversation memory',
                '• /risk · /tax · /tax_calendar · /tax_harvest · /estate_tax',
                '• /simulate — Preview risk &amp; tax impact before buying/selling',
                '• /review · /daily · /weekly — Executive AI &amp; scheduled reports',
            ])}\n\n"
            f"{section('⚙️ Mission Control, Alerts &amp; Thesis', [
                '• /supervisor — Live 9-agent &amp; feed Watchdog Mission Control',
                '• /alert_price — Custom price &amp; USD/INR alerts (or just ask in chat!)',
                '• /thesis · /thesis_set — Living Bull/Bear/Invalidation tracker',
                '• /earnings_brief — 3-tab Pre-Earnings risk &amp; prep card',
                '• /journal <code>TICKER note</code> · /reprice_mf · /set_profile',
                '• /confirm_splits · /data_status · /pause_all · /resume_all',
            ])}"
        )
        await update.effective_message.reply_text(
            msg,
            parse_mode=ParseMode.HTML,
            reply_markup=MAIN_MENU_KEYBOARD,
        )

    async def pause_all_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else "unknown"
        with session_factory() as db:
            PauseController(db=db, redis_client=redis_client).pause_all(actor=f"user:{user_id}")
        await update.effective_message.reply_text(
            "⏸️ <b>Global Pause ENABLED</b>\n"
            f"{DIVIDER}\n"
            "Scheduled research &amp; outbound alerts are halted. All data is safely preserved.\n"
            "Run /resume_all anytime to resume.",
            parse_mode=ParseMode.HTML,
        )

    async def resume_all_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else "unknown"
        with session_factory() as db:
            PauseController(db=db, redis_client=redis_client).resume_all(actor=f"user:{user_id}")
        await update.effective_message.reply_text(
            "▶️ <b>Global Pause CLEARED</b>\n"
            f"{DIVIDER}\n"
            "Scheduled research, monitoring, and reports are active again.",
            parse_mode=ParseMode.HTML,
        )

    async def agent_status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            paused = PauseController(db=db, redis_client=redis_client).is_global_paused()
        badge = "⏸️ PAUSED" if paused else "🟢 ACTIVE"
        msg = (
            f"🤖 <b>Specialist Agents (9/9)</b>  ·  <b>{badge}</b>\n{DIVIDER}\n"
            "• A1 Portfolio · A2 US Market · A3 Stock Scout\n"
            "• A4 Risk Mgr · A5 India–US Tax · A6 Event Alert\n"
            "• A7 Behaviour · A8 Compliance · A9 Chief Strategist"
        )
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🧠 Run 9-Agent Review Now", callback_data="nav:review")]]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def data_status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            imports = db.query(DataImport).order_by(DataImport.imported_at.desc()).limit(5).all()
            open_issues = db.query(DataIssue).filter_by(status=DataIssueStatus.OPEN).count()
        file_lines = [
            f"• <code>{html.escape(imp.filename)}</code> — {imp.row_count} rows (<i>{imp.status}</i>)"
            for imp in imports
        ]
        msg = (
            f"📂 <b>Data &amp; Integrity Status</b>\n{DIVIDER}\n"
            f"• <b>Files Imported:</b> <code>{len(imports)}</code>  ·  <b>Open Issues:</b> <code>{open_issues}</code>\n\n"
            f"{section('Recent Imports', file_lines or ['No files imported yet.'])}\n\n"
            "📎 <i>Send an INDmoney US/Tax or Indian Holdings <code>.xlsx/.csv</code> anytime to sync.</i>"
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)

    return {
        "start": start_cmd,
        "help": help_cmd,
        "pause_all": pause_all_cmd,
        "resume_all": resume_all_cmd,
        "agent_status": agent_status_cmd,
        "data_status": data_status_cmd,
    }
