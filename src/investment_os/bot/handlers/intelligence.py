"""Visually engaging Telegram intelligence commands with HTML cards, bars & 1-tap buttons."""

from __future__ import annotations

import asyncio
import contextlib
import html
import json
import re
import tempfile
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy.orm import Session
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from investment_os.agents.specialists import (
    IndiaUsTaxStrategistAgent,
    UsMarketIntelAgent,
    run_all_agents,
)
from investment_os.bot.formatting import (
    BTN_ASK_AI,
    BTN_INSIGHTS,
    BTN_PORTFOLIO,
    BTN_TAX,
    DIVIDER,
    MAIN_MENU_KEYBOARD,
    insight_callout,
    llm_to_html,
    pnl_badge,
    progress_bar,
    section,
)
from investment_os.bot.memory import ConversationMemory
from investment_os.bot.tab_ui import TabCardStore, parse_tabbed_answer, render_tabbed_card
from investment_os.core.config import get_settings
from investment_os.db.models import (
    Alert,
    AssetClass,
    DataImport,
    EpistemicType,
    FxRate,
    Holding,
    InvestorProfile,
    MarketPrice,
    NewsEvent,
    PortfolioSnapshot,
    Recommendation,
    SecurityMaster,
    TaxRule,
    UserFeedback,
    WatchlistItem,
)
from investment_os.engines.analytics import scan_tax_loss_harvesting
from investment_os.engines.chat_tools import gather_live_tool_context
from investment_os.engines.multi_asset import evaluate_multi_asset_allocation
from investment_os.engines.portfolio import compute_provisional_xirr, reconcile_latest_snapshot
from investment_os.engines.price_alerts import add_price_alert, parse_natural_price_alert
from investment_os.engines.risk import (
    compute_statistical_risk_metrics,
    evaluate_diversification,
    evaluate_portfolio_risk,
)
from investment_os.ingestion.indian_parser import import_indian_holdings
from investment_os.ingestion.pipeline import ImportPipeline
from investment_os.ingestion.tax_report_parser import import_indmoney_tax_report
from investment_os.providers.base import ProviderError
from investment_os.providers.llm.clients import build_llm_client
from investment_os.providers.market.finnhub import FinnhubProvider
from investment_os.providers.market.fmp import FmpProvider
from investment_os.providers.sync import sync_phase1_market_data


def _esc(val: object) -> str:
    return html.escape(str(val))


