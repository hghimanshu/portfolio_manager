"""Idempotent import pipeline for INDmoney Trades Reports and Holdings Reports."""

from __future__ import annotations

import hashlib
import os
import shutil
from decimal import Decimal
from pathlib import Path

from sqlalchemy.orm import Session

from investment_os.db.models import (
    AlertSeverity,
    AssetClass,
    AuditLog,
    DataImport,
    DataIssue,
    DataIssueStatus,
    EpistemicType,
    Holding,
    PortfolioSnapshot,
    SecurityMaster,
    Transaction,
    TxnType,
)
from investment_os.ingestion.indmoney_parser import parse_indmoney_file
from investment_os.ingestion.schemas import (
    ImportResult,
    ParsedHoldingsReport,
    ParsedTradesReport,
    ReconciliationFinding,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _infer_asset_class_from_name(name: str) -> tuple[AssetClass, bool]:
    """Conservative classification for newly discovered holdings tickers.

    Never promotes any unseen ticker into Phase 1 universe automatically.
    """
    low = name.lower()
    is_lev = any(tok in low for tok in ("ultra", "ultrapro", "3x", "2x", "leveraged", "inverse"))
    if "etf" in low or "proshares" in low or "global x" in low or "shares" in low:
        return AssetClass.ETF, is_lev
    return AssetClass.UNCLASSIFIED, is_lev


def _ensure_security(
    db: Session,
    ticker: str,
    name: str | None = None,
    source: str = "indmoney_import",
) -> SecurityMaster:
    sec = db.get(SecurityMaster, ticker)
    if sec is not None:
        # Enrich an UNVERIFIED trade-only placeholder when a Holdings Report supplies the name.
        # Never auto-promotes in_phase1_universe.
        if (
            name
            and sec.classification_epistemic == EpistemicType.UNVERIFIED
            and sec.asset_class == AssetClass.UNCLASSIFIED
        ):
            asset_class, is_lev = _infer_asset_class_from_name(name)
            sec.company_name = name
            sec.asset_class = asset_class
            sec.is_leveraged = is_lev
            sec.classification_source = source
            sec.classification_epistemic = EpistemicType.USER_PROVIDED
            db.flush()
        return sec

    if name:
        asset_class, is_lev = _infer_asset_class_from_name(name)
        epistemic = EpistemicType.USER_PROVIDED
    else:
        asset_class, is_lev = AssetClass.UNCLASSIFIED, False
        epistemic = EpistemicType.UNVERIFIED

    sec = SecurityMaster(
        ticker=ticker,
        exchange=None,
        company_name=name or ticker,
        asset_class=asset_class,
        sector=None,
        industry=None,
        currency="USD",
        in_phase1_universe=False,  # Never auto-include unseen tickers in Phase 1
        is_leveraged=is_lev,
        is_active=True,
        classification_source=source,
        classification_epistemic=epistemic,
    )
    db.add(sec)
    db.flush()
    return sec


def _persist_issue(
    db: Session,
    finding: ReconciliationFinding,
    import_id,
) -> None:
    issue_key = f"{finding.issue_code}:{finding.ticker or 'GLOBAL'}:{import_id}"
    exists = (
        db.query(DataIssue)
        .filter_by(issue_key=issue_key, status=DataIssueStatus.OPEN)
        .first()
    )
    if exists is not None:
        return
    db.add(
        DataIssue(
            issue_key=issue_key,
            issue_code=finding.issue_code,
            severity=AlertSeverity(finding.severity),
            ticker=finding.ticker,
            import_id=import_id,
            title=finding.title,
            description=finding.description,
            details=finding.details,
            status=DataIssueStatus.OPEN,
        )
    )


class ImportPipeline:
    """Orchestrates immutable archival, parsing, deduplication, and persistence."""

    def __init__(self, db: Session, archive_dir: Path | None = None) -> None:
        self._db = db
        self._archive_dir = archive_dir

    def _archive_raw_file(self, src: Path, file_hash: str) -> str:
        if self._archive_dir is None:
            return str(src.resolve())
        self._archive_dir.mkdir(parents=True, exist_ok=True)
        dest = self._archive_dir / f"{file_hash[:12]}_{src.name}"
        if not dest.exists():
            shutil.copy2(src, dest)
            try:
                os.chmod(dest, 0o600)
            except OSError:
                pass
        return str(dest.resolve())

    def import_file(self, path: Path, actor: str = "system") -> ImportResult:
        """Import an INDmoney .xlsx or .csv file idempotently."""
        if not path.exists():
            raise FileNotFoundError(f"Import file not found: {path}")

        file_hash = _sha256_file(path)
        existing = self._db.query(DataImport).filter_by(file_hash_sha256=file_hash).first()
        if existing is not None:
            return ImportResult(
                import_id=str(existing.id),
                filename=existing.filename,
                report_type=existing.reconciliation_summary.get("report_type", "trades_report"),
                status="skipped_duplicate",
                rows_total=existing.row_count,
                rows_inserted=0,
                rows_skipped_duplicate=existing.row_count,
                findings=[],
            )

        parsed = parse_indmoney_file(path)
        archive_path = self._archive_raw_file(path, file_hash)

        if isinstance(parsed, ParsedTradesReport):
            return self._import_trades(parsed, file_hash, archive_path, actor)
        return self._import_holdings(parsed, file_hash, archive_path, actor)

    def _import_trades(
        self,
        parsed: ParsedTradesReport,
        file_hash: str,
        archive_path: str,
        actor: str,
    ) -> ImportResult:
        status = "completed_with_warnings" if parsed.findings else "completed"
        rec_summary = {
            "report_type": "trades_report",
            "declared_trade_count": parsed.declared_trade_count,
            "parsed_trade_count": len(parsed.rows),
            "declared_total_buy_usd": str(parsed.declared_total_buy_usd)
            if parsed.declared_total_buy_usd is not None
            else None,
            "computed_buy_total_usd": str(parsed.computed_buy_total_usd),
            "declared_total_sell_usd": str(parsed.declared_total_sell_usd)
            if parsed.declared_total_sell_usd is not None
            else None,
            "computed_sell_total_usd": str(parsed.computed_sell_total_usd),
            "declared_total_commission_usd": str(parsed.declared_total_commission_usd)
            if parsed.declared_total_commission_usd is not None
            else None,
            "computed_commission_total_usd": str(parsed.computed_commission_total_usd),
            "finding_codes": [f.issue_code for f in parsed.findings],
        }

        data_import = DataImport(
            filename=parsed.filename,
            file_hash_sha256=file_hash,
            file_type=parsed.file_type,
            raw_storage_path=archive_path,
            row_count=len(parsed.rows),
            status=status,
            reconciliation_summary=rec_summary,
        )
        self._db.add(data_import)
        self._db.flush()

        inserted = 0
        skipped_dup = 0
        for row in parsed.rows:
            if self._db.query(Transaction.id).filter_by(dedup_hash=row.dedup_hash).first() is not None:
                skipped_dup += 1
                continue

            _ensure_security(self._db, row.ticker, source=f"indmoney_trades:{parsed.filename}")
            txn_type = TxnType.BUY if row.side == "Buy" else TxnType.SELL
            net_amount = (
                row.gross_amount_usd + row.commission_usd
                if txn_type == TxnType.BUY
                else row.gross_amount_usd - row.commission_usd
            )
            self._db.add(
                Transaction(
                    import_id=data_import.id,
                    dedup_hash=row.dedup_hash,
                    trade_date=row.trade_date,
                    ticker=row.ticker,
                    txn_type=txn_type,
                    quantity=row.quantity,
                    price_usd=row.price_usd,
                    gross_amount_usd=row.gross_amount_usd,
                    commission_usd=row.commission_usd,
                    net_amount_usd=net_amount,
                    broker=row.broker,
                    source_row_number=row.source_row_number,
                    raw_row=row.raw_row,
                )
            )
            inserted += 1

        for finding in parsed.findings:
            _persist_issue(self._db, finding, data_import.id)

        self._db.add(
            AuditLog(
                actor=actor,
                action="import_trades_report",
                entity_type="data_imports",
                entity_id=str(data_import.id),
                details={
                    "filename": parsed.filename,
                    "inserted": inserted,
                    "skipped_duplicate": skipped_dup,
                    "findings": len(parsed.findings),
                },
            )
        )
        self._db.commit()

        return ImportResult(
            import_id=str(data_import.id),
            filename=parsed.filename,
            report_type="trades_report",
            status=status,  # type: ignore[arg-type]
            rows_total=len(parsed.rows),
            rows_inserted=inserted,
            rows_skipped_duplicate=skipped_dup,
            findings=parsed.findings,
        )

    def _import_holdings(
        self,
        parsed: ParsedHoldingsReport,
        file_hash: str,
        archive_path: str,
        actor: str,
    ) -> ImportResult:
        status = "completed_with_warnings" if parsed.findings else "completed"
        total_mv = sum(
            (r.market_value_usd for r in parsed.rows if r.market_value_usd is not None),
            Decimal(0),
        )
        rec_summary = {
            "report_type": "holdings_report",
            "as_of_date": parsed.as_of_date.isoformat(),
            "positions_count": len(parsed.rows),
            "total_market_value_usd": str(total_mv),
            "account_ref_masked": parsed.account_ref_masked,
            "finding_codes": [f.issue_code for f in parsed.findings],
        }

        data_import = DataImport(
            filename=parsed.filename,
            file_hash_sha256=file_hash,
            file_type=parsed.file_type,
            raw_storage_path=archive_path,
            row_count=len(parsed.rows),
            status=status,
            reconciliation_summary=rec_summary,
        )
        self._db.add(data_import)
        self._db.flush()

        snapshot = PortfolioSnapshot(
            snapshot_date=parsed.as_of_date,
            source="indmoney_holdings_report",
            import_id=data_import.id,
            broker=parsed.broker,
            account_ref_masked=parsed.account_ref_masked,
            is_verified_complete=True,
            total_value_usd=total_mv,
            notes=f"Imported from {parsed.filename} (as of {parsed.as_of_date.isoformat()})",
        )
        self._db.add(snapshot)
        self._db.flush()

        for row in parsed.rows:
            _ensure_security(
                self._db,
                row.symbol,
                name=row.name,
                source=f"indmoney_holdings:{parsed.filename}",
            )
            weight_pct = (
                ((row.market_value_usd / total_mv) * Decimal(100)).quantize(Decimal("0.0001"))
                if (row.market_value_usd is not None and total_mv > 0)
                else None
            )
            self._db.add(
                Holding(
                    snapshot_id=snapshot.id,
                    ticker=row.symbol,
                    quantity=row.quantity,
                    avg_cost_usd=row.cost_price_usd,
                    invested_value_usd=row.invested_value_usd,
                    market_price_usd=row.market_price_usd,
                    market_value_usd=row.market_value_usd,
                    unrealised_pnl_usd=row.unrealized_returns_usd,
                    weight_pct=weight_pct,
                    is_provisional=False,
                )
            )

        for finding in parsed.findings:
            _persist_issue(self._db, finding, data_import.id)

        self._db.add(
            AuditLog(
                actor=actor,
                action="import_holdings_report",
                entity_type="portfolio_snapshots",
                entity_id=str(snapshot.id),
                details={
                    "filename": parsed.filename,
                    "as_of_date": parsed.as_of_date.isoformat(),
                    "positions": len(parsed.rows),
                    "total_market_value_usd": str(total_mv),
                },
            )
        )
        self._db.commit()

        return ImportResult(
            import_id=str(data_import.id),
            filename=parsed.filename,
            report_type="holdings_report",
            status=status,  # type: ignore[arg-type]
            rows_total=len(parsed.rows),
            rows_inserted=len(parsed.rows),
            rows_skipped_duplicate=0,
            findings=parsed.findings,
        )
