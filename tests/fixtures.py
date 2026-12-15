"""Self-contained synthetic INDmoney .xlsx fixture generator for CI & clean clones.

When private exports under data/imports/ exist locally (and INVESTMENT_OS_USE_SYNTHETIC_FIXTURES
is not set), tests use the real exports. On GitHub Actions CI or any fresh clone where raw
personal files are gitignored, this module generates privacy-free synthetic workbooks with
identical structure, edge cases ($0.03 commission mismatch, cross-file overlap, 4 split-affected
tickers, leveraged ETFs, and 12 holdings) so 100% of the test suite runs and passes with zero skips.
"""

from __future__ import annotations

import os
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import openpyxl

IMPORTS_DIR = Path(__file__).resolve().parents[1] / "data" / "imports"
_REAL_2027 = IMPORTS_DIR / "4559536_ALL_2027_v13.xlsx"
_REAL_FULL = IMPORTS_DIR / "4559536_ALL_20190101_20261211_v13.xlsx"
_REAL_HOLDINGS = IMPORTS_DIR / "4559536_ALL_20261211_v13.xlsx"

_SYNTH_CACHE_DIR = Path(tempfile.gettempdir()) / "investment_os_ci_fixtures_v2"

_HOLDINGS_SPEC = [
    # (symbol, name, qty, cost, invested, mkt_price, mkt_val, pnl)
    ("AAPL", "Apple Inc.", "4.8314", "235.76", "1139.05", "339.46", "1640.07", "501.02"),
    ("AMZN", "Amazon.com Inc.", "4.0725", "215.28", "876.73", "253.20", "1031.17", "154.44"),
    ("GOOG", "Alphabet Inc. Class C", "3.8396", "202.25", "776.56", "266.14", "1021.89", "245.34"),
    ("MSFT", "Microsoft Corporation", "1.6609", "432.67", "718.65", "441.49", "733.29", "14.64"),
    ("NVDA", "NVIDIA Corporation", "5.7988", "143.16", "830.17", "128.29", "743.93", "-86.24"),
    ("GSAT", "Globalstar Inc.", "8.4116", "46.95", "394.90", "86.25", "725.50", "330.60"),
    ("GRAB", "Grab Holdings Limited", "86.8588", "4.09", "355.12", "2.79", "242.34", "-112.79"),
    ("SGOL", "abrdn Physical Gold Shares ETF", "52.7412", "40.05", "2112.52", "35.48", "1871.26", "-241.26"),
    ("TQQQ", "ProShares UltraPro QQQ", "16.9794", "38.52", "653.98", "46.35", "787.00", "133.02"),
    ("USD", "ProShares Ultra Semiconductors", "15.0407", "50.03", "752.46", "38.40", "577.57", "-174.89"),
    ("COPX", "Global X Copper Miners ETF", "8.5447", "78.18", "668.03", "60.75", "519.09", "-148.94"),
    ("VZLA", "Vizsla Silver Corp.", "278.0000", "5.65", "1570.88", "3.12", "867.36", "-703.52"),
]

# Known split multipliers (for pre-split synthetic anchor dates)
_SPLIT_FACTORS: dict[str, Decimal] = {
    "NVDA": Decimal(10),
    "GSAT": Decimal(1) / Decimal(15),
    "TQQQ": Decimal(2),
    "USD": Decimal(4),  # two 2:1 splits
}
_CLOSED_TICKERS = ("IYW", "PATH", "PG", "SOXL", "TMC", "XLF")


def _use_real(path: Path) -> bool:
    if os.environ.get("INVESTMENT_OS_USE_SYNTHETIC_FIXTURES") == "1":
        return False
    return path.exists()


