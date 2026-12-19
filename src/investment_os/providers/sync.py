"""Live market data sync service: Finnhub quotes/news + Frankfurter USD/INR -> DB."""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from investment_os.core.config import Settings
from investment_os.db.models import (
    EpistemicType,
    FxRate,
    Holding,
    MarketPrice,
    NewsEvent,
    PortfolioSnapshot,
    SecurityMaster,
    WatchlistItem,
)
from investment_os.providers.base import ProviderError
from investment_os.providers.fx.frankfurter import FrankfurterFxProvider
from investment_os.providers.macro.fred import FredProvider
from investment_os.providers.market.finnhub import FinnhubProvider


async def sync_phase1_market_data(db: Session, settings: Settings) -> dict[str, Any]:
    """Fetch and persist latest quotes, 3-day news, and USD/INR FX for all held + Phase 1 + watchlist tickers."""
    ticker_set: set[str] = {
        s.ticker
        for s in db.query(SecurityMaster).filter_by(in_phase1_universe=True, is_active=True).all()
    }
    latest_snap = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    if latest_snap is not None:
        ticker_set.update(
            h.ticker for h in db.query(Holding).filter_by(snapshot_id=latest_snap.id).all()
        )
    ticker_set.update(w.ticker for w in db.query(WatchlistItem).all())
    # Also include active US SIP tickers (e.g. ARKK, SNDK) so Live MTM has fresh quotes
    from investment_os.engines.sip_schedule import list_sip_rules

    for sip in list_sip_rules(db, active_only=True):
        if sip.asset_class != "in_mf":
            ticker_set.add(sip.ticker.upper())
    tickers = sorted(ticker_set)
    quotes_saved = 0
    news_saved = 0
    fx_saved = False
    errors: list[str] = []

    if settings.finnhub_api_key:
        finnhub = FinnhubProvider(settings.finnhub_api_key)
        today = datetime.now(UTC).date()
        start = today - timedelta(days=3)

        for ticker in tickers:
            try:
                q = await finnhub.get_quote(ticker)
                exists = (
                    db.query(MarketPrice)
                    .filter_by(
                        ticker=q.ticker,
                        price_timestamp=q.price_timestamp,
                        source_name=q.source_name,
                    )
                    .first()
                )
                if exists is None:
                    db.add(
                        MarketPrice(
                            ticker=q.ticker,
                            price_timestamp=q.price_timestamp,
                            open=q.open_usd,
                            high=q.high_usd,
                            low=q.low_usd,
                            close=q.price_usd,
                            currency=q.currency,
                            is_delayed=q.is_delayed,
                            source_name=q.source_name,
                            source_url=q.source_url,
                            fetched_at=q.fetched_at,
                        )
                    )
                    quotes_saved += 1
            except ProviderError as exc:
                errors.append(f"quote:{ticker}:{exc}")

            try:
                articles = await finnhub.get_company_news(ticker, start, today)
                for art in articles[:3]:
                    c_hash = hashlib.sha256(
                        f"{ticker}|{art.headline}|{art.source_url}".encode()
                    ).hexdigest()
                    if db.query(NewsEvent.id).filter_by(content_hash=c_hash).first() is None:
                        db.add(
                            NewsEvent(
                                ticker=ticker,
                                event_type=art.event_type,
                                headline=art.headline,
                                summary=art.summary or art.headline,
                                event_timestamp=art.event_timestamp,
                                content_hash=c_hash,
                                epistemic_type=EpistemicType.VERIFIED_FACT,
                                source_name=art.publisher,
                                source_url=art.source_url,
                                fetched_at=art.fetched_at,
                            )
                        )
                        news_saved += 1
            except ProviderError as exc:
                errors.append(f"news:{ticker}:{exc}")
    else:
        errors.append("FINNHUB_API_KEY not configured")

    try:
        fx = await FrankfurterFxProvider().get_usd_inr_spot()
        existing_fx = (
            db.query(FxRate)
            .filter_by(pair=fx.pair, rate_date=fx.rate_date, rate_type=fx.rate_type)
            .first()
        )
        if existing_fx is None:
            db.add(
                FxRate(
                    pair=fx.pair,
                    rate_date=fx.rate_date,
                    rate=fx.rate,
                    rate_type=fx.rate_type,
                    source_name=fx.source_name,
                    source_url=fx.source_url,
                    fetched_at=fx.fetched_at,
                )
            )
            fx_saved = True
    except ProviderError as exc:
        errors.append(f"fx:{exc}")

    macro_saved = 0
    if settings.fred_api_key:
        fred = FredProvider(settings.fred_api_key)
        for sid, label in (("DGS10", "US 10Y Treasury Yield"), ("FEDFUNDS", "US Fed Funds Rate")):
            try:
                pts = await fred.get_latest_observations(sid, limit=1)
                if pts:
                    pt = pts[0]
                    headline = f"{label}: {pt.value}% (as of {pt.observation_date})"
                    c_hash = hashlib.sha256(f"FRED|{sid}|{pt.observation_date}|{pt.value}".encode()).hexdigest()
                    if db.query(NewsEvent.id).filter_by(content_hash=c_hash).first() is None:
                        db.add(
                            NewsEvent(
                                ticker=None,
                                event_type="macro_indicator",
                                headline=headline,
                                summary=f"Official St. Louis Fed ({sid}) observation.",
                                event_timestamp=pt.fetched_at,
                                content_hash=c_hash,
                                epistemic_type=EpistemicType.VERIFIED_FACT,
                                source_name="FRED",
                                source_url=pt.source_url,
                                fetched_at=pt.fetched_at,
                            )
                        )
                        macro_saved += 1
            except ProviderError as exc:
                errors.append(f"fred:{sid}:{exc}")

    db.commit()
    return {
        "tickers_checked": len(tickers),
        "quotes_saved": quotes_saved,
        "news_saved": news_saved,
        "macro_saved": macro_saved,
        "fx_saved": fx_saved,
        "errors": errors,
        "synced_on": date.today().isoformat(),
    }