def build_intelligence_handlers(
    session_factory: Callable[[], Session],
    redis_client=None,
    memory: ConversationMemory | None = None,
    tab_store: TabCardStore | None = None,
):
    """Build all visually polished, data-backed Telegram commands."""
    chat_memory = memory or ConversationMemory(redis_client=redis_client)
    cards = tab_store or TabCardStore(redis_client=redis_client)

    async def portfolio_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            summary = reconcile_latest_snapshot(db, persist_findings=False)
            xirr = compute_provisional_xirr(db)
            snap = (
                db.query(PortfolioSnapshot)
                .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
                .first()
            )
            holdings = (
                db.query(Holding).filter_by(snapshot_id=snap.id).all()
                if snap is not None
                else []
            )
            latest_fx = (
                db.query(FxRate)
                .filter_by(pair="USD/INR")
                .order_by(FxRate.rate_date.desc())
                .first()
            )
        if not summary.snapshot_available or snap is None:
            await update.effective_message.reply_text(
                "📊 <b>Portfolio Dashboard: UNAVAILABLE</b>\n"
                "📎 Forward an INDmoney Holdings <code>.xlsx</code> file to this chat to import.",
                parse_mode=ParseMode.HTML,
            )
            return

        total_mv = summary.total_market_value_usd or Decimal(0)
        total_inv = sum(
            (h.invested_value_usd for h in holdings if h.invested_value_usd is not None),
            Decimal(0),
        )
        total_pnl = total_mv - total_inv
        pnl_pct = ((total_pnl / total_inv) * Decimal(100)).quantize(Decimal("0.1")) if total_inv > 0 else Decimal(0)

        inr_line = ""
        goal_line = ""
        if latest_fx is not None:
            inr_val = (total_mv * latest_fx.rate).quantize(Decimal(1))
            inr_line = f"🇮🇳 <b>INR Value:</b> <code>₹{inr_val:,}</code> <i>(@ ₹{latest_fx.rate}/$)</i>\n"
            goal_pct = ((inr_val / Decimal(50000000)) * Decimal(100)).quantize(Decimal("0.1"))
            goal_line = (
                f"\n🎯 <b>₹5 Cr (2030) Goal (US Sleeve):</b>\n"
                f"<code>{progress_bar(goal_pct, width=12)}</code> <code>{goal_pct}%</code>\n"
            )

        with_pnl = sorted(
            [h for h in holdings if h.unrealised_pnl_usd is not None],
            key=lambda h: h.unrealised_pnl_usd or Decimal(0),
            reverse=True,
        )
        top_winners = " · ".join(
            f"<b>{h.ticker}</b> <code>${h.unrealised_pnl_usd:+,.0f}</code>" for h in with_pnl[:3]
        )
        top_losers = " · ".join(
            f"<b>{h.ticker}</b> <code>${h.unrealised_pnl_usd:+,.0f}</code>" for h in reversed(with_pnl[-3:])
        )

        if xirr.status == "PROVISIONAL" and xirr.xirr_pct is not None:
            xirr_icon = "📈" if xirr.xirr_pct >= 0 else "📉"
            xirr_block = f"{xirr_icon} <b>Annualised Return (Est.):</b> <code>{xirr.xirr_pct:+.2f}% p.a.</code>"
        else:
            xirr_block = "📈 <b>Annualised Return:</b> <i>Needs full cash-flow history</i>"

        # Plain-English insight instead of raw debug counters
        win_count = sum(1 for h in holdings if (h.unrealised_pnl_usd or 0) > 0)
        loss_count = sum(1 for h in holdings if (h.unrealised_pnl_usd or 0) < 0)
        best = with_pnl[0] if with_pnl else None
        worst = with_pnl[-1] if with_pnl else None
        insight_parts = [f"<b>{win_count}</b> of your <b>{len(holdings)}</b> US positions are in profit ({loss_count} in loss)."]
        if best and worst and best.ticker != worst.ticker:
            insight_parts.append(
                f"<b>{best.ticker}</b> (<code>${best.unrealised_pnl_usd:+,.0f}</code>) is your biggest winner, "
                f"while <b>{worst.ticker}</b> (<code>${worst.unrealised_pnl_usd:+,.0f}</code>) is the main drag."
            )

        msg = (
            f"📊 <b>US Portfolio</b>  ·  <code>{summary.snapshot_date}</code>\n"
            f"{DIVIDER}\n"
            f"💵 <b>Market Value:</b> <code>${total_mv:,.2f}</code>\n"
            f"{inr_line}"
            f"🏦 <b>Invested:</b> <code>${total_inv:,.2f}</code>\n"
            f"✨ <b>Unrealised P&amp;L:</b> {pnl_badge(total_pnl)} (<code>{pnl_pct:+.1f}%</code>)\n"
            f"{xirr_block}\n"
            f"{goal_line}\n"
            f"🏆 <b>Top Gainers:</b> {top_winners or '—'}\n"
            f"🔻 <b>Biggest Drags:</b> {top_losers or '—'}\n\n"
            f"{insight_callout(' '.join(insight_parts))}"
        )
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("💼 Holdings", callback_data="nav:holdings"),
                    InlineKeyboardButton("🌐 All Assets (INR)", callback_data="nav:assets"),
                ],
                [
                    InlineKeyboardButton("💡 Insights & Risk", callback_data="nav:insights"),
                    InlineKeyboardButton("🔭 Discover Ideas", callback_data="nav:discover"),
                ],
            ]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def holdings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            snap = (
                db.query(PortfolioSnapshot)
                .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
                .first()
            )
            if snap is None:
                await update.effective_message.reply_text(
                    "💼 No holdings snapshot yet. Drop an INDmoney Holdings <code>.xlsx</code> file here.",
                    parse_mode=ParseMode.HTML,
                )
                return
            holdings = db.query(Holding).filter_by(snapshot_id=snap.id).order_by(Holding.market_value_usd.desc()).all()
            secs = {s.ticker: s for s in db.query(SecurityMaster).all()}

            stock_lines, etf_lines, lev_lines = [], [], []
            total_mv = sum(
                (h.market_value_usd for h in holdings if h.market_value_usd is not None),
                Decimal(0),
            )
            lev_mv = Decimal(0)
            for h in holdings:
                sec = secs.get(h.ticker)
                mv = h.market_value_usd or Decimal(0)
                w_pct = ((mv / total_mv) * Decimal(100)).quantize(Decimal("0.1")) if total_mv > 0 else Decimal(0)
                line = (
                    f"<b>{h.ticker}</b> <code>{progress_bar(w_pct, 8)}</code> <code>{w_pct:>4}%</code>\n"
                    f"   💵 <code>${mv:,.2f}</code>  ·  {pnl_badge(h.unrealised_pnl_usd)}"
                )
                if sec and sec.is_leveraged:
                    lev_mv += mv
                    lev_lines.append(line + "  ⚡")
                elif sec and sec.asset_class == AssetClass.ETF:
                    etf_lines.append(line)
                else:
                    stock_lines.append(line)

        top3_pct = (
            (sum((h.market_value_usd or Decimal(0) for h in holdings[:3]), Decimal(0)) / total_mv) * Decimal(100)
            if total_mv > 0
            else Decimal(0)
        ).quantize(Decimal("0.1"))
        lev_pct = ((lev_mv / total_mv) * Decimal(100)).quantize(Decimal("0.1")) if total_mv > 0 else Decimal(0)
        takeaway = f"Your top 3 positions make up <b>{top3_pct}%</b> of your US portfolio."
        if lev_pct > 0:
            takeaway += f" Leveraged ETFs are <b>{lev_pct}%</b> — watch volatility closely."

        msg = (
            f"💼 <b>Your US Holdings</b>  ·  <code>${total_mv:,.2f}</code>\n"
            f"{DIVIDER}\n"
            f"{section('📈 Individual Stocks', stock_lines or ['None'])}\n\n"
            f"{section('🪙 Commodity &amp; Sector ETFs', etf_lines or ['None'])}\n\n"
            f"{section('⚡ Leveraged ETFs (2x/3x)', lev_lines or ['None'])}\n\n"
            f"{insight_callout(takeaway)}"
        )
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🧩 Diversification", callback_data="nav:diversification"),
                    InlineKeyboardButton("🛡️ Risk Radar", callback_data="nav:risk"),
                ]
            ]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def sync_market_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(
            "⏳ Syncing live quotes, news &amp; USD/INR FX...", parse_mode=ParseMode.HTML
        )
        settings = get_settings()
        with session_factory() as db:
            res = await sync_phase1_market_data(db, settings)
        err_line = f"\n⚠️ {_esc('; '.join(res['errors'][:2]))}" if res["errors"] else "\n✅ All feeds healthy"
        msg = (
            f"🔄 <b>Live Market Sync Complete</b>\n{DIVIDER}\n"
            f"• Tickers checked: <code>{res['tickers_checked']}</code>\n"
            f"• Quotes saved: <code>{res['quotes_saved']}</code>  ·  News: <code>{res['news_saved']}</code>\n"
            f"• USD/INR FX updated: <code>{res['fx_saved']}</code>{err_line}"
        )
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🌎 Market Pulse", callback_data="nav:market"),
                    InlineKeyboardButton("📰 News", callback_data="nav:news"),
                ]
            ]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def market_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            res = UsMarketIntelAgent(db, redis_client=redis_client).run(trigger="user_command")
            prices = (
                db.query(MarketPrice)
                .order_by(MarketPrice.fetched_at.desc())
                .all()
            )
            seen: dict[str, MarketPrice] = {}
            for p in prices:
                if p.ticker not in seen:
                    seen[p.ticker] = p
            macros = (
                db.query(NewsEvent)
                .filter_by(event_type="macro_indicator")
                .order_by(NewsEvent.fetched_at.desc())
                .limit(3)
                .all()
            )

        fx_card = (
            f"💱 <b>USD / INR (Spot):</b> <code>₹{res.payload['usd_inr_spot']}</code> <i>({res.payload['usd_inr_date']})</i>"
            if "usd_inr_spot" in res.payload
            else "💱 <b>USD / INR:</b> <i>Not synced yet</i>"
        )
        macro_block = (
            "\n\n<b>US Macro (FRED):</b>\n"
            + "\n".join(f"• {_esc(m.headline)}" for m in macros)
            + ""
            if macros
            else ""
        )
        quote_rows = [
            f"• <b>{t:<5}</b> <code>${seen[t].close:>8,.2f}</code>"
            for t in sorted(seen.keys())
        ]
        quotes_block = (
            "" + "\n".join(quote_rows) + ""
            if quote_rows
            else "<i>No live quotes cached yet. Tap Sync below.</i>"
        )
        msg = f"🌎 <b>US Market Pulse</b>\n{DIVIDER}\n{fx_card}{macro_block}\n\n<b>Latest Verified Quotes:</b>\n{quotes_block}"
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔄 Refresh Live Prices", callback_data="nav:sync_market")]]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def opportunities_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            recs = db.query(Recommendation).filter_by(status="active").all()
        if not recs:
            msg = (
                f"🎯 <b>Actionable Opportunities</b>\n{DIVIDER}\n"
                "No formal BUY/SELL/TRIM signals published yet.\n"
                "Tap below to scout fresh US stock ideas for your watchlist!"
            )
            buttons = InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔭 Scout Stock Ideas (/discover)", callback_data="nav:discover")]]
            )
            await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)
            return
        cards = [
            f"⭐ <b>{r.action.value}: {r.ticker}</b> @ <code>${r.verified_price_usd}</code> ({r.confidence})\n"
            f"<i>{_esc(r.entry_exit_conditions[:120])}</i>"
            for r in recs
        ]
        await update.effective_message.reply_text(
            f"🎯 <b>Active Signals</b> <i>(Advisory Only)</i>\n{DIVIDER}\n" + "\n".join(cards),
            parse_mode=ParseMode.HTML,
        )

    async def watchlist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            items = db.query(WatchlistItem).order_by(WatchlistItem.ticker.asc()).all()
        if not items:
            msg = (
                f"👀 <b>Your Watchlist</b>\n{DIVIDER}\n"
                "Empty right now! Tap below and I'll scout 3 vetted US stocks "
                "with <b>1-tap Add</b> buttons."
            )
            buttons = InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔭 Discover Stock Ideas", callback_data="nav:discover")]]
            )
            await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)
            return

        cards = []
        buttons: list[list[InlineKeyboardButton]] = []
        row_btns: list[InlineKeyboardButton] = []
        for item in items:
            tgt = f"<code>${item.target_buy_price_usd:,.2f}</code>" if item.target_buy_price_usd else "Open"
            cards.append(
                f"⭐ <b>{item.ticker}</b>  •  Target: {tgt}\n"
                f"<i>{_esc(item.rationale)}</i>"
            )
            row_btns.append(InlineKeyboardButton(f"🗑️ {item.ticker}", callback_data=f"watch:del:{item.ticker}"))
            if len(row_btns) == 2:
                buttons.append(row_btns)
                row_btns = []
        if row_btns:
            buttons.append(row_btns)
        buttons.append([InlineKeyboardButton("🔭 Scout More Ideas", callback_data="nav:discover")])

        await update.effective_message.reply_text(
            f"👀 <b>Your Watchlist ({len(items)})</b>\n{DIVIDER}\n" + "\n".join(cards),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    async def discover_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Institutional CIO Scout: 3 vetted US stocks enriched with live Finnhub + FMP fundamentals."""
        await update.effective_message.reply_text(
            "🔭 <i>CIO Scout scanning US equities &amp; verifying live Finnhub prices + FMP fundamentals...</i>",
            parse_mode=ParseMode.HTML,
        )
        with session_factory() as db:
            div = evaluate_diversification(db)
            snap = (
                db.query(PortfolioSnapshot)
                .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
                .first()
            )
            held = (
                sorted({h.ticker for h in db.query(Holding).filter_by(snapshot_id=snap.id).all()})
                if snap
                else []
            )
            watched = sorted({w.ticker for w in db.query(WatchlistItem).all()})

        settings = get_settings()
        llm = build_llm_client(settings)
        prompt = (
            f"Client holdings: {', '.join(held) or 'none'}. Watchlist: {', '.join(watched) or 'none'}.\n"
            f"Current overlap: {div.diversification_verdict} (Leverage {div.total_leverage_multiplier}x).\n\n"
            "As a veteran institutional multi-asset fund manager focused on ROIC, free-cash-flow durability, "
            "moat, and portfolio correlation, select 3 high-conviction US-listed INDIVIDUAL stocks "
            "(NO ETFs, NO penny stocks <$15, NO hype, NOT held/watched) from underrepresented sectors "
            "(Healthcare, Financials/Payments, Industrials, Consumer Quality) that improve risk-adjusted returns. "
            "Return ONLY a JSON array with keys: "
            "ticker, name (short), sector (1-2 words), why (max 10 words, institutional edge), risk (max 7 words)."
        )
        try:
            resp = llm.generate(
                system_prompt=(
                    "You are a disciplined senior institutional fund manager. "
                    "Prioritize ROIC, FCF, balance sheet strength, and low correlation to Nasdaq mega-cap tech. "
                    "Return ONLY a valid JSON array."
                ),
                user_prompt=prompt,
                tier="cloud_primary",
            )
        except ProviderError as exc:
            await update.effective_message.reply_text(
                f"⚠️ Discovery unavailable right now: {_esc(exc)}", parse_mode=ParseMode.HTML
            )
            return

        if not resp.available or not resp.text:
            await update.effective_message.reply_text("⚠️ LLM not configured.", parse_mode=ParseMode.HTML)
            return

        match = re.search(r"\[.*\]", resp.text, flags=re.DOTALL)
        try:
            ideas = json.loads(match.group(0) if match else resp.text)
        except ValueError:
            await update.effective_message.reply_text(
                "⚠️ Couldn't format ideas cleanly. Tap /discover again.", parse_mode=ParseMode.HTML
            )
            return

        finnhub = FinnhubProvider(settings.finnhub_api_key) if settings.finnhub_api_key else None
        fmp = FmpProvider(settings.fmp_api_key) if settings.fmp_api_key else None
        cards: list[str] = []
        watch_btns: list[InlineKeyboardButton] = []

        for idea in ideas[:4]:
            ticker = str(idea.get("ticker", "")).strip().upper()
            if not ticker or ticker in held or ticker in watched or not ticker.isalpha():
                continue
            price_str = "—"
            if finnhub is not None:
                try:
                    q = await finnhub.get_quote(ticker)
                    if q.price_usd < Decimal(10):
                        continue
                    price_str = f"${q.price_usd:,.2f}"
                except ProviderError:
                    continue

            # Enrich with live FMP audited fundamentals (Revenue, YoY Growth, Net Margin, EPS)
            fund_line = ""
            if fmp is not None:
                try:
                    stmts = await fmp.get_income_statements(ticker, period="annual", limit=2)
                    if stmts and stmts[0].revenue and stmts[0].revenue > 0:
                        rev_b = (stmts[0].revenue / Decimal(1_000_000_000)).quantize(Decimal("0.1"))
                        margin_str = ""
                        if stmts[0].net_income is not None:
                            m = ((stmts[0].net_income / stmts[0].revenue) * Decimal(100)).quantize(Decimal("0.1"))
                            margin_str = f" · Margin <code>{m}%</code>"
                        yoy_str = ""
                        if len(stmts) >= 2 and stmts[1].revenue and stmts[1].revenue > 0:
                            g = (((stmts[0].revenue - stmts[1].revenue) / stmts[1].revenue) * Decimal(100)).quantize(Decimal("0.1"))
                            yoy_str = f" (<code>{g:+}%</code> YoY)"
                        eps_str = f" · EPS <code>${stmts[0].eps}</code>" if stmts[0].eps is not None else ""
                        fund_line = f"📊 Rev <code>${rev_b}B</code>{yoy_str}{margin_str}{eps_str}\n"
                except ProviderError:
                    pass

            name = _esc(idea.get("name", ticker))
            sector = _esc(idea.get("sector", "US Equity"))
            why = _esc(idea.get("why", ""))
            risk_txt = _esc(idea.get("risk", ""))
            cards.append(
                f"⭐ <b>{ticker}</b> — {name}\n"
                f"💵 <code>{price_str}</code>  •  🏷️ <i>{sector}</i>\n"
                f"{fund_line}"
                f"✅ {why}\n"
                f"⚠️ {risk_txt}"
            )
            watch_btns.append(InlineKeyboardButton(f"➕ Watch {ticker}", callback_data=f"watch:add:{ticker}"))
            if len(cards) == 3:
                break

        if not cards:
            await update.effective_message.reply_text(
                "⚠️ No verified ideas this run. Try /discover again.", parse_mode=ParseMode.HTML
            )
            return

        keyboard = [
            watch_btns,
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="nav:discover"),
                InlineKeyboardButton("🏛️ Bonds & Yield", callback_data="nav:discover_bonds"),
            ],
        ]
        msg = (
            f"🔭 <b>CIO Scout — Top 3 US Stocks</b>\n"
            f"<i>Live Finnhub prices + FMP audited financials</i>\n"
            f"{DIVIDER}\n"
            + "\n".join(cards)
            + "\n<i>Decision-support only · Tap to track in /watchlist.</i>"
        )
        await update.effective_message.reply_text(
            msg, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(keyboard)
        )

    async def watch_add_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        parts = (update.effective_message.text or "").split(maxsplit=3)
        if len(parts) < 2:
            await update.effective_message.reply_text(
                "Usage: <code>/watch_add TICKER [target_price] [note]</code>", parse_mode=ParseMode.HTML
            )
            return
        ticker = parts[1].strip().upper()
        target_price = None
        rationale = "Added via Telegram"
        if len(parts) >= 3:
            try:
                target_price = Decimal(parts[2])
                rationale = parts[3] if len(parts) == 4 else rationale
            except InvalidOperation:
                rationale = " ".join(parts[2:])

        with session_factory() as db:
            sec = db.get(SecurityMaster, ticker)
            if sec is None or not sec.in_phase1_universe:
                await update.effective_message.reply_text(
                    f"⛔ <code>{_esc(ticker)}</code> is not in the Phase 1 US stock universe.",
                    parse_mode=ParseMode.HTML,
                )
                return
            existing = db.get(WatchlistItem, ticker)
            if existing is None:
                db.add(
                    WatchlistItem(
                        ticker=ticker,
                        status="target_entry" if target_price else "watching",
                        target_buy_price_usd=target_price,
                        rationale=rationale,
                        added_by=f"user:{update.effective_user.id}",
                    )
                )
            else:
                existing.target_buy_price_usd = target_price
                existing.rationale = rationale
            db.commit()
        await update.effective_message.reply_text(
            f"✅ Watchlist updated: <b>{ticker}</b> (target: <code>{target_price or 'Open'}</code>)",
            parse_mode=ParseMode.HTML,
        )

    async def watch_remove_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        parts = (update.effective_message.text or "").split(maxsplit=1)
        if len(parts) < 2:
            await update.effective_message.reply_text("Usage: <code>/watch_remove TICKER</code>", parse_mode=ParseMode.HTML)
            return
        ticker = parts[1].strip().upper()
        with session_factory() as db:
            item = db.get(WatchlistItem, ticker)
            if item is None:
                await update.effective_message.reply_text(f"<code>{_esc(ticker)}</code> not in watchlist.", parse_mode=ParseMode.HTML)
                return
            db.delete(item)
            db.commit()
        await update.effective_message.reply_text(f"🗑️ Removed <b>{ticker}</b> from watchlist.", parse_mode=ParseMode.HTML)

    async def insights_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Plain-English Wealth, Risk & Action Insights hub (powers 💡 Insights & Risk menu button)."""
        with session_factory() as db:
            ma = evaluate_multi_asset_allocation(db)
            risk = evaluate_portfolio_risk(db)
            div = evaluate_diversification(db)
            harvest = scan_tax_loss_harvesting(db)

        if not risk.snapshot_available:
            await update.effective_message.reply_text(
                "💡 <b>Insights &amp; Risk</b>\n"
                f"{DIVIDER}\n"
                "Upload your INDmoney Holdings <code>.xlsx</code> file to unlock personalized wealth &amp; risk insights.",
                parse_mode=ParseMode.HTML,
            )
            return

        insights: list[str] = [
            (
                f"• <b>Global Split:</b> Total tracked net worth is <code>₹{ma.total_net_worth_inr:,}</code> "
                f"(<code>{ma.usd_exposure_pct}%</code> US / <code>{ma.inr_exposure_pct}%</code> India)."
            ),
            (
                f"• <b>Real Diversification:</b> Your <code>{div.positions_count}</code> US tickers behave like "
                f"<code>~{div.effective_positions_n}</code> independent bets ({_esc(div.diversification_verdict)})."
            ),
        ]
        if risk.leveraged_exposure_pct > 0:
            insights.append(
                f"• <b>Leverage Check:</b> <code>{risk.leveraged_exposure_pct}%</code> sits in 2x/3x ETFs "
                f"({', '.join(risk.leveraged_tickers)}), pushing your real market exposure to "
                f"<code>{div.total_leverage_multiplier}x</code>."
            )
        if harvest.candidates:
            top_c = harvest.candidates[0]
            insights.append(
                f"• <b>Tax-Loss Opportunity:</b> <code>${harvest.total_harvestable_loss_usd:,.0f}</code> "
                f"(<code>₹{harvest.total_harvestable_loss_inr:,.0f}</code>) in unrealised losses "
                f"(led by <b>{top_c.ticker}</b>) could offset Indian capital gains if you ever book profits."
            )

        msg = (
            f"💡 <b>Portfolio Insights &amp; Risk</b>\n"
            f"{DIVIDER}\n"
            + "\n\n".join(insights)
            + "\n\n<i>Tap a tool below to go deeper, or just type any question in chat.</i>"
        )
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🧩 Diversification", callback_data="nav:diversification"),
                    InlineKeyboardButton("🛡️ Risk Radar", callback_data="nav:risk"),
                ],
                [
                    InlineKeyboardButton("✂️ Tax-Loss Harvest", callback_data="nav:tax_harvest"),
                    InlineKeyboardButton("🧠 9-Agent Review", callback_data="nav:review"),
                ],
            ]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def risk_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            report = evaluate_portfolio_risk(db)
        if not report.snapshot_available:
            await update.effective_message.reply_text(
                "🛡️ <b>Risk Radar:</b> No holdings snapshot loaded yet.", parse_mode=ParseMode.HTML
            )
            return
        lg_pct = report.largest_position_pct or Decimal(0)
        lev_pct = report.leveraged_exposure_pct
        warn_lines = [f"• <b>[{w.severity}]</b> {_esc(w.message)}" for w in report.warnings]

        takeaway = (
            f"Your single-stock sizing is well within the 25% guardrail (top holding <b>{report.largest_position_ticker}</b> is {lg_pct}%)."
            if lg_pct <= Decimal(25)
            else f"<b>{report.largest_position_ticker}</b> ({lg_pct}%) exceeds the 25% single-position limit — consider trimming on rallies."
        )
        if lev_pct >= Decimal(10):
            takeaway += f" Watch your <b>{lev_pct}%</b> leveraged ETF sleeve ({', '.join(report.leveraged_tickers)}) — a 10% Nasdaq drop hits it ~25–30% harder."

        msg = (
            f"🛡️ <b>Portfolio Risk Radar</b>  ·  <code>${report.total_value_usd:,.2f}</code>\n"
            f"{DIVIDER}\n"
            f"📌 <b>Largest Position ({report.largest_position_ticker}):</b>\n"
            f"<code>{progress_bar(lg_pct, 10)}</code> <code>{lg_pct}%</code> <i>(healthy limit: 25%)</i>\n\n"
            f"⚡ <b>Leveraged ETFs ({', '.join(report.leveraged_tickers) or 'none'}):</b>\n"
            f"<code>{progress_bar(lev_pct, 10)}</code> <code>{lev_pct}%</code>\n\n"
            f"{section('⚠️ Active Watchouts', warn_lines or ['✅ No active risk warnings.'])}\n\n"
            f"{insight_callout(takeaway)}"
        )
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🧩 View Diversification & Correlation", callback_data="nav:diversification")]]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def diversification_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            rep = evaluate_diversification(db)
            stat = compute_statistical_risk_metrics(db)
        if not rep.snapshot_available:
            await update.effective_message.reply_text(
                "🧩 <b>Diversification unavailable:</b> No holdings snapshot loaded.",
                parse_mode=ParseMode.HTML,
            )
            return
        cluster_cards = [
            f"<b>{_esc(c.cluster_name)}</b>\n"
            f"<code>{progress_bar(c.raw_weight_pct, 10)}</code> <code>{c.raw_weight_pct}%</code> → <code>{c.leverage_adjusted_pct}%</code> <i>(leveraged)</i>\n"
            f"<i>{' · '.join(c.tickers)}</i>"
            for c in rep.clusters
        ]
        note_lines = [f"• {_esc(n)}" for n in rep.correlation_notes[:3]]
        stat_block = ""
        if stat.status == "AVAILABLE" and stat.highest_correlations:
            corr_lines = [
                f"• <b>{p.ticker_a} ↔ {p.ticker_b}:</b> <code>r = {p.pearson_r:+}</code> ({p.overlapping_days}d)"
                for p in stat.highest_correlations[:3]
            ]
            stat_block = f"\n\n{section('📐 Most Correlated Pairs', corr_lines)}"

        plain_summary = (
            f"You hold <b>{rep.positions_count}</b> tickers, which act like <b>~{rep.effective_positions_n}</b> independent bets. "
            f"Your top 3 positions account for <b>{rep.top_3_pct}%</b> of the portfolio, and leveraged ETFs push your effective market exposure to <b>{rep.total_leverage_multiplier}x</b>."
        )

        msg = (
            f"🧩 <b>Diversification &amp; Overlap</b>\n"
            f"🏷️ <i>{_esc(rep.diversification_verdict)}</i>\n"
            f"{DIVIDER}\n"
            f"{insight_callout(plain_summary)}\n\n"
            f"{section('📊 Theme Exposure (Actual → Leverage-Adjusted)', ['\n\n'.join(cluster_cards)])}"
            f"{stat_block}\n\n"
            f"{section('🔗 Hidden Overlap', note_lines or ['No major overlap detected.'])}"
        )
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔭 Scout Diversifying Stocks", callback_data="nav:discover")]]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def tax_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            res = IndiaUsTaxStrategistAgent(db, redis_client=redis_client).run(trigger="user_command")
            latest_tax_imp = (
                db.query(DataImport)
                .filter_by(file_type="indmoney_tax_report")
                .order_by(DataImport.imported_at.desc())
                .first()
            )
        fy = _esc(res.payload.get("financial_year", "FY2026-27"))
        regime = _esc(res.payload.get("tax_regime", "New Tax Regime"))

        imported_block = ""
        takeaway = (
            "Upload your INDmoney US Tax Report <code>.xlsx</code> here so I can track your exact US dividends, "
            "Form 67 Foreign Tax Credit, and Schedule FA foreign assets."
        )
        if latest_tax_imp and latest_tax_imp.reconciliation_summary:
            tr = latest_tax_imp.reconciliation_summary
            tr_year = _esc(tr.get("tax_year", fy))
            div_usd = tr.get("dividend_total_usd", "0")
            div_inr = tr.get("dividend_total_inr", "0")
            ftc_usd = tr.get("us_tax_withheld_usd", "0")
            ftc_inr = tr.get("us_tax_withheld_inr", "0")
            st_inr = tr.get("capital_gain_st_inr", "0")
            lt_inr = tr.get("capital_gain_lt_inr", "0")
            a2_cnt = len(tr.get("fa_a2_accounts", []))
            a3_cnt = tr.get("fa_a3_lot_count", 0)
            imported_lines = [
                f"• <b>US Dividends:</b> <code>${div_usd}</code> (<code>₹{div_inr}</code>)",
                f"• <b>US Tax Withheld (Form 67 Credit):</b> <code>${ftc_usd}</code> (<code>₹{ftc_inr}</code>)",
                f"• <b>Realised Cap Gains:</b> ST <code>₹{st_inr}</code> · LT <code>₹{lt_inr}</code>",
                f"• <b>Schedule FA:</b> <code>{a2_cnt}</code> US broker account · <code>{a3_cnt}</code> equity lots",
            ]
            imported_block = "\n\n" + section(f"📄 Imported US Tax Report ({tr_year})", imported_lines)
            takeaway = (
                f"You paid <b>₹{ftc_inr}</b> in US dividend tax — file <b>Form 67</b> before ITR-2 to claim it back as Foreign Tax Credit, "
                "and report your Alpaca account + holdings in <b>Schedule FA</b> before Jul 31."
            )

        clean_gaps = [
            f"• {_esc(g.replace('Profile field ', '').replace(' is not yet confirmed.', ' not set (use /set_profile)'))}"
            for g in res.data_gaps[:4]
        ]

        msg = (
            f"🧾 <b>India–US Tax Summary ({fy})</b>\n"
            f"{DIVIDER}\n"
            f"• <b>Tax Regime:</b> {regime}  ·  <b>FX Basis:</b> SBI TTBR\n"
            f"• <b>CA Sign-Off:</b> Recommended before final ITR filing"
            f"{imported_block}\n\n"
            f"{insight_callout(takeaway)}\n\n"
            f"{section('📋 Still Needed For Full Filing', clean_gaps or ['✅ All key profile details confirmed!'])}"
        )
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📅 Tax Calendar", callback_data="nav:tax_calendar"),
                    InlineKeyboardButton("✂️ Tax-Loss Harvest", callback_data="nav:tax_harvest"),
                ]
            ]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def tax_calendar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = (
            f"📅 <b>India–US Tax Calendar</b>\n{DIVIDER}\n"
            "🗓️ <b>Jun 15</b> — Advance Tax Q1 (15%)\n"
            "🗓️ <b>Sep 15</b> — Advance Tax Q2 (45%)\n"
            "🗓️ <b>Dec 15</b> — Advance Tax Q3 (75%)\n"
            "🗓️ <b>Mar 15</b> — Advance Tax Q4 (100%)\n"
            "🗓️ <b>Jul 31</b> — ITR-2/3 · Schedule FA/FSI/TR · Form 67\n\n"
            f"{insight_callout('Schedule FA follows the Calendar Year (Jan–Dec), not the Indian Financial Year (Apr–Mar). Always file Form 67 before submitting ITR-2.')}"
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)

    async def review_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if getattr(update, "effective_chat", None) and context and getattr(context, "bot", None):
            await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)
        await update.effective_message.reply_text(
            "🧠 <i>Running your 9-agent CIO review...</i>",
            parse_mode=ParseMode.HTML,
        )
        with session_factory() as db:
            results = run_all_agents(db, redis_client=redis_client, trigger="user_command")
            div = evaluate_diversification(db)
            xirr = compute_provisional_xirr(db)
            snap = (
                db.query(PortfolioSnapshot)
                .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
                .first()
            )
            holdings = (
                db.query(Holding).filter_by(snapshot_id=snap.id).order_by(Holding.market_value_usd.desc()).all()
                if snap
                else []
            )
            recent_news = (
                db.query(NewsEvent).order_by(NewsEvent.event_timestamp.desc()).limit(4).all()
            )

        holdings_brief = ", ".join(
            f"{h.ticker} (${h.market_value_usd}, PnL ${h.unrealised_pnl_usd})"
            for h in holdings
        )
        clusters_brief = ", ".join(
            f"{c.cluster_name}: {c.raw_weight_pct}% raw / {c.leverage_adjusted_pct}% lev"
            for c in div.clusters
        )
        news_brief = "; ".join(f"[{n.ticker}] {n.headline}" for n in recent_news) or "None synced"

        ai_brief = ""
        llm = build_llm_client(get_settings())
        try:
            llm_out = await asyncio.to_thread(
                llm.generate,
                system_prompt=(
                    "You are the Chief Investment Strategist advising an aggressive Indian resident "
                    "investor. Using ONLY the real numbers provided, write 4 crisp, plain-English "
                    "investment takeaways (under 140 words total):\n"
                    "• **Portfolio Pulse:** overall health & return\n"
                    "• **What's Working:** top winners & why they matter\n"
                    "• **Main Risk:** biggest laggards or Tech/Leverage concentration\n"
                    "• **Next Smart Move:** 1 concrete research or rebalancing idea\n"
                    "Do NOT use internal jargon or nag about data-cleaning. Never invent prices or guarantee returns."
                ),
                user_prompt=(
                    f"Total MV: ${snap.total_value_usd if snap else 'N/A'}, "
                    f"Provisional XIRR: {xirr.xirr_pct}% ({xirr.status}), "
                    f"Leverage: {div.total_leverage_multiplier}x.\n"
                    f"Holdings: {holdings_brief}\n"
                    f"Clusters: {clusters_brief}\n"
                    f"Recent News: {news_brief}"
                ),
                tier="cloud_primary",
            )
            if llm_out.available and llm_out.text:
                ai_brief = llm_to_html(llm_out.text)
        except ProviderError:
            pass

        if not ai_brief:
            ai_brief = "<i>AI Strategist is temporarily busy; tap Insights &amp; Risk below for instant deterministic metrics.</i>"

        ok_count = sum(1 for r in results.values() if r.status == "success")
        msg = (
            f"🧠 <b>Executive Portfolio Review</b>  ·  <code>{ok_count}/9 agents</code>\n"
            f"{DIVIDER}\n"
            f"{ai_brief}\n\n"
            "<i>Decision-support only · Not a SEBI/SEC registered advisor.</i>"
        )
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📊 Portfolio", callback_data="nav:portfolio"),
                    InlineKeyboardButton("🧩 Diversification", callback_data="nav:diversification"),
                ],
                [
                    InlineKeyboardButton("🔭 Discover Ideas", callback_data="nav:discover"),
                    InlineKeyboardButton("🧾 Tax", callback_data="nav:tax"),
                ],
            ]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def news_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            events = db.query(NewsEvent).order_by(NewsEvent.event_timestamp.desc()).limit(5).all()
        if not events:
            buttons = InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔄 Sync Live News", callback_data="nav:sync_market")]]
            )
            await update.effective_message.reply_text(
                f"📰 <b>Holdings News</b>\n{DIVIDER}\nNo articles cached yet. Tap below to fetch live Finnhub news.",
                parse_mode=ParseMode.HTML,
                reply_markup=buttons,
            )
            return
        cards = [
            f"<b>[{_esc(ev.ticker or 'MACRO')}]</b> {_esc(ev.headline)}\n"
            f'🔗 <a href="{_esc(ev.source_url)}">{_esc(ev.source_name)}</a>'
            for ev in events
        ]
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔄 Refresh News", callback_data="nav:sync_market")]]
        )
        await update.effective_message.reply_text(
            f"📰 <b>Latest Holdings News</b>\n{DIVIDER}\n" + "\n".join(cards),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
            reply_markup=buttons,
        )

    async def alerts_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            active = db.query(Alert).filter(Alert.acknowledged_at.is_(None)).limit(8).all()
        if not active:
            await update.effective_message.reply_text(
                f"🔔 <b>Active Alerts</b>\n{DIVIDER}\n✅ All clear — no urgent alerts right now.",
                parse_mode=ParseMode.HTML,
            )
            return
        cards = [
            f"🚨 <b>[{a.severity.value}] {_esc(a.title)}</b>\n<i>{_esc(a.action_required)}</i>"
            for a in active
        ]
        await update.effective_message.reply_text(
            f"🔔 <b>Active Alerts ({len(active)})</b>\n{DIVIDER}\n" + "\n".join(cards),
            parse_mode=ParseMode.HTML,
        )

    async def clear_chat_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else 0
        chat_memory.clear(user_id)
        await update.effective_message.reply_text(
            "🧹 <b>Conversation memory cleared.</b> Starting fresh!",
            parse_mode=ParseMode.HTML,
        )

    _GREETINGS = {
        "hi", "hey", "hello", "hola", "namaste", "yo", "sup", "gm",
        "good morning", "good afternoon", "good evening", "hii", "hiii", "heyy",
    }
    _ACKS = {
        "thanks", "thank you", "thx", "ty", "ok", "okay", "cool", "got it",
        "nice", "great", "awesome", "sure", "bye", "goodbye", "cya",
    }

    async def ask_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        raw_text = (update.effective_message.text or "").strip()

        # Route persistent 4-button bottom menu taps cleanly
        if raw_text == BTN_PORTFOLIO:
            await portfolio_cmd(update, context)
            return
        if raw_text == BTN_INSIGHTS:
            await insights_cmd(update, context)
            return
        if raw_text == BTN_TAX:
            await tax_cmd(update, context)
            return
        if raw_text == BTN_ASK_AI:
            await update.effective_message.reply_text(
                f"💬 <b>Ask Me Anything</b>\n{DIVIDER}\n"
                "Just type naturally — no commands needed! Try asking:\n"
                "• <i>\"Which of my stocks is dragging my returns the most?\"</i>\n"
                "• <i>\"Walk me through my FY2026-27 Form 67 &amp; Schedule FA steps\"</i>\n"
                "• <i>\"Should I trim my leveraged ETFs or hold?\"</i>\n"
                "• <i>\"Compare AAPL vs MSFT in my portfolio\"</i>\n\n"
                "<i>Tip: I remember our conversation. Send /clear_chat anytime to start fresh.</i>",
                parse_mode=ParseMode.HTML,
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            return

        question = raw_text[4:].strip() if raw_text.lower().startswith("/ask") else raw_text
        if not question:
            await update.effective_message.reply_text(
                f"💬 <b>Ask Investment OS</b>\n{DIVIDER}\n"
                "Just type your question directly in chat — I know your live holdings, Indian MFs, "
                "risk profile, and imported tax reports.\n\n"
                "<i>Send /clear_chat anytime to reset our conversation thread.</i>",
                parse_mode=ParseMode.HTML,
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            return

        # Handle casual greetings & acknowledgements warmly without dumping portfolio/tax jargon
        norm = re.sub(r"[!?.🙏👋😊👍]+", "", question.lower()).strip()
        if norm in _GREETINGS:
            await update.effective_message.reply_text(
                "👋 Hey! Good to see you.\n\n"
                "What would you like to look at today — your <b>portfolio performance</b>, "
                "<b>risk &amp; diversification</b>, <b>India–US tax filing</b>, or a <b>stock idea</b>?\n\n"
                "<i>Just ask naturally or tap a button below.</i>",
                parse_mode=ParseMode.HTML,
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            return
        if norm in _ACKS:
            await update.effective_message.reply_text(
                "👍 Anytime! Let me know whenever you want to check your portfolio, evaluate a stock, or review taxes.",
                parse_mode=ParseMode.HTML,
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            return

        # Natural-language custom price/FX alert creation (e.g. "Alert me if NVDA drops below 115")
        parsed_alert = parse_natural_price_alert(question)
        if parsed_alert is not None:
            sym, op, target_val = parsed_alert
            with session_factory() as db:
                rule = add_price_alert(db, sym, op, target_val)
            unit = "₹" if rule.symbol == "USDINR" else "$"
            await update.effective_message.reply_text(
                f"🟢 <b>Custom Alert Set</b> (ID <code>{rule.id}</code>)\n{DIVIDER}\n"
                f"▸ Trigger: <b>{_esc(rule.symbol)}</b> {_esc(rule.operator)} <code>{unit}{rule.target}</code>\n"
                "▸ Checked automatically every 30 min · Manage with /alert_price",
                parse_mode=ParseMode.HTML,
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            return

        if getattr(update, "effective_chat", None) and context and getattr(context, "bot", None):
            await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

        user_id = update.effective_user.id if update.effective_user else 0
        quoted_reply = ""
        if (
            update.effective_message
            and getattr(update.effective_message, "reply_to_message", None)
            and getattr(update.effective_message.reply_to_message, "text", None)
        ):
            quoted_reply = f"\n[User replied directly to message]: {update.effective_message.reply_to_message.text[:500]}\n"

        with session_factory() as db:
            ma = evaluate_multi_asset_allocation(db)
            xirr = compute_provisional_xirr(db)
            risk = evaluate_portfolio_risk(db)
            div = evaluate_diversification(db)
            harvest = scan_tax_loss_harvesting(db)
            tax_rules = db.query(TaxRule).filter_by(financial_year="FY2026-27").all()
            profile_rows = db.query(InvestorProfile).all()
            journals = (
                db.query(UserFeedback)
                .filter_by(feedback_type="decision_journal")
                .order_by(UserFeedback.created_at.desc())
                .limit(5)
                .all()
            )
            latest_us = (
                db.query(PortfolioSnapshot)
                .filter_by(source="indmoney_holdings_report")
                .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
                .first()
            )
            us_holdings = (
                db.query(Holding).filter_by(snapshot_id=latest_us.id).all() if latest_us else []
            )
            latest_in = (
                db.query(PortfolioSnapshot)
                .filter_by(source="indian_holdings_report")
                .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
                .first()
            )
            in_holdings = (
                db.query(Holding).filter_by(snapshot_id=latest_in.id).all() if latest_in else []
            )
            latest_tax_imp = (
                db.query(DataImport)
                .filter_by(file_type="indmoney_tax_report")
                .order_by(DataImport.imported_at.desc())
                .first()
            )

        q_ctx = f"{question} {quoted_reply}".lower()
        held_tickers_low = {h.ticker.lower() for h in us_holdings}
        wants_tax = any(
            k in q_ctx
            for k in ("tax", "itr", "form 67", "schedule fa", "fsi", "lrs", "tcs", "dividend", "harvest", "ca ", "capital gain", "fy20", "estate")
        )
        wants_portfolio = (
            wants_tax
            or any(
                k in q_ctx
                for k in ("my ", "portfolio", "holding", "risk", "diversif", "leverag", "pnl", "return", "xirr", "trim", "sell", "rebalanc", "mutual fund", "mf", "sip", "goal", "net worth")
            )
            or any(t in q_ctx for t in held_tickers_low)
        )
        wants_journal = any(k in q_ctx for k in ("journal", "habit", "behavio", "mistake", "fomo", "past decision"))

        ctx_lines = [
            f"Investor Snapshot: Net Worth ₹{ma.total_net_worth_inr:,} ({ma.usd_exposure_pct}% US / {ma.inr_exposure_pct}% India, FX ₹{ma.usd_inr_rate}/$)."
        ]
        if wants_portfolio:
            us_str = ", ".join(f"{h.ticker} (${h.market_value_usd}, PnL ${h.unrealised_pnl_usd})" for h in us_holdings)
            in_str = ", ".join(f"{h.ticker} (₹{h.market_value_usd}, PnL ₹{h.unrealised_pnl_usd})" for h in in_holdings)
            warnings_str = "; ".join(w.message for w in risk.warnings) or "None"
            ctx_lines.extend(
                [
                    f"US Holdings ({latest_us.snapshot_date if latest_us else 'N/A'}): {us_str or 'None'}.",
                    f"India MFs ({latest_in.snapshot_date if latest_in else 'N/A'}): {in_str or 'None'}.",
                    f"US XIRR: {xirr.xirr_pct}% ({xirr.status}) | Effective bets: ~{div.effective_positions_n} | Leverage: {div.total_leverage_multiplier}x | Warnings: {warnings_str}.",
                ]
            )
        else:
            # General market/stock research query: keep context tiny (saves ~70% input tokens!)
            ctx_lines.append(f"Current US tickers held: {', '.join(sorted(h.ticker for h in us_holdings)) or 'None'}.")

        if wants_tax:
            tax_str = "; ".join(f"{r.rule_name} ({r.jurisdiction})" for r in tax_rules)
            missing_profile = ", ".join(
                p.field_key.replace("_", " ")
                for p in profile_rows
                if p.field_value.get("value") is None and "target_inr" not in p.field_value
            ) or "None"
            harvest_tickers = ", ".join(c.ticker for c in harvest.candidates) or "None"
            tax_report_str = "None uploaded yet."
            if latest_tax_imp and latest_tax_imp.reconciliation_summary:
                tr = latest_tax_imp.reconciliation_summary
                tax_report_str = (
                    f"{tr.get('tax_year')}: Div ${tr.get('dividend_total_usd')} (₹{tr.get('dividend_total_inr')}), "
                    f"US Tax Withheld ${tr.get('us_tax_withheld_usd')} (₹{tr.get('us_tax_withheld_inr')}), "
                    f"Cap Gains ST ₹{tr.get('capital_gain_st_inr')} / LT ₹{tr.get('capital_gain_lt_inr')}, "
                    f"FA: {len(tr.get('fa_a2_accounts', []))} acct / {tr.get('fa_a3_lot_count')} lots."
                )
            ctx_lines.extend(
                [
                    f"Imported Tax Report: {tax_report_str}",
                    f"FY2026-27 Tax Rules: {tax_str}.",
                    f"Harvestable Losses: -${harvest.total_harvestable_loss_usd} (-₹{harvest.total_harvestable_loss_inr}) in {harvest_tickers}.",
                    f"Unconfirmed profile items: {missing_profile}.",
                ]
            )

        if wants_journal:
            journal_str = "; ".join(j.user_note for j in journals) or "None"
            ctx_lines.append(f"Decision Journal: {journal_str}.")

        grounding = "\n".join(ctx_lines)

        # Live verified tool lookup (Finnhub quotes/news + FMP fundamentals + trade simulator)
        cfg = get_settings()
        with session_factory() as db:
            live_tools_block = await asyncio.to_thread(gather_live_tool_context, db, question, cfg)
        if live_tools_block:
            grounding += f"\n\n=== LIVE VERIFIED TOOL DATA ===\n{live_tools_block}"

        prior_chat = chat_memory.format_for_prompt(user_id)
        llm = build_llm_client(cfg)
        try:
            reply = await asyncio.to_thread(
                llm.generate,
                system_prompt=(
                    "You are Investment OS, a sharp, friendly personal wealth & India-US tax advisor.\n"
                    "Return STRICT JSON ONLY (no markdown prose outside JSON) matching this schema:\n"
                    "{\n"
                    '  "title": "Emoji + short 3-5 word title (e.g. 🧾 FY2026-27 Tax Plan)",\n'
                    '  "tldr": "One crisp plain-English sentence directly answering the user (<= 20 words).",\n'
                    '  "summary_bullets": ["2 to 4 ultra-short scannable insights (<= 14 words each)"],\n'
                    '  "metrics": [{"label": "Short metric name", "value": "Exact formatted figure"}],\n'
                    '  "next_steps": ["2 to 3 concrete actionable next steps (<= 14 words each)"]\n'
                    "}\n"
                    "RULES:\n"
                    "1. Answer ONLY what the user asked in their latest message — never write paragraphs.\n"
                    "2. Use ONLY verified numbers from context; never invent prices/tax rates or claim to execute trades.\n"
                    "3. Keep every bullet punchy & scannable for mobile Telegram. Omit empty arrays if not applicable."
                ),
                user_prompt=(
                    f"=== INVESTOR CONTEXT (use only what is relevant to the user's question) ===\n{grounding}\n\n"
                    f"=== CONVERSATION HISTORY ===\n{prior_chat}\n"
                    f"{quoted_reply}\n"
                    f"=== USER MESSAGE ===\n{question}"
                ),
                tier="cloud_primary",
            )
            if reply.available and reply.text:
                card = parse_tabbed_answer(reply.text)
                card_id = cards.save(card)
                msg_html, kb = render_tabbed_card(card, card_id, active_tab="summary")
                memory_text = card.tldr + (" " + "; ".join(card.summary_bullets) if card.summary_bullets else "")
                chat_memory.append(user_id, "user", question)
                chat_memory.append(user_id, "assistant", memory_text.strip() or reply.text)
                await update.effective_message.reply_text(
                    msg_html,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
                return
        except ProviderError:
            pass

        # Clean fallback when AI provider is temporarily unavailable / rate-limited
        q_low = question.lower()
        if any(k in q_low for k in ("tax", "lrs", "form 67", "schedule fa", "dividend")):
            await tax_cmd(update, context)
        elif any(k in q_low for k in ("risk", "concentration", "leverag", "diversif")):
            await insights_cmd(update, context)
        elif any(k in q_low for k in ("holding", "position", "stock")):
            await holdings_cmd(update, context)
        elif any(k in q_low for k in ("portfolio", "net worth", "value", "pnl", "return")):
            await portfolio_cmd(update, context)
        else:
            await update.effective_message.reply_text(
                "⏳ My AI assistant is momentarily busy (rate limit). Try asking again in a few seconds, "
                "or tap one of the menu buttons below for instant live metrics!",
                parse_mode=ParseMode.HTML,
                reply_markup=MAIN_MENU_KEYBOARD,
            )

    return {
        "portfolio": portfolio_cmd,
        "holdings": holdings_cmd,
        "insights": insights_cmd,
        "sync_market": sync_market_cmd,
        "market": market_cmd,
        "opportunities": opportunities_cmd,
        "discover": discover_cmd,
        "watchlist": watchlist_cmd,
        "watch_add": watch_add_cmd,
        "watch_remove": watch_remove_cmd,
        "risk": risk_cmd,
        "diversification": diversification_cmd,
        "tax": tax_cmd,
        "tax_calendar": tax_calendar_cmd,
        "review": review_cmd,
        "news": news_cmd,
        "alerts": alerts_cmd,
        "ask": ask_cmd,
        "clear_chat": clear_chat_cmd,
    }


def build_document_upload_handler(
    session_factory: Callable[[], Session],
    archive_dir: Path = Path("/app/data/imports/archive"),
):
    """Allow authorized user to drop INDmoney .xlsx/.csv files directly in Telegram."""

    async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        doc = update.effective_message.document if update.effective_message else None
        if doc is None or not doc.file_name:
            return
        fname = doc.file_name
        suffix = Path(fname).suffix.lower()
        if suffix not in (".xlsx", ".csv"):
            await update.effective_message.reply_text(
                "⛔ Please send an INDmoney <code>.xlsx</code> or <code>.csv</code> file.",
                parse_mode=ParseMode.HTML,
            )
            return

        tg_file = await doc.get_file()
        with tempfile.TemporaryDirectory() as tmp:
            local_path = Path(tmp) / Path(fname).name
            await tg_file.download_to_drive(custom_path=str(local_path))
            with session_factory() as db:
                try:
                    pipeline = ImportPipeline(db, archive_dir=archive_dir)
                    res = pipeline.import_file(local_path, actor=f"user:{update.effective_user.id}")
                    summary = reconcile_latest_snapshot(db, persist_findings=True)
                    msg = (
                        f"📥 <b>US Import Complete</b>\n{DIVIDER}\n"
                        ""
                        f"• File: <code>{_esc(res.filename)}</code>\n"
                        f"• Type: <code>{res.report_type}</code>  |  Status: <code>{res.status}</code>\n"
                        f"• Inserted: <code>{res.rows_inserted}</code>  |  Duplicates: <code>{res.rows_skipped_duplicate}</code>\n"
                        f"• Findings: <code>{len(res.findings)}</code>  |  Open issues: <code>{summary.open_issues_count}</code>"
                        ""
                    )
                    buttons = InlineKeyboardMarkup(
                        [[InlineKeyboardButton("📊 View Updated Portfolio", callback_data="nav:portfolio")]]
                    )
                except ValueError:
                    try:
                        tax_res = import_indmoney_tax_report(
                            db,
                            local_path,
                            archive_dir=archive_dir,
                            actor=f"user:{update.effective_user.id}",
                        )
                        disc_line = (
                            f"\n⚠️ <b>Discrepancies:</b> {_esc('; '.join(tax_res.discrepancies))}"
                            if tax_res.discrepancies
                            else ""
                        )
                        msg = (
                            f"🧾 <b>INDmoney US Tax Report Imported ({_esc(tax_res.tax_year)})</b>\n{DIVIDER}\n"
                            ""
                            f"• File: <code>{_esc(tax_res.filename)}</code>  |  Status: <code>{tax_res.status}</code>\n"
                            f"• Dividends: <code>{tax_res.dividends_inserted}</code> new (<code>{tax_res.dividends_skipped_duplicate}</code> dupes)  |  SBI TTBR: <code>{tax_res.sbi_ttbr_rates_inserted}</code> rates\n"
                            f"• Total Dividend Income: <code>${tax_res.dividend_total_usd:,.2f}</code> (<code>₹{tax_res.dividend_total_inr:,.2f}</code>)\n"
                            f"• US Tax Withheld (Form 67 FTC): <code>${tax_res.us_tax_withheld_usd:,.2f}</code> (<code>₹{tax_res.us_tax_withheld_inr:,.2f}</code>)\n"
                            f"• Realised Cap Gains: ST <code>₹{tax_res.capital_gain_st_inr:,.2f}</code>  |  LT <code>₹{tax_res.capital_gain_lt_inr:,.2f}</code>\n"
                            f"• Schedule FA: <code>{tax_res.fa_a2_count}</code> custodial (A2)  |  <code>{tax_res.fa_a3_lot_count}</code> equity lots (A3)"
                            f"{disc_line}"
                            "\n"
                            "<i>PAN &amp; raw account numbers are never stored. You can now ask me anything about your FY tax filing!</i>"
                        )
                        buttons = InlineKeyboardMarkup(
                            [[InlineKeyboardButton("🧾 View Tax Radar", callback_data="nav:tax")]]
                        )
                    except ValueError:
                        try:
                            in_res = import_indian_holdings(db, local_path, actor=f"user:{update.effective_user.id}")
                            msg = (
                                f"🇮🇳 <b>Indian Holdings Import Complete</b>\n{DIVIDER}\n"
                                ""
                                f"• File: <code>{_esc(fname)}</code>\n"
                                f"• Status: <code>{in_res['status']}</code>  |  Positions: <code>{in_res['positions']}</code>\n"
                                f"• Total Value: <code>₹{in_res['total_value_inr']}</code>"
                                ""
                            )
                            buttons = InlineKeyboardMarkup(
                                [[InlineKeyboardButton("🌐 View Multi-Asset Net Worth", callback_data="nav:assets")]]
                            )
                        except ValueError:
                            try:
                                from investment_os.engines.sip_schedule import (
                                    import_sip_schedule_csv,
                                )

                                sip_res = import_sip_schedule_csv(db, local_path)
                                msg = (
                                    f"💠 <b>Recurring SIP Schedule Imported</b>\n{DIVIDER}\n"
                                    f"• File: <code>{_esc(fname)}</code>\n"
                                    f"• Imported SIPs: <code>{sip_res['imported_count']}</code>\n"
                                    f"• Tickers: <code>{_esc(', '.join(sip_res['tickers']))}</code>\n"
                                    "<i>Run /sips to view your full schedule &amp; Live MTM overlay.</i>"
                                )
                                buttons = InlineKeyboardMarkup(
                                    [[InlineKeyboardButton("📊 View Updated Portfolio", callback_data="nav:portfolio")]]
                                )
                            except ValueError:
                                msg = (
                                    f"⚠️ <b>Unrecognized Spreadsheet Format</b>\n{DIVIDER}\n"
                                    f"Could not detect headers in <code>{_esc(fname)}</code>.\n\n"
                                    "<b>Supported .xlsx / .csv uploads:</b>\n"
                                    "• INDmoney US Trades Report\n"
                                    "• INDmoney US Holdings Report\n"
                                    "• INDmoney US Stocks Tax Report (Summary / FSI / TR / FA / Form 67)\n"
                                    "• Indian Equities / Mutual Funds Holdings export\n"
                                    "• Recurring SIP Schedule CSV (ticker,amount,currency,frequency,next_installment_date)"
                                )
                                buttons = None

        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    return handle_document


def build_callback_handler(
    session_factory: Callable[[], Session],
    redis_client=None,
    tab_store: TabCardStore | None = None,
):
    """Handle 1-tap inline buttons for tabbed AI cards, watchlist add/remove, and quick nav."""
    from investment_os.bot.handlers.phase9 import build_phase9_handlers
    from investment_os.bot.handlers.pro_tools import build_pro_tools_handlers
    from investment_os.bot.handlers.v3_tools import build_v3_handlers

    cards = tab_store or TabCardStore(redis_client=redis_client)
    nav_handlers = {
        **build_intelligence_handlers(session_factory, redis_client=redis_client, tab_store=cards),
        **build_phase9_handlers(session_factory),
        **build_pro_tools_handlers(session_factory),
        **build_v3_handlers(session_factory, redis_client=redis_client, tab_store=cards),
    }

    async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None or not query.data:
            return
        parts = query.data.split(":")

        # Interactive in-place tab switching for AI answers: tab:<card_id>:<tab_name>
        if len(parts) == 3 and parts[0] == "tab":
            card_id, target_tab = parts[1], parts[2]
            card = cards.get(card_id)
            if card is None:
                await query.answer("This card expired — ask again to refresh!", show_alert=False)
                return
            await query.answer()
            msg_html, kb = render_tabbed_card(card, card_id, active_tab=target_tab)
            with contextlib.suppress(BadRequest):
                await query.edit_message_text(msg_html, parse_mode=ParseMode.HTML, reply_markup=kb)
            return

        await query.answer()

        if len(parts) == 2 and parts[0] == "nav" and parts[1] in nav_handlers:
            await nav_handlers[parts[1]](update, context)
            return

        if len(parts) != 3 or parts[0] != "watch":
            return
        action, ticker = parts[1], parts[2].strip().upper()
        user_id = update.effective_user.id if update.effective_user else "unknown"

        with session_factory() as db:
            if action == "add":
                sec = db.get(SecurityMaster, ticker)
                if sec is None:
                    db.add(
                        SecurityMaster(
                            ticker=ticker,
                            exchange="US",
                            company_name=ticker,
                            asset_class=AssetClass.US_EQUITY,
                            currency="USD",
                            in_phase1_universe=True,
                            is_leveraged=False,
                            is_active=True,
                            classification_source="telegram_discover_user_approved",
                            classification_epistemic=EpistemicType.USER_PROVIDED,
                        )
                    )
                    db.flush()
                if db.get(WatchlistItem, ticker) is None:
                    db.add(
                        WatchlistItem(
                            ticker=ticker,
                            status="watching",
                            rationale="Added via /discover 1-tap button",
                            added_by=f"user:{user_id}",
                        )
                    )
                    db.commit()
                    reply = f"✅ Added <b>{ticker}</b> to your /watchlist!"
                else:
                    reply = f"⭐ <b>{ticker}</b> is already in your /watchlist."
            elif action == "del":
                item = db.get(WatchlistItem, ticker)
                if item is not None:
                    db.delete(item)
                    db.commit()
                    reply = f"🗑️ Removed <b>{ticker}</b> from your /watchlist."
                else:
                    reply = f"<b>{ticker}</b> was already removed."
            else:
                return

        if query.message:
            await query.message.reply_text(reply, parse_mode=ParseMode.HTML)

    return handle_callback
