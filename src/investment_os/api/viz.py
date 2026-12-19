"""Read-only Visualization JSON APIs (/api/viz/*) for Investment OS.

All endpoints are strictly read-only (zero trading capability) and return clean JSON
structured directly for Chart.js / frontend dashboards.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from investment_os.db.base import get_db
from investment_os.db.models import (
    CompanyFundamental,
    DataImport,
    Holding,
    NewsEvent,
    PortfolioSnapshot,
    SecurityMaster,
    Transaction,
    TxnType,
    UserFeedback,
)
from investment_os.engines.analytics import (
    evaluate_goal_trajectory,
    evaluate_us_estate_tax,
    scan_tax_loss_harvesting,
)
from investment_os.engines.benchmark import benchmark_report_to_dict, compute_benchmark_pme
from investment_os.engines.multi_asset import evaluate_multi_asset_allocation
from investment_os.engines.portfolio import compute_provisional_xirr
from investment_os.engines.price_alerts import list_price_alerts
from investment_os.engines.rebalancer import (
    compute_sip_drift_and_rebalance,
    rebalance_report_to_dict,
)
from investment_os.engines.risk import (
    compute_statistical_risk_metrics,
    evaluate_diversification,
    evaluate_portfolio_risk,
)
from investment_os.engines.sip_schedule import compute_live_mtm_overlay
from investment_os.engines.supervisor import run_supervisor_audit
from investment_os.engines.tax_filing import (
    add_lrs_remittance,
    build_schedule_fa_export,
    compute_fifo_ltcg_countdown,
    compute_lrs_tcs_summary,
    delete_lrs_remittance,
    render_schedule_fa_csv,
)
from investment_os.engines.thesis import load_all_theses


def build_viz_overview(db: Session) -> dict[str, Any]:
    ma = evaluate_multi_asset_allocation(db)
    xirr = compute_provisional_xirr(db)
    div = evaluate_diversification(db)
    goal = evaluate_goal_trajectory(db)
    estate = evaluate_us_estate_tax(db)
    mtm = compute_live_mtm_overlay(db)
    live_nw_inr = float(ma.total_net_worth_inr) + (mtm["mtm_delta_usd"] * mtm["usd_inr_rate"])
    return {
        "trading_enabled": False,
        "net_worth_inr": float(ma.total_net_worth_inr),
        "live_net_worth_inr": round(live_nw_inr, 2),
        "usd_exposure_pct": float(ma.usd_exposure_pct),
        "inr_exposure_pct": float(ma.inr_exposure_pct),
        "usd_inr_rate": float(ma.usd_inr_rate),
        "live_mtm": {
            "snapshot_date": mtm["snapshot_date"],
            "quote_as_of": mtm["quote_as_of"],
            "snapshot_total_usd": mtm["snapshot_total_usd"],
            "live_mtm_total_usd": mtm["live_mtm_total_usd"],
            "mtm_delta_usd": mtm["mtm_delta_usd"],
            "est_sip_added_usd": mtm["est_sip_added_usd"],
            "est_sip_runs_total": mtm["est_sip_runs_total"],
            "active_sip_count": mtm["sip_summary"]["active_count"],
            "monthly_sip_inr": mtm["sip_summary"]["monthly_equivalent_inr"],
        },
        "xirr_pct": float(xirr.xirr_pct) if xirr.xirr_pct is not None else None,
        "xirr_status": xirr.status,
        "positions_count": div.positions_count,
        "effective_positions_n": float(div.effective_positions_n),
        "leverage_multiplier": float(div.total_leverage_multiplier),
        "hhi_index": float(div.hhi_index),
        "estate_tax_used_pct": float(estate.used_pct),
        "estate_tax_headroom_usd": float(estate.headroom_usd),
        "goal": {
            "target_inr": float(goal.target_inr),
            "target_year": goal.target_year,
            "current_inr": float(goal.current_net_worth_inr),
            "projected_12pct_inr": float(goal.projected_12pct_inr),
            "projected_15pct_inr": float(goal.projected_15pct_inr),
            "projected_18pct_inr": float(goal.projected_18pct_inr),
        },
    }


def build_viz_allocation(db: Session) -> dict[str, Any]:
    ma = evaluate_multi_asset_allocation(db)
    div = evaluate_diversification(db)
    risk = evaluate_portfolio_risk(db)
    stat = compute_statistical_risk_metrics(db)
    return {
        "buckets": [
            {
                "label": b.label,
                "value_inr": float(b.value_inr),
                "weight_pct": float(b.weight_pct),
            }
            for b in ma.buckets
        ],
        "clusters": [
            {
                "name": c.cluster_name,
                "raw_weight_pct": float(c.raw_weight_pct),
                "leverage_adjusted_pct": float(c.leverage_adjusted_pct),
                "tickers": c.tickers,
            }
            for c in div.clusters
        ],
        "verdict": div.diversification_verdict,
        "top_1_pct": float(div.top_1_pct),
        "top_3_pct": float(div.top_3_pct),
        "top_5_pct": float(div.top_5_pct),
        "warnings": [{"severity": w.severity, "message": w.message} for w in risk.warnings],
        "correlations": [
            {
                "pair": f"{p.ticker_a} ↔ {p.ticker_b}",
                "pearson_r": float(p.pearson_r),
                "days": p.overlapping_days,
            }
            for p in (stat.highest_correlations[:6] if stat.status == "AVAILABLE" else [])
        ],
    }


def build_viz_holdings(db: Session) -> dict[str, Any]:
    latest_snaps = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .all()
    )
    secs = {s.ticker: s for s in db.query(SecurityMaster).all()}
    theses = load_all_theses(db)
    harvest = scan_tax_loss_harvesting(db)
    harvest_set = {c.ticker for c in harvest.candidates}
    mtm = compute_live_mtm_overlay(db)
    mtm_map = mtm["per_ticker"]

    seen_src: set[str] = set()
    rows: list[dict[str, Any]] = []
    for snap in latest_snaps:
        if snap.source in seen_src:
            continue
        seen_src.add(snap.source)
        snap_holdings = (
            db.query(Holding)
            .filter_by(snapshot_id=snap.id)
            .order_by(Holding.market_value_usd.desc())
            .all()
        )
        snap_total = sum((h.market_value_usd or Decimal(0) for h in snap_holdings), Decimal(0))
        for h in snap_holdings:
            sec = secs.get(h.ticker)
            mv = h.market_value_usd or Decimal(0)
            inv = h.invested_value_usd or Decimal(0)
            pnl = h.unrealised_pnl_usd or Decimal(0)
            pnl_pct = ((pnl / inv) * Decimal(100)).quantize(Decimal("0.1")) if inv > 0 else Decimal(0)
            wt = ((mv / snap_total) * Decimal(100)).quantize(Decimal("0.1")) if snap_total > 0 else Decimal(0)
            is_inr = bool(sec and sec.currency == "INR")
            is_lev = bool(sec and sec.is_leveraged)
            asset_cls = sec.asset_class.value if sec else "other"
            group = "in_mf" if is_inr else ("leveraged" if is_lev else ("etf" if asset_cls == "etf" else "us_stock"))
            th = theses.get(h.ticker.upper())
            live = mtm_map.get(h.ticker.upper()) if not is_inr else None
            rows.append(
                {
                    "ticker": h.ticker,
                    "company_name": sec.company_name if sec else h.ticker,
                    "group": group,
                    "asset_class": asset_cls,
                    "is_leveraged": is_lev,
                    "currency": "INR" if is_inr else "USD",
                    "quantity": float(h.quantity),
                    "invested": float(inv),
                    "market_value": float(mv),
                    "unrealised_pnl": float(pnl),
                    "pnl_pct": float(pnl_pct),
                    "weight_pct": float(wt),
                    "snapshot_date": snap.snapshot_date.isoformat(),
                    "conviction": th.conviction if th else None,
                    "harvest_candidate": h.ticker in harvest_set,
                    "live_price": live["live_price"] if live else None,
                    "live_quantity": live["live_quantity"] if live else float(h.quantity),
                    "live_invested": live["live_invested_usd"] if live else float(inv),
                    "live_market_value": live["live_market_value_usd"] if live else float(mv),
                    "live_unrealised_pnl": live["live_unrealised_pnl_usd"] if live else float(pnl),
                    "live_pnl_pct": live["live_pnl_pct"] if live else float(pnl_pct),
                    "sip_runs_since_snapshot": live["sip_runs_since_snapshot"] if live else 0,
                    "next_sip_date": live["next_sip_date"] if live else None,
                    "is_provisional_sip_only": False,
                }
            )
    # Append active new SIP-only tickers (e.g. ARKK, SNDK) not yet in the latest snapshot
    for ns in mtm["new_sip_holdings"]:
        rows.append(
            {
                "ticker": ns["ticker"],
                "company_name": ns["company_name"],
                "group": ns["group"],
                "asset_class": ns["asset_class"],
                "is_leveraged": False,
                "currency": "USD",
                "quantity": 0.0,
                "invested": 0.0,
                "market_value": 0.0,
                "unrealised_pnl": 0.0,
                "pnl_pct": 0.0,
                "weight_pct": 0.0,
                "snapshot_date": mtm["snapshot_date"],
                "conviction": None,
                "harvest_candidate": False,
                "live_price": ns["live_price"],
                "live_quantity": ns["est_sip_shares"],
                "live_invested": ns["est_sip_invested_usd"],
                "live_market_value": ns["live_market_value_usd"],
                "live_unrealised_pnl": 0.0,
                "live_pnl_pct": 0.0,
                "sip_runs_since_snapshot": ns["sip_runs_since_snapshot"],
                "next_sip_date": ns["next_sip_date"],
                "is_provisional_sip_only": True,
            }
        )
    return {
        "count": len(rows),
        "holdings": rows,
        "mtm_summary": {
            "as_of": mtm["as_of"],
            "snapshot_date": mtm["snapshot_date"],
            "quote_as_of": mtm["quote_as_of"],
            "snapshot_total_usd": mtm["snapshot_total_usd"],
            "live_mtm_total_usd": mtm["live_mtm_total_usd"],
            "mtm_delta_usd": mtm["mtm_delta_usd"],
            "est_sip_added_usd": mtm["est_sip_added_usd"],
            "est_sip_runs_total": mtm["est_sip_runs_total"],
        },
        "sips": mtm["sip_summary"],
    }


def build_viz_performance(db: Session) -> dict[str, Any]:
    """Monthly cumulative invested cashflow series + per-ticker P&L attribution."""
    txns = db.query(Transaction).order_by(Transaction.trade_date.asc()).all()
    monthly_net: dict[str, Decimal] = defaultdict(Decimal)
    monthly_buys: dict[str, Decimal] = defaultdict(Decimal)
    for t in txns:
        ym = t.trade_date.strftime("%Y-%m")
        if t.txn_type == TxnType.BUY:
            monthly_net[ym] += t.gross_amount_usd
            monthly_buys[ym] += t.gross_amount_usd
        elif t.txn_type == TxnType.SELL:
            monthly_net[ym] -= t.gross_amount_usd

    months = sorted(monthly_net.keys())
    cum = Decimal(0)
    series: list[dict[str, Any]] = []
    for m in months[-18:]:
        cum += monthly_net[m]
        series.append(
            {
                "month": m,
                "monthly_buy_usd": float(monthly_buys[m].quantize(Decimal("0.01"))),
                "cumulative_net_usd": float(cum.quantize(Decimal("0.01"))),
            }
        )

    # P&L attribution for US holdings
    us_snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    pnl_bars: list[dict[str, Any]] = []
    if us_snap is not None:
        hs = db.query(Holding).filter_by(snapshot_id=us_snap.id).all()
        hs_sorted = sorted(hs, key=lambda x: x.unrealised_pnl_usd or Decimal(0), reverse=True)
        pnl_bars = [
            {
                "ticker": h.ticker,
                "pnl_usd": float((h.unrealised_pnl_usd or Decimal(0)).quantize(Decimal("0.01"))),
            }
            for h in hs_sorted
        ]

    return {"monthly_flows": series, "pnl_attribution": pnl_bars}


def build_viz_tax(db: Session) -> dict[str, Any]:
    latest_tax_imp = (
        db.query(DataImport)
        .filter_by(file_type="indmoney_tax_report")
        .order_by(DataImport.imported_at.desc())
        .first()
    )
    harvest = scan_tax_loss_harvesting(db)
    estate = evaluate_us_estate_tax(db)

    summary = latest_tax_imp.reconciliation_summary if (latest_tax_imp and latest_tax_imp.reconciliation_summary) else {}
    q_raw = summary.get("quarterly_dividends_inr") or {}
    quarterly = [{"quarter": k, "inr": float(v)} for k, v in q_raw.items()]

    return {
        "has_imported_report": bool(summary),
        "tax_year": summary.get("tax_year", "FY2026-27"),
        "dividend_total_usd": float(summary.get("dividend_total_usd", 0)),
        "dividend_total_inr": float(summary.get("dividend_total_inr", 0)),
        "us_tax_withheld_usd": float(summary.get("us_tax_withheld_usd", 0)),
        "us_tax_withheld_inr": float(summary.get("us_tax_withheld_inr", 0)),
        "capital_gain_st_inr": float(summary.get("capital_gain_st_inr", 0)),
        "capital_gain_lt_inr": float(summary.get("capital_gain_lt_inr", 0)),
        "fa_a2_count": len(summary.get("fa_a2_accounts", [])),
        "fa_a3_lot_count": int(summary.get("fa_a3_lot_count", 0)),
        "quarterly_dividends_inr": quarterly,
        "estate_tax": {
            "us_value_usd": float(estate.us_situs_value_usd),
            "threshold_usd": float(estate.threshold_usd),
            "used_pct": float(estate.used_pct),
            "headroom_usd": float(estate.headroom_usd),
            "risk_level": estate.risk_level,
        },
        "harvest_total_usd": float(harvest.total_harvestable_loss_usd),
        "harvest_total_inr": float(harvest.total_harvestable_loss_inr),
        "harvest_candidates": [
            {
                "ticker": c.ticker,
                "loss_usd": float(c.unrealised_loss_usd),
                "loss_inr": float(c.unrealised_loss_inr),
            }
            for c in harvest.candidates
        ],
    }


def build_viz_supervisor(db: Session) -> dict[str, Any]:
    import redis

    from investment_os.core.config import get_settings

    cfg = get_settings()
    r_client = None
    if cfg.redis_url:
        try:
            r_client = redis.from_url(cfg.redis_url, socket_connect_timeout=1)
        except (redis.RedisError, OSError):
            r_client = None
    rep = run_supervisor_audit(db, redis_client=r_client, settings=cfg)
    alerts = list_price_alerts(db, active_only=True)
    theses = load_all_theses(db)
    journals = (
        db.query(UserFeedback)
        .filter_by(feedback_type="decision_journal")
        .order_by(UserFeedback.created_at.desc())
        .limit(8)
        .all()
    )
    return {
        "overall_status": rep.overall_status,
        "healthy_agents": rep.healthy_agents,
        "total_agents": rep.total_agents,
        "is_paused": rep.is_paused,
        "checked_at": rep.checked_at.isoformat(),
        "infra": rep.infra,
        "agents": [a.model_dump() for a in rep.agents],
        "feeds": [f.model_dump() for f in rep.feeds],
        "anomalies": rep.anomalies,
        "price_alerts": [r.model_dump(mode="json") for r in alerts],
        "theses": [t.model_dump(mode="json") for t in theses.values()],
        "journal": [{"note": j.user_note, "created_at": j.created_at.isoformat()} for j in journals],
    }


def build_viz_quant(db: Session) -> dict[str, Any]:
    """Benchmark PME (VOO/QQQ), 12-month SIP drift & tax-free rebalancer, quant risk & SEC/FMP research."""
    pme = compute_benchmark_pme(db)
    reb = compute_sip_drift_and_rebalance(db)
    stat = compute_statistical_risk_metrics(db)
    sec_rows = (
        db.query(NewsEvent)
        .filter_by(event_type="sec_filing")
        .order_by(NewsEvent.event_timestamp.desc())
        .limit(12)
        .all()
    )
    fund_rows = (
        db.query(CompanyFundamental)
        .order_by(CompanyFundamental.fetched_at.desc())
        .limit(12)
        .all()
    )
    seen_fund: set[str] = set()
    fundamentals: list[dict[str, Any]] = []
    for f in fund_rows:
        if f.ticker in seen_fund:
            continue
        seen_fund.add(f.ticker)
        fundamentals.append(
            {
                "ticker": f.ticker,
                "period_end": f.period_end.isoformat(),
                "period_type": f.period_type,
                "revenue": float(f.revenue) if f.revenue is not None else None,
                "net_income": float(f.net_income) if f.net_income is not None else None,
                "eps": float(f.eps) if f.eps is not None else None,
                "pe_ratio": float(f.pe_ratio) if f.pe_ratio is not None else None,
            }
        )
    return {
        "benchmark_pme": benchmark_report_to_dict(pme),
        "sip_rebalance": rebalance_report_to_dict(reb),
        "statistical_risk": stat.model_dump(mode="json"),
        "sec_filings": [
            {
                "ticker": s.ticker,
                "headline": s.headline,
                "date": s.event_timestamp.date().isoformat(),
                "url": s.source_url,
            }
            for s in sec_rows
        ],
        "fundamentals": fundamentals,
    }


def build_viz_tax_filing(db: Session, calendar_year: int | None = None) -> dict[str, Any]:
    """Tier 2 Tax Filing bundle: FIFO 24m LTCG countdown, LRS/20% TCS tracker, & Schedule FA Table A3."""
    ltcg = compute_fifo_ltcg_countdown(db)
    lrs = compute_lrs_tcs_summary(db)
    fa = build_schedule_fa_export(db, calendar_year=calendar_year)
    return {
        "fifo_ltcg": ltcg.model_dump(mode="json"),
        "lrs_tcs": lrs,
        "schedule_fa": fa,
    }


class LrsCreateRequest(BaseModel):
    remittance_date: date
    amount_inr: Decimal
    fx_rate: Decimal
    tcs_paid_inr: Decimal = Decimal(0)
    bank_fee_inr: Decimal = Decimal(0)
    note: str = ""


def build_viz_router(auth_dep: Any) -> APIRouter:
    """Create the /api/viz read-only router protected by the app's admin token dependency."""
    router = APIRouter(prefix="/api/viz", tags=["visualization"], dependencies=[Depends(auth_dep)])

    @router.get("/overview")
    def viz_overview(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
        return build_viz_overview(db)

    @router.get("/allocation")
    def viz_allocation(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
        return build_viz_allocation(db)

    @router.get("/holdings")
    def viz_holdings(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
        return build_viz_holdings(db)

    @router.get("/performance")
    def viz_performance(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
        return build_viz_performance(db)

    @router.get("/tax")
    def viz_tax(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
        return build_viz_tax(db)

    @router.get("/supervisor")
    def viz_supervisor(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
        return build_viz_supervisor(db)

    @router.get("/sips")
    def viz_sips(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
        return compute_live_mtm_overlay(db)

    @router.get("/quant")
    def viz_quant(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
        return build_viz_quant(db)

    @router.get("/tax-filing")
    def viz_tax_filing(
        db: Annotated[Session, Depends(get_db)],
        year: int | None = None,
    ) -> dict[str, Any]:
        return build_viz_tax_filing(db, calendar_year=year)

    @router.get("/export/schedule-fa.csv")
    def viz_export_schedule_fa_csv(
        db: Annotated[Session, Depends(get_db)],
        year: int | None = None,
    ) -> Response:
        export_data = build_schedule_fa_export(db, calendar_year=year)
        csv_body = render_schedule_fa_csv(export_data)
        cy = export_data["calendar_year"]
        return Response(
            content=csv_body,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="schedule_fa_CY{cy}.csv"'},
        )

    @router.post("/lrs")
    def viz_add_lrs(
        body: LrsCreateRequest,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        try:
            saved = add_lrs_remittance(
                db,
                remittance_date=body.remittance_date,
                amount_inr=body.amount_inr,
                fx_rate=body.fx_rate,
                tcs_paid_inr=body.tcs_paid_inr,
                bank_fee_inr=body.bank_fee_inr,
                note=body.note,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "ok", "entry": saved.model_dump(mode="json"), "summary": compute_lrs_tcs_summary(db)}

    @router.delete("/lrs/{entry_id}")
    def viz_delete_lrs(
        entry_id: str,
        db: Annotated[Session, Depends(get_db)],
    ) -> dict[str, Any]:
        removed = delete_lrs_remittance(db, entry_id)
        return {"status": "ok" if removed else "not_found", "summary": compute_lrs_tcs_summary(db)}

    @router.post("/refresh")
    async def viz_refresh(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
        """Sync live market quotes/FX/news and run all 9 specialist agents (read-only research)."""
        from investment_os.agents.specialists import run_all_agents
        from investment_os.core.config import get_settings
        from investment_os.providers.sync import sync_phase1_market_data

        cfg = get_settings()
        sync_res = await sync_phase1_market_data(db, cfg)
        agent_res = run_all_agents(db, trigger="dashboard_refresh")
        return {
            "status": "ok",
            "sync": sync_res,
            "agents": {k: v.status for k, v in agent_res.items()},
            "supervisor": build_viz_supervisor(db),
        }

    return router
