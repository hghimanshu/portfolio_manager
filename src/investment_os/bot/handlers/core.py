"""Core Telegram commands with modern visual HTML cards & 1-tap quick buttons."""

import html
from collections.abc import Callable

from sqlalchemy.orm import Session
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from investment_os.bot.formatting import DIVIDER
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
            f"{state_icon} <b>Investment OS — Online ({state_label})</b>\n"
            f"{DIVIDER}\n"
            "<blockquote>🛡️ <b>Zero Trading Permissions</b>\n"
            "Autonomous 9-agent research &amp; portfolio intelligence. You execute every trade manually.</blockquote>\n\n"
            f"🎯 <b>Core Watch Scope:</b>\n{tickers_str}\n"
            f"📝 <b>Profile fields to confirm:</b> <code>{unconfirmed}</code>\n\n"
            "💡 <i>Forward any INDmoney <code>.xlsx</code> file here anytime to auto-sync.</i>"
        )
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📊 Portfolio", callback_data="nav:portfolio"),
                    InlineKeyboardButton("💼 Holdings", callback_data="nav:holdings"),
                ],
                [
                    InlineKeyboardButton("🔭 Discover Ideas", callback_data="nav:discover"),
                    InlineKeyboardButton("🧩 Diversification", callback_data="nav:diversification"),
                ],
                [
                    InlineKeyboardButton("🌐 Multi-Asset (INR)", callback_data="nav:assets"),
                    InlineKeyboardButton("🏛️ Bonds & Yield", callback_data="nav:discover_bonds"),
                ],
                [
                    InlineKeyboardButton("🔄 Sync Market", callback_data="nav:sync_market"),
                    InlineKeyboardButton("🧠 9-Agent Review", callback_data="nav:review"),
                ],
            ]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = (
            f"📚 <b>Investment OS — Command Guide</b>\n{DIVIDER}\n"
            "<blockquote><b>📊 Portfolio &amp; Wealth</b>\n"
            "• /portfolio — Value (USD/INR), P&amp;L, Provisional XIRR &amp; top movers\n"
            "• /holdings — All positions grouped by Stocks, ETFs &amp; Leveraged\n"
            "• /assets — Total Net Worth across US + India + Gold in INR\n"
            "• /diversification — Concentration (HHI), factor clusters &amp; overlap\n"
            "• /goal — Projects your ₹5 Cr (2030) target &amp; required SIP</blockquote>\n"
            "<blockquote><b>🔭 Discovery &amp; Market</b>\n"
            "• /discover — 3 CIO US stocks with live Finnhub + FMP financials\n"
            "• /discover_india — Live AMFI Mutual Fund NAV/CAGR &amp; NSE stocks\n"
            "• /discover_etfs — 3 non-leveraged ETF &amp; commodity diversifiers\n"
            "• /discover_bonds — India 30%-slab tax-smart yield &amp; US Treasuries\n"
            "• /watchlist — Your saved stock watchlist (1-tap remove)\n"
            "• /sync_market — Fetch latest live quotes, news &amp; USD/INR\n"
            "• /market · /news · /earnings — Live prices, news &amp; earnings dates</blockquote>\n"
            "<blockquote><b>🛡️ Risk, Tax &amp; Simulators</b>\n"
            "• /simulate — Preview risk &amp; tax before buying or selling\n"
            "• /risk — Concentration &amp; leveraged ETF risk radar\n"
            "• /tax · /tax_calendar — India–US tax summary &amp; filing dates\n"
            "• /tax_harvest — Finds losing positions to offset Indian capital gains\n"
            "• /estate_tax — Tracks US holdings vs the $60k US estate-tax limit\n"
            "• /review — Full 9-agent AI Chief Strategist briefing\n"
            "• /daily · /weekly — Preview formatted Daily or Weekly report now\n"
            "• /ask <code>question</code> (or just type!) — Memory-backed AI chat\n"
            "• /clear_chat — Reset ongoing conversation memory</blockquote>\n"
            "<blockquote><b>⚙️ Data Cleanup &amp; Controls</b>\n"
            "• /confirm_splits — 1-tap confirm NVDA/GSAT/TQQQ/USD splits\n"
            "• /journal <code>TICKER note</code> — Log trade thesis for Agent 7 scoring\n"
            "• /reprice_mf — Auto-update Indian MF values from live AMFI NAVs\n"
            "• /set_profile — Update LRS, losses, or monthly SIP in Telegram\n"
            "• /data_status · /agent_status · /alerts\n"
            "• /pause_all · /resume_all — Pause or resume auto-reports</blockquote>"
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)

    async def pause_all_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else "unknown"
        with session_factory() as db:
            PauseController(db=db, redis_client=redis_client).pause_all(actor=f"user:{user_id}")
        await update.effective_message.reply_text(
            "⏸️ <b>Global Pause ENABLED</b>\n"
            "<blockquote>Scheduled research &amp; outbound alerts are halted. All data is safely preserved.</blockquote>\n"
            "Run /resume_all anytime to resume.",
            parse_mode=ParseMode.HTML,
        )

    async def resume_all_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else "unknown"
        with session_factory() as db:
            PauseController(db=db, redis_client=redis_client).resume_all(actor=f"user:{user_id}")
        await update.effective_message.reply_text(
            "▶️ <b>Global Pause CLEARED</b>\n"
            "<blockquote>Scheduled research, monitoring, and reports are active again.</blockquote>",
            parse_mode=ParseMode.HTML,
        )

    async def agent_status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            paused = PauseController(db=db, redis_client=redis_client).is_global_paused()
        badge = "⏸️ PAUSED" if paused else "🟢 ACTIVE"
        msg = (
            f"🤖 <b>Specialist Agents (9/9)</b>  •  <b>{badge}</b>\n{DIVIDER}\n"
            "<blockquote>"
            "A1 Portfolio · A2 US Market · A3 Stock Scout\n"
            "A4 Risk Mgr · A5 India–US Tax · A6 Event Alert\n"
            "A7 Behaviour · A8 Compliance · A9 Chief Strategist"
            "</blockquote>"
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
            f"• <b>Files Imported:</b> <code>{len(imports)}</code>  |  <b>Open Issues:</b> <code>{open_issues}</code>\n\n"
            "<blockquote>" + ("\n".join(file_lines) or "No files imported yet.") + "</blockquote>\n"
            "📎 <i>Send a new INDmoney <code>.xlsx</code> file anytime to update.</i>"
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
