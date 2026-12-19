"""Free public EOD historical daily OHLCV provider (Stooq CSV) for risk metrics & Benchmark PME.

Strictly read-only public market data (no API key or brokerage credentials required).
Persists daily closing bars idempotently into `market_prices` (Decimal arithmetic only).
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from sqlalchemy.orm import Session

from investment_os.db.models import (
    AssetClass,
    Holding,
    MarketPrice,
    PortfolioSnapshot,
    SecurityMaster,
)
from investment_os.engines.sip_schedule import list_sip_rules

BENCHMARK_TICKERS = ("VOO", "QQQ")
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5y&interval=1d"
STOOQ_DAILY_URL = "https://stooq.com/q/d/l/?s={symbol}.us&i=d"


def _ensure_benchmark_securities(db: Session) -> None:
    meta = {
        "VOO": "Vanguard S&P 500 ETF (Benchmark)",
        "QQQ": "Invesco QQQ Trust (Nasdaq-100 Benchmark)",
    }
    for sym, name in meta.items():
        if db.query(SecurityMaster).filter_by(ticker=sym).first() is None:
            db.add(
                SecurityMaster(
                    ticker=sym,
                    company_name=name,
                    exchange="US",
                    asset_class=AssetClass.ETF,
                    currency="USD",
                    in_phase1_universe=False,
                    is_leveraged=False,
                    is_active=True,
                )
            )
    db.flush()


def parse_stooq_csv(
    ticker: str,
    csv_text: str,
    *,
    since_date: date | None = None,
) -> list[dict[str, Any]]:
    """Parse Stooq daily OHLCV CSV text into Decimal bar dicts."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    bars: list[dict[str, Any]] = []
    for row in reader:
        raw_dt = (row.get("Date") or "").strip()
        raw_close = (row.get("Close") or "").strip()
        if not raw_dt or not raw_close or raw_close.lower() == "null":
            continue
        try:
            d = date.fromisoformat(raw_dt)
            if since_date and d < since_date:
                continue
            close_val = Decimal(raw_close)
            if close_val <= 0:
                continue
            open_val = Decimal(row["Open"]) if row.get("Open") else None
            high_val = Decimal(row["High"]) if row.get("High") else None
            low_val = Decimal(row["Low"]) if row.get("Low") else None
            vol_val = int(Decimal(row["Volume"])) if row.get("Volume") else None
        except (ValueError, InvalidOperation):
            continue
        bars.append(
            {
                "ticker": ticker.upper(),
                "date": d,
                "open": open_val,
                "high": high_val,
                "low": low_val,
                "close": close_val,
                "volume": vol_val,
            }
        )
    return bars


def parse_yahoo_chart_json(
    ticker: str,
    payload: dict[str, Any],
    *,
    since_date: date | None = None,
) -> list[dict[str, Any]]:
    """Parse Yahoo Finance v8 chart JSON into Decimal daily OHLCV bars."""
    results = payload.get("chart", {}).get("result") or []
    if not results:
        return []
    res = results[0]
    timestamps = res.get("timestamp") or []
    quote_list = (res.get("indicators", {}).get("quote") or [{}])[0]
    opens = quote_list.get("open") or []
    highs = quote_list.get("high") or []
    lows = quote_list.get("low") or []
    closes = quote_list.get("close") or []
    vols = quote_list.get("volume") or []

    bars: list[dict[str, Any]] = []
    sym = ticker.upper()
    for idx, ts in enumerate(timestamps):
        raw_c = closes[idx] if idx < len(closes) else None
        if raw_c is None:
            continue
        d = datetime.fromtimestamp(int(ts), tz=UTC).date()
        if since_date and d < since_date:
            continue
        try:
            close_val = Decimal(str(round(float(raw_c), 6)))
            if close_val <= 0:
                continue
            o = Decimal(str(round(float(opens[idx]), 6))) if idx < len(opens) and opens[idx] is not None else None
            h = Decimal(str(round(float(highs[idx]), 6))) if idx < len(highs) and highs[idx] is not None else None
            lo = Decimal(str(round(float(lows[idx]), 6))) if idx < len(lows) and lows[idx] is not None else None
            v = int(vols[idx]) if idx < len(vols) and vols[idx] is not None else None
        except (ValueError, InvalidOperation):
            continue
        bars.append({"ticker": sym, "date": d, "open": o, "high": h, "low": lo, "close": close_val, "volume": v})
    return bars


