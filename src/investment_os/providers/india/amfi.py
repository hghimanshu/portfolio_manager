"""Official AMFI Indian Mutual Fund NAV & deterministic CAGR provider (via api.mfapi.in).

100% free, no API key required. All NAV and CAGR calculations use Decimal/deterministic math.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx

from investment_os.providers.base import ProvenanceModel, ProviderError, RateLimitError

# Verified SEBI-registered Direct Plan Growth AMFI scheme codes
CURATED_INDIA_DIRECT_MFS: list[tuple[str, str, str]] = [
    ("122639", "Parag Parikh Flexi Cap Direct", "Flexi-Cap Core"),
    ("120716", "UTI Nifty 50 Index Direct", "Large-Cap Index"),
    ("118989", "HDFC Mid-Cap Opportunities Direct", "Mid-Cap Growth"),
    ("119718", "SBI Magnum Gilt Direct", "G-Sec / Duration Debt"),
]


class IndianMfSnapshot(ProvenanceModel):
    scheme_code: str
    scheme_name: str
    category: str
    nav_inr: Decimal
    nav_date: date
    cagr_1y_pct: Decimal | None = None
    cagr_3y_pct: Decimal | None = None


def _parse_dd_mm_yyyy(text: str) -> date:
    return datetime.strptime(text.strip(), "%d-%m-%Y").date()


def _find_nav_near(points: list[tuple[date, Decimal]], target: date) -> tuple[date, Decimal] | None:
    """Find the closest available NAV on or before target date (within 15 days)."""
    for d, nav in points:
        if d <= target and (target - d).days <= 15:
            return d, nav
    return None


def _calc_cagr(start_val: Decimal, end_val: Decimal, days: int) -> Decimal | None:
    if start_val <= 0 or end_val <= 0 or days < 180:
        return None
    years = days / 365.25
    cagr = ((float(end_val) / float(start_val)) ** (1.0 / years) - 1.0) * 100.0
    return Decimal(str(round(cagr, 2)))


class AmfiMfProvider:
    """Fetches live AMFI Mutual Fund NAVs and computes deterministic 1Y & 3Y trailing CAGR."""

    provider_name = "amfi_mfapi"
    BASE_URL = "https://api.mfapi.in/mf"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def get_scheme_snapshot(
        self, scheme_code: str, category: str = "Direct MF"
    ) -> IndianMfSnapshot:
        url = f"{self.BASE_URL}/{scheme_code}"
        async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
            resp = await client.get(url)
        if resp.status_code == 429:
            raise RateLimitError("AMFI MFAPI rate limit exceeded (HTTP 429).")
        if resp.status_code >= 400:
            raise ProviderError(f"AMFI MFAPI error {resp.status_code} for {scheme_code}.")

        payload = resp.json()
        meta = payload.get("meta") or {}
        raw_data = payload.get("data") or []
        if not raw_data:
            raise ProviderError(f"No NAV data returned for AMFI scheme {scheme_code}.")

        points: list[tuple[date, Decimal]] = []
        for row in raw_data[:1200]:
            try:
                d = _parse_dd_mm_yyyy(row["date"])
                nav = Decimal(str(row["nav"]))
                points.append((d, nav))
            except (KeyError, ValueError):
                continue

        if not points:
            raise ProviderError(f"Could not parse NAV history for scheme {scheme_code}.")

        latest_date, latest_nav = points[0]
        p_1y = _find_nav_near(points, latest_date - timedelta(days=365))
        p_3y = _find_nav_near(points, latest_date - timedelta(days=365 * 3))

        cagr_1y = _calc_cagr(p_1y[1], latest_nav, (latest_date - p_1y[0]).days) if p_1y else None
        cagr_3y = _calc_cagr(p_3y[1], latest_nav, (latest_date - p_3y[0]).days) if p_3y else None

        return IndianMfSnapshot(
            scheme_code=str(scheme_code),
            scheme_name=str(meta.get("scheme_name", f"Scheme {scheme_code}")),
            category=category,
            nav_inr=latest_nav,
            nav_date=latest_date,
            cagr_1y_pct=cagr_1y,
            cagr_3y_pct=cagr_3y,
            source_name=self.provider_name,
            source_url=url,
            fetched_at=datetime.now(UTC),
        )


# Default mapping from imported Indian MF tickers to official AMFI Direct Growth scheme codes
USER_MF_AMFI_MAP: dict[str, str] = {
    "MO_GOLD_SILVER_FOF": "150643",  # Motilal Oswal Gold and Silver ETFs FoF Direct Growth
    "MIRAE_ELSS_DIRECT": "135781",   # Mirae Asset ELSS Tax Saver Fund Direct Growth
    "BANDHAN_ELSS_DIRECT": "118482",  # Bandhan ELSS Tax Saver Fund Direct Growth
}


async def reprice_indian_mfs_from_amfi(
    db,
    provider: AmfiMfProvider | None = None,
    scheme_map: dict[str, str] | None = None,
) -> dict[str, object]:
    """Auto-reprice held Indian Mutual Funds using official live AMFI NAVs."""
    from investment_os.db.models import AuditLog, Holding, PortfolioSnapshot

    amfi = provider or AmfiMfProvider()
    mapping = scheme_map or USER_MF_AMFI_MAP
    snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indian_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    if snap is None:
        return {"updated": 0, "total_value_inr": "0", "errors": ["No Indian holdings snapshot found."]}

    holdings = db.query(Holding).filter_by(snapshot_id=snap.id).all()
    updated = 0
    errors: list[str] = []
    new_total = Decimal(0)

    for h in holdings:
        code = mapping.get(h.ticker)
        if code:
            try:
                mf_snap = await amfi.get_scheme_snapshot(code)
                h.market_price_usd = mf_snap.nav_inr
                new_val = (h.quantity * mf_snap.nav_inr).quantize(Decimal("0.01"))
                h.market_value_usd = new_val
                if h.avg_cost_usd is not None:
                    h.unrealised_pnl_usd = (new_val - (h.quantity * h.avg_cost_usd)).quantize(Decimal("0.01"))
                updated += 1
            except ProviderError as exc:
                errors.append(f"{h.ticker}:{exc}")
        if h.market_value_usd is not None:
            new_total += h.market_value_usd

    if updated > 0:
        snap.total_value_inr = new_total
        db.add(
            AuditLog(
                actor="system:amfi_reprice",
                action="reprice_indian_mfs",
                entity_type="portfolio_snapshots",
                entity_id=str(snap.id),
                details={"updated": updated, "total_value_inr": str(new_total)},
            )
        )
        db.commit()

    return {"updated": updated, "total_value_inr": str(new_total), "errors": errors}
