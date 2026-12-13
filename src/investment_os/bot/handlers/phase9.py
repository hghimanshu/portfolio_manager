"""Phase 9 Multi-Asset Telegram commands: /assets, /discover_india, /discover_etfs, /discover_bonds."""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from sqlalchemy.orm import Session
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from investment_os.bot.formatting import DIVIDER, esc, progress_bar
from investment_os.core.config import get_settings
from investment_os.engines.multi_asset import enable_phase_9, evaluate_multi_asset_allocation
from investment_os.providers.base import ProviderError
from investment_os.providers.india.amfi import CURATED_INDIA_DIRECT_MFS, AmfiMfProvider
from investment_os.providers.llm.clients import build_llm_client
from investment_os.providers.market.finnhub import FinnhubProvider

_US_BOND_ETFS: list[tuple[str, str, str, str]] = [
    ("SGOV", "iShares 0–3M US Treasury", "USD T-Bill Cash Yield", "Near-zero duration; USD cash parking"),
    ("IEF", "iShares 7–10Y US Treasury", "Core Sovereign Hedge", "Rallies in recessions / Fed rate cuts"),
    ("TIP", "iShares TIPS Bond ETF", "Inflation-Protected", "Principal adjusts with US CPI inflation"),
    ("LQD", "iShares IG Corporate Bond", "Investment-Grade Yield", "Higher coupon than Treasuries; credit spread risk"),
]