async def fetch_yahoo_daily_bars(
    ticker: str,
    *,
    since_date: date | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Download 5-year daily OHLCV bars from Yahoo Finance public chart endpoint."""
    sym = ticker.strip().upper()
    url = YAHOO_CHART_URL.format(symbol=sym)
    async with httpx.AsyncClient(transport=transport, timeout=20.0, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
    if resp.status_code != 200:
        return []
    try:
        payload = resp.json()
    except ValueError:
        return []
    return parse_yahoo_chart_json(sym, payload, since_date=since_date)


async def fetch_stooq_daily_bars(
    ticker: str,
    *,
    since_date: date | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Download daily OHLCV bars for a US ticker from Stooq."""
    sym = ticker.strip().upper()
    url = STOOQ_DAILY_URL.format(symbol=sym.lower())
    async with httpx.AsyncClient(transport=transport, timeout=20.0, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": "InvestmentOS/1.0"})
    if resp.status_code != 200 or "Date,Open,High,Low,Close" not in resp.text[:120]:
        return []
    return parse_stooq_csv(sym, resp.text, since_date=since_date)


async def backfill_historical_ohlcv(
    db: Session,
    *,
    since_date: date = date(2022, 6, 1),
    extra_tickers: tuple[str, ...] = BENCHMARK_TICKERS,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Backfill daily EOD closing prices for all held US tickers + active SIPs + VOO/QQQ benchmarks."""
    _ensure_benchmark_securities(db)

    tickers: set[str] = {t.upper() for t in extra_tickers}
    us_snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    if us_snap is not None:
        tickers.update(h.ticker.upper() for h in db.query(Holding).filter_by(snapshot_id=us_snap.id).all())
    for sip in list_sip_rules(db, active_only=True):
        if sip.asset_class != "in_mf":
            tickers.add(sip.ticker.upper())

    bars_inserted = 0
    tickers_backfilled: list[str] = []
    errors: list[str] = []
    now = datetime.now(UTC)

    for sym in sorted(tickers):
        # Ensure FK exists in SecurityMaster
        if db.query(SecurityMaster).filter_by(ticker=sym).first() is None:
            continue
        try:
            bars = await fetch_yahoo_daily_bars(sym, since_date=since_date, transport=transport)
            source_name = "yahoo_eod"
            source_url = YAHOO_CHART_URL.format(symbol=sym)
            if not bars:
                bars = await fetch_stooq_daily_bars(sym, since_date=since_date, transport=transport)
                source_name = "stooq_eod"
                source_url = STOOQ_DAILY_URL.format(symbol=sym.lower())
        except (httpx.HTTPError, OSError) as exc:  # pragma: no cover - network defensive
            errors.append(f"{sym}:{exc}")
            continue

        if not bars:
            continue

        existing_ts = {
            row[0].date()
            for row in db.query(MarketPrice.price_timestamp)
            .filter_by(ticker=sym, source_name=source_name)
            .all()
        }
        added_here = 0
        for b in bars:
            if b["date"] in existing_ts:
                continue
            ts = datetime(b["date"].year, b["date"].month, b["date"].day, 21, 0, tzinfo=UTC)
            db.add(
                MarketPrice(
                    ticker=sym,
                    price_timestamp=ts,
                    open=b["open"],
                    high=b["high"],
                    low=b["low"],
                    close=b["close"],
                    volume=b["volume"],
                    currency="USD",
                    is_delayed=True,
                    source_name=source_name,
                    source_url=source_url,
                    fetched_at=now,
                )
            )
            added_here += 1
        if added_here > 0:
            db.commit()
            bars_inserted += added_here
            tickers_backfilled.append(sym)

    return {
        "tickers_checked": len(tickers),
        "tickers_backfilled": tickers_backfilled,
        "bars_inserted": bars_inserted,
        "errors": errors,
    }