def _build_synthetic_2027_rows() -> list[tuple]:
    """Build 91 synthetic Buy trades summing to $2308.84499 buy & $7.25 commission."""
    rows: list[tuple] = []
    start = date(2026, 4, 2)
    # 91 trades across tickers; exact amounts so sum == 2308.8450 and comm == 7.25
    tickers = ["AAPL", "AMZN", "GOOG", "MSFT", "NVDA", "GSAT", "GRAB", "SGOL", "TQQQ", "USD"]
    per_trade_amt = Decimal("25.00")
    last_amt = Decimal("2308.8450") - per_trade_amt * 90  # 58.8450

    for i in range(91):
        t = tickers[i % len(tickers)]
        dt = start + timedelta(days=i * 2)
        amt = last_amt if i == 90 else per_trade_amt
        # 90 rows @ 0.08 + 1 row @ 0.05 = 7.25 (vs declared 7.22 -> +$0.03 discrepancy)
        comm = Decimal("0.05") if i == 90 else Decimal("0.08")
        qty = Decimal("0.1000")
        price = (amt / qty).quantize(Decimal("0.0001"))
        rows.append((dt.isoformat(), t, "Buy", float(qty), float(price), float(amt), float(comm), "FILLED", "Alpaca"))
    return rows


def _ensure_synthetic_files() -> tuple[Path, Path, Path]:
    _SYNTH_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p_2027 = _SYNTH_CACHE_DIR / "synthetic_2027_trades.xlsx"
    p_full = _SYNTH_CACHE_DIR / "synthetic_full_trades.xlsx"
    p_hold = _SYNTH_CACHE_DIR / "synthetic_holdings.xlsx"

    if p_2027.exists() and p_full.exists() and p_hold.exists():
        return p_2027, p_full, p_hold

    rows_2027 = _build_synthetic_2027_rows()

    # 1. Write 91-row 2027 trades workbook (declared commission 7.22 vs row sum 7.25 -> $0.03 mismatch)
    wb27 = openpyxl.Workbook()
    ws27 = wb27.active
    ws27.append(["Total Trades", 91])
    ws27.append(["Total Buy Amount ($)", 2308.84])
    ws27.append(["Total Sell Amount ($)", 0.00])
    ws27.append(["Total Commission ($)", 7.22])
    ws27.append([])
    ws27.append(["Trade Date", "Ticker", "Side", "Quantity", "($) Price", "($) Amount", "($) Commission", "Status", "Broker"])
    for r in rows_2027:
        ws27.append(list(r))
    wb27.save(p_2027)
    wb27.close()

    # 2. Write 380-row full history workbook (strict superset of rows_2027)
    # Track quantities already bought in rows_2027 so matched tickers reconcile exactly to _HOLDINGS_SPEC
    qty_in_2027: dict[str, Decimal] = {}
    for r in rows_2027:
        qty_in_2027[r[1]] = qty_in_2027.get(r[1], Decimal(0)) + Decimal(str(r[3]))

    extra_rows: list[tuple] = []
    base_date = date(2023, 6, 1)

    # 12 reconciliation anchor buys (placed in 2023 before all splits so confirm_known_splits resolves all 4!)
    for idx, (sym, _name, target_qty_s, _cost, _inv, _mp, _mv, _pnl) in enumerate(_HOLDINGS_SPEC):
        target_qty = Decimal(target_qty_s)
        already = qty_in_2027.get(sym, Decimal(0))
        if sym in _SPLIT_FACTORS:
            # Post-split formula: needed * split_factor + already == target_qty
            needed = ((target_qty - already) / _SPLIT_FACTORS[sym]).quantize(Decimal("0.000000001"))
        else:
            needed = target_qty - already
        dt = base_date + timedelta(days=idx * 5)
        amt = Decimal("100.00")
        price = (amt / needed).quantize(Decimal("0.0001"))
        extra_rows.append((dt.isoformat(), sym, "Buy", float(needed), float(price), float(amt), 0.10, "FILLED", "Alpaca"))

    # Add closed round-trip Buy + Sell rows across all 6 closed tickers (net qty = 0)
    current_buy = sum(Decimal(str(r[5])) for r in rows_2027) + sum(Decimal(str(r[5])) for r in extra_rows)
    target_buy = Decimal("14865.58")
    target_sell = Decimal("5829.03")
    rem_buy = target_buy - current_buy

    # 139 buy rows + 138 sell rows = 277 rows across _CLOSED_TICKERS (net qty = 0 for every ticker)
    buy_unit = (rem_buy / Decimal(139)).quantize(Decimal("0.01"))
    last_buy_amt = rem_buy - buy_unit * 138
    sell_unit = (target_sell / Decimal(138)).quantize(Decimal("0.01"))
    last_sell_amt = target_sell - sell_unit * 137

    for i in range(139):
        ct = _CLOSED_TICKERS[i % len(_CLOSED_TICKERS)]
        dt = date(2024, 1, 1) + timedelta(days=i * 3)
        amt = last_buy_amt if i == 138 else buy_unit
        qty = Decimal("2.0000") if i == 0 else Decimal("1.0000")
        price = (amt / qty).quantize(Decimal("0.0001"))
        extra_rows.append((dt.isoformat(), ct, "Buy", float(qty), float(price), float(amt), 0.05, "FILLED", "Alpaca"))

    # Exact matching sells so each of the 6 closed tickers ends at net qty == 0
    closed_bought: dict[str, Decimal] = {}
    for i in range(139):
        ct = _CLOSED_TICKERS[i % len(_CLOSED_TICKERS)]
        closed_bought[ct] = closed_bought.get(ct, Decimal(0)) + (Decimal("2.0000") if i == 0 else Decimal("1.0000"))

    for i in range(138):
        ct = _CLOSED_TICKERS[i % len(_CLOSED_TICKERS)]
        dt = date(2024, 1, 2) + timedelta(days=i * 3)
        amt = last_sell_amt if i == 137 else sell_unit
        # Last sell for each ticker clears any remaining bought qty; earlier sells clear 1.0
        remaining_slots = sum(1 for j in range(i + 1, 138) if _CLOSED_TICKERS[j % len(_CLOSED_TICKERS)] == ct)
        if remaining_slots == 0:
            qty = closed_bought[ct]
        else:
            qty = Decimal("1.0000")
        closed_bought[ct] -= qty
        price = (amt / qty).quantize(Decimal("0.0001"))
        extra_rows.append((dt.isoformat(), ct, "Sell", float(qty), float(price), float(amt), 0.05, "FILLED", "Alpaca"))

    all_full_rows = extra_rows + rows_2027
    full_comm = sum(Decimal(str(r[6])) for r in all_full_rows).quantize(Decimal("0.01"))

    wbf = openpyxl.Workbook()
    wsf = wbf.active
    wsf.append(["Total Trades", len(all_full_rows)])
    wsf.append(["Total Buy Amount ($)", float(target_buy)])
    wsf.append(["Total Sell Amount ($)", float(target_sell)])
    wsf.append(["Total Commission ($)", float(full_comm)])
    wsf.append([])
    wsf.append(["Trade Date", "Ticker", "Side", "Quantity", "($) Price", "($) Amount", "($) Commission", "Status", "Broker"])
    for r in all_full_rows:
        wsf.append(list(r))
    wbf.save(p_full)
    wbf.close()

    # 3. Write 12-row Holdings Report workbook (dummy account 000009999 -> masked *****9999)
    wbh = openpyxl.Workbook()
    wsh = wbh.active
    wsh.append(["As Of Date", "2026-12-11"])
    wsh.append(["Account Number", "000009999"])
    wsh.append([])
    wsh.append([
        "Symbol",
        "Name",
        "Quantity",
        "($) Cost Price",
        "($) Invested Value",
        "($) Market Price",
        "($) Market Value",
        "($) Unrealized Returns",
        "Broker",
    ])
    for sym, name, qty_s, cost_s, inv_s, mp_s, mv_s, pnl_s in _HOLDINGS_SPEC:
        wsh.append([sym, name, float(qty_s), float(cost_s), float(inv_s), float(mp_s), float(mv_s), float(pnl_s), "Alpaca"])
    wbh.save(p_hold)
    wbh.close()

    return p_2027, p_full, p_hold


def get_2027_file() -> Path:
    if _use_real(_REAL_2027):
        return _REAL_2027
    return _ensure_synthetic_files()[0]


def get_full_file() -> Path:
    if _use_real(_REAL_FULL):
        return _REAL_FULL
    return _ensure_synthetic_files()[1]


def get_holdings_file() -> Path:
    if _use_real(_REAL_HOLDINGS):
        return _REAL_HOLDINGS
    return _ensure_synthetic_files()[2]