def build_phase9_handlers(session_factory: Callable[[], Session]):
    """Build visually polished Phase 9 multi-asset & institutional fixed-income handlers."""

    async def assets_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_factory() as db:
            enable_phase_9(db)
            rep = evaluate_multi_asset_allocation(db)

        bucket_lines = [
            f"{b.label}\n"
            f"<code>{progress_bar(b.weight_pct, 10)}</code> <code>{b.weight_pct:>5}%</code>  •  "
            f"<code>₹{b.value_inr:,}</code> ({b.positions_count})"
            for b in rep.buckets
        ]
        buckets_block = (
            "<blockquote>" + "\n\n".join(bucket_lines) + "</blockquote>"
            if bucket_lines
            else "<blockquote>No holdings loaded yet.</blockquote>"
        )
        missing_block = (
            "\n📥 <b>Add Remaining Sleeves (drop CSV/XLSX here):</b>\n"
            + "\n".join(f"• <i>{esc(m)}</i>" for m in rep.missing_sleeves)
            if rep.missing_sleeves
            else "\n✅ <i>All multi-asset sleeves connected!</i>"
        )

        msg = (
            f"🌐 <b>Multi-Asset Net Worth (Phase 9)</b>\n"
            f"{DIVIDER}\n"
            "<blockquote>"
            f"💰 <b>Tracked Net Worth:</b> <code>₹{rep.total_net_worth_inr:,}</code>\n"
            f"💱 <b>Currency Split:</b> 🇺🇸 <code>{rep.usd_exposure_pct}%</code> USD  ·  🇮🇳 <code>{rep.inr_exposure_pct}%</code> INR\n"
            f"🎯 <b>₹5 Cr (2030) Goal:</b> <code>{progress_bar(rep.goal_progress_pct, 10)}</code> <code>{rep.goal_progress_pct}%</code>"
            "</blockquote>\n\n"
            f"📊 <b>Asset-Class Breakdown</b>\n{buckets_block}"
            f"{missing_block}"
        )
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🇮🇳 India Stocks & MFs", callback_data="nav:discover_india"),
                    InlineKeyboardButton("🏛️ Bonds & High Yield", callback_data="nav:discover_bonds"),
                ],
                [
                    InlineKeyboardButton("🪙 ETFs & Gold", callback_data="nav:discover_etfs"),
                    InlineKeyboardButton("📊 US Portfolio", callback_data="nav:portfolio"),
                ],
            ]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=buttons)

    async def discover_india_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(
            "🇮🇳 <i>Fetching live AMFI Mutual Fund NAVs/CAGR &amp; scouting institutional Indian equities...</i>",
            parse_mode=ParseMode.HTML,
        )
        amfi = AmfiMfProvider()
        mf_cards: list[str] = []
        for code, short_name, cat in CURATED_INDIA_DIRECT_MFS[:3]:
            try:
                snap = await amfi.get_scheme_snapshot(code, category=cat)
                c1 = f"<code>{snap.cagr_1y_pct:+}%</code>" if snap.cagr_1y_pct is not None else "—"
                c3 = f"<code>{snap.cagr_3y_pct:+}%</code>" if snap.cagr_3y_pct is not None else "—"
                mf_cards.append(
                    f"<blockquote>📈 <b>{esc(short_name)}</b> (<i>{esc(cat)}</i>)\n"
                    f"💵 NAV <code>₹{snap.nav_inr}</code> ({snap.nav_date}) · 1Y {c1} · 3Y {c3}</blockquote>"
                )
            except ProviderError:
                continue

        settings = get_settings()
        llm = build_llm_client(settings)
        eq_cards: list[str] = []
        btns: list[InlineKeyboardButton] = []
        try:
            resp = llm.generate(
                system_prompt=(
                    "You are a veteran institutional India equity CIO. Prioritize ROIC, clean governance, "
                    "and low overlap with US mega-cap tech. Return ONLY a valid JSON array."
                ),
                user_prompt=(
                    "Client holds US Tech + Gold. Pick 2 high-conviction NSE Nifty 50/Next 50 Indian stocks "
                    "(Banks/Financials, Industrials/Infra, or Healthcare — NO penny stocks). "
                    "JSON keys: ticker (NSE symbol), name, sector, why (max 9 words), risk (max 7 words)."
                ),
                tier="cloud_primary",
            )
            if resp.available and resp.text:
                match = re.search(r"\[.*\]", resp.text, flags=re.DOTALL)
                ideas = json.loads(match.group(0) if match else resp.text)
                for idea in ideas[:2]:
                    sym = re.sub(r"[^A-Z0-9_-]", "", str(idea.get("ticker", "")).upper())[:14]
                    if not sym:
                        continue
                    eq_cards.append(
                        f"<blockquote>🇮🇳 <b>{sym}</b> — {esc(idea.get('name', sym))} (<i>{esc(idea.get('sector', 'NSE'))}</i>)\n"
                        f"✅ {esc(idea.get('why', ''))}\n"
                        f"⚠️ {esc(idea.get('risk', ''))}</blockquote>"
                    )
                    btns.append(InlineKeyboardButton(f"➕ Watch {sym}", callback_data=f"watch:add:{sym}"))
        except (ProviderError, ValueError):
            pass

        msg = (
            f"🇮🇳 <b>CIO India Briefing — Live AMFI MFs &amp; Equities</b>\n"
            f"{DIVIDER}\n"
            "<b>Direct Mutual Funds (Live AMFI NAV &amp; CAGR):</b>\n"
            + ("\n".join(mf_cards) or "<blockquote><i>AMFI feed temporarily unavailable.</i></blockquote>")
            + "\n\n<b>Institutional NSE Equity Ideas:</b>\n"
            + ("\n".join(eq_cards) or "<blockquote><i>Try refreshing for NSE equity ideas.</i></blockquote>")
            + "\n<i>Historical CAGR is not guaranteed. Verify live NSE quotes on your broker.</i>"
        )
        kb = []
        if btns:
            kb.append(btns)
        kb.append(
            [
                InlineKeyboardButton("🏛️ India/US Bonds & Yield", callback_data="nav:discover_bonds"),
                InlineKeyboardButton("🔄 Refresh", callback_data="nav:discover_india"),
            ]
        )
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

    async def discover_etfs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(
            "🪙 <i>CIO Scout scanning non-leveraged ETFs &amp; commodities with live Finnhub quotes...</i>",
            parse_mode=ParseMode.HTML,
        )
        settings = get_settings()
        llm = build_llm_client(settings)
        prompt = (
            "Client holds SGOL (Gold), COPX (Copper), TQQQ (3x Nasdaq), USD (2x Semis) and US Big Tech. "
            "As a senior institutional multi-asset CIO, pick 3 liquid, NON-LEVERAGED US ETFs "
            "(e.g., S&P 500 Equal-Weight, International Developed ex-US, Quality Dividend, Silver/Broad Commodities — "
            "strictly NO 2x/3x leveraged ETFs, NOT SGOL/COPX/TQQQ/USD). "
            "Return ONLY a JSON array: ticker, name, category, why (max 9 words), risk (max 7 words)."
        )
        try:
            resp = llm.generate(
                system_prompt="Return ONLY a valid JSON array. Institutional quality, ultra-concise.",
                user_prompt=prompt,
                tier="cloud_primary",
            )
        except ProviderError as exc:
            await update.effective_message.reply_text(f"⚠️ Unavailable: {esc(exc)}", parse_mode=ParseMode.HTML)
            return

        if not resp.available or not resp.text:
            await update.effective_message.reply_text("⚠️ LLM not configured.", parse_mode=ParseMode.HTML)
            return

        match = re.search(r"\[.*\]", resp.text, flags=re.DOTALL)
        try:
            ideas = json.loads(match.group(0) if match else resp.text)
        except ValueError:
            await update.effective_message.reply_text("⚠️ Could not format ETF ideas. Try /discover_etfs again.")
            return

        finnhub = FinnhubProvider(settings.finnhub_api_key) if settings.finnhub_api_key else None
        cards = []
        btns: list[InlineKeyboardButton] = []
        for idea in ideas[:4]:
            sym = str(idea.get("ticker", "")).strip().upper()
            if not sym or not sym.isalpha() or sym in {"SGOL", "COPX", "TQQQ", "USD"}:
                continue
            price_str = "—"
            if finnhub is not None:
                try:
                    q = await finnhub.get_quote(sym)
                    price_str = f"${q.price_usd:,.2f}"
                except ProviderError:
                    continue
            cards.append(
                f"<blockquote>🪙 <b>{sym}</b> — {esc(idea.get('name', sym))}\n"
                f"💵 <code>{price_str}</code>  •  🏷️ <i>{esc(idea.get('category', 'ETF'))}</i>\n"
                f"✅ {esc(idea.get('why', ''))}\n"
                f"⚠️ {esc(idea.get('risk', ''))}</blockquote>"
            )
            btns.append(InlineKeyboardButton(f"➕ Watch {sym}", callback_data=f"watch:add:{sym}"))
            if len(cards) == 3:
                break

        msg = (
            f"🪙 <b>CIO Scout — Non-Leveraged ETFs &amp; Commodities</b>\n"
            f"<i>Live Finnhub-verified prices · Zero leveraged decay</i>\n"
            f"{DIVIDER}\n"
            + "\n".join(cards)
        )
        kb = [btns, [InlineKeyboardButton("🏛️ Bonds & Yield", callback_data="nav:discover_bonds")]]
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

    async def discover_bonds_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Institutional Fixed-Income, Sovereign, REIT/InvIT & Tax-Smart Yield Briefing (30% Slab)."""
        await update.effective_message.reply_text(
            "🏛️ <i>Building institutional Fixed-Income &amp; Tax-Smart Yield briefing (30% slab)...</i>",
            parse_mode=ParseMode.HTML,
        )
        settings = get_settings()
        finnhub = FinnhubProvider(settings.finnhub_api_key) if settings.finnhub_api_key else None

        us_cards: list[str] = []
        watch_btns: list[InlineKeyboardButton] = []
        for ticker, name, role, edge in _US_BOND_ETFS:
            price_str = "—"
            if finnhub is not None:
                try:
                    q = await finnhub.get_quote(ticker)
                    price_str = f"${q.price_usd:,.2f}"
                except ProviderError:
                    pass
            us_cards.append(
                f"• <b>{ticker}</b> ({name}) — <code>{price_str}</code>\n"
                f"  <i>{role}: {edge}</i>"
            )
            watch_btns.append(InlineKeyboardButton(f"➕ {ticker}", callback_data=f"watch:add:{ticker}"))

        msg = (
            f"🏛️ <b>CIO Fixed Income &amp; Hidden Yield Desk</b>\n"
            f"<i>Tailored for an Indian Resident in the 30% Tax Slab</i>\n"
            f"{DIVIDER}\n\n"
            "🇮🇳 <b>Under-Used India Tax-Smart Yield Instruments</b>\n"
            "<blockquote>"
            "1. <b>Arbitrage Funds (Direct)</b> — Cash/emergency parking taxed like <i>equity</i> instead of 30% FD slab. Massive post-tax edge over bank FDs.\n\n"
            "2. <b>Sovereign Gold Bonds (Secondary NSE)</b> — 2.5% p.a. fixed interest + <i>tax-free capital gain if held to maturity</i> (compare vs SGOL!). Watch secondary liquidity.\n\n"
            "3. <b>SEBI-Regulated REITs &amp; InvITs</b> (e.g. Embassy REIT, Mindspace REIT, IndiGrid InvIT) — Institutional commercial real estate &amp; power grids paying quarterly cash distributions. <i>Check dividend vs interest vs debt-repayment tax split with CA.</i>\n\n"
            "4. <b>RBI Retail Direct G-Secs &amp; AAA/AA+ Senior Secured NCDs</b> — Direct sovereign bonds (zero default risk) or listed investment-grade NCDs. <i>Avoid unrated high-yield bonds!</i>"
            "</blockquote>\n\n"
            "🇺🇸 <b>US Treasury &amp; Credit ETFs (Live Finnhub Prices)</b>\n"
            "<blockquote>" + "\n".join(us_cards) + "</blockquote>\n"
            "<i>Advisory only · Confirm post-tax yields &amp; credit ratings before investing.</i>"
        )
        kb = [
            watch_btns[:2],
            watch_btns[2:],
            [InlineKeyboardButton("🌐 Multi-Asset Dashboard", callback_data="nav:assets")],
        ]
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

    return {
        "assets": assets_cmd,
        "discover_india": discover_india_cmd,
        "discover_etfs": discover_etfs_cmd,
        "discover_bonds": discover_bonds_cmd,
    }
