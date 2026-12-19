"""Interactive Obsidian Mint Web Dashboard renderer (Chart.js + 4-tab layout)."""

from __future__ import annotations

import json
from typing import Any


def render_obsidian_mint_dashboard(payload: dict[str, Any]) -> str:
    """Render the self-contained interactive Obsidian Mint web dashboard HTML."""
    data_json = json.dumps(payload, default=str).replace("</", "<\\/")

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Investment OS — Dashboard</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
  <script>
    (function() {{
      const saved = localStorage.getItem('invos_theme') || 'dark';
      document.documentElement.setAttribute('data-theme', saved);
    }})();
  </script>
  <style>
    /* Theme 4 (Dark): Midnight Slate & Soft Teal */
    :root {{
      --bg:#0F172A; --card:#182235; --elev:#1E293B; --border:#273449;
      --accent:#14B8A6; --accent-soft:rgba(20,184,166,0.14); --accent-hover:rgba(20,184,166,0.22);
      --mint:#34D399; --teal:#0D9488; --amber:#FBBF24; --coral:#F87171;
      --text:#F8FAFC; --muted:#94A3B8; --shadow:none;
      --row-hover:rgba(148,163,184,0.06); --cat-bg:rgba(20,184,166,0.08);
    }}
    /* Theme 3 (Light): Warm Sand & Eucalyptus */
    html[data-theme="light"] {{
      --bg:#F8F7F4; --card:#FFFFFF; --elev:#F2F0EB; --border:#E6E3DC;
      --accent:#2B7A6B; --accent-soft:#E3F0EC; --accent-hover:#D2E7E0;
      --mint:#1F8A5B; --teal:#2B7A6B; --amber:#C77D2B; --coral:#C84B4B;
      --text:#1C1917; --muted:#78716C; --shadow:0 1px 3px rgba(28,25,23,0.05);
      --row-hover:rgba(28,25,23,0.03); --cat-bg:#F2F0EB;
    }}
    * {{ box-sizing:border-box; }}
    body {{ font-family:-apple-system,BlinkMacSystemFont,'Inter',sans-serif; background:var(--bg); color:var(--text); margin:0; padding:22px; transition:background .18s ease, color .18s ease; }}
    .wrap {{ max-width:1180px; margin:0 auto; }}
    .topbar {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:20px; }}
    .brand {{ display:flex; align-items:center; gap:10px; font-size:20px; font-weight:700; letter-spacing:-.02em; }}
    .brand-dot {{ width:10px; height:10px; border-radius:99px; background:var(--accent); display:inline-block; }}
    .badge {{ background:var(--accent-soft); color:var(--accent); border:1px solid transparent; padding:4px 11px; border-radius:99px; font-size:12px; font-weight:500; }}
    .tabs {{ display:flex; gap:8px; flex-wrap:wrap; margin-bottom:20px; border-bottom:1px solid var(--border); padding-bottom:12px; }}
    .tab-btn {{ background:transparent; color:var(--muted); border:1px solid transparent; padding:8px 15px; border-radius:9px; cursor:pointer; font-size:13px; font-weight:600; transition:all .15s; }}
    .tab-btn:hover {{ color:var(--text); background:var(--elev); }}
    .tab-btn.active {{ background:var(--accent-soft); color:var(--accent); border-color:transparent; }}
    .tab-panel {{ display:none; }}
    .tab-panel.active {{ display:block; }}
    .grid-4 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:14px; margin-bottom:18px; }}
    .grid-2 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(360px,1fr)); gap:16px; margin-bottom:18px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:18px; box-shadow:var(--shadow); }}
    .card h3 {{ margin:0 0 12px 0; color:var(--muted); font-size:12px; font-weight:600; text-transform:uppercase; letter-spacing:.07em; }}
    .k {{ font-size:11px; color:var(--muted); text-transform:uppercase; letter-spacing:.06em; font-weight:600; }}
    .v {{ font-size:24px; font-weight:700; margin-top:6px; color:var(--text); font-variant-numeric:tabular-nums; letter-spacing:-.02em; }}
    .sub {{ font-size:12px; color:var(--muted); margin-top:4px; }}
    .chart-box {{ position:relative; height:260px; width:100%; }}
    .pos {{ color:var(--mint); }} .warn {{ color:var(--amber); }} .neg {{ color:var(--coral); }} .acc {{ color:var(--accent); }}
    .pills {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:8px; }}
    .pill {{ font-size:12px; padding:5px 11px; border-radius:99px; border:1px solid var(--border); background:var(--elev); color:var(--text); text-decoration:none; }}
    .pill-ok {{ color:var(--mint); border-color:var(--border); background:var(--accent-soft); }}
    .pill-warn {{ color:var(--amber); border-color:var(--border); }}
    .pill-err {{ color:var(--coral); border-color:var(--border); }}
    .controls {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:12px; }}
    .filter-btn {{ background:var(--elev); color:var(--muted); border:1px solid var(--border); padding:6px 12px; border-radius:8px; cursor:pointer; font-size:12px; font-weight:500; transition:all .12s; }}
    .filter-btn:hover {{ color:var(--text); border-color:var(--accent); }}
    .filter-btn.active {{ color:var(--accent); border-color:var(--accent); background:var(--accent-soft); }}
    .search-in, .sort-sel {{ background:var(--elev); color:var(--text); border:1px solid var(--border); padding:6px 12px; border-radius:8px; font-size:12px; }}
    .search-in {{ min-width:190px; flex:1; max-width:280px; }}
    .search-in:focus, .sort-sel:focus {{ outline:none; border-color:var(--accent); }}
    .summary-strip {{ display:flex; flex-wrap:wrap; gap:16px; align-items:center; background:var(--elev); border:1px solid var(--border); border-radius:10px; padding:10px 14px; margin-bottom:14px; font-size:13px; }}
    .cat-header {{ background:var(--cat-bg); color:var(--text); font-weight:700; font-size:12px; letter-spacing:.03em; }}
    .cat-header td {{ padding:9px 8px; border-bottom:1px solid var(--border); }}
    .action-btn {{ background:var(--accent); color:#FFFFFF; border:1px solid transparent; padding:7px 14px; border-radius:8px; cursor:pointer; font-size:12px; font-weight:600; transition:opacity .12s; }}
    .action-btn:hover {{ opacity:0.9; }}
    .action-btn:disabled {{ opacity:0.5; cursor:wait; }}
    .theme-btn {{ background:var(--card); color:var(--text); border:1px solid var(--border); padding:6px 12px; border-radius:99px; cursor:pointer; font-size:12px; font-weight:600; transition:all .15s; }}
    .theme-btn:hover {{ border-color:var(--accent); color:var(--accent); }}
    table {{ width:100%; border-collapse:collapse; font-size:13px; font-variant-numeric:tabular-nums; }}
    th {{ color:var(--muted); font-weight:600; font-size:11px; text-transform:uppercase; letter-spacing:.05em; }}
    th,td {{ text-align:left; padding:10px 8px; border-bottom:1px solid var(--border); }}
    tr:hover {{ background:var(--row-hover); }}
    .agent-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:10px; }}
    .agent-item {{ background:var(--elev); border:1px solid var(--border); border-radius:10px; padding:12px; }}
    .agent-name {{ font-weight:600; font-size:13px; }}
    .agent-meta {{ font-size:12px; color:var(--muted); margin-top:4px; }}
    .top-right {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; }}
    .modal-backdrop {{ display:none; position:fixed; inset:0; background:rgba(15,23,42,0.72); backdrop-filter:blur(4px); z-index:999; align-items:center; justify-content:center; padding:16px; }}
    .modal-backdrop.open {{ display:flex; }}
    .modal-card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:22px; max-width:420px; width:100%; box-shadow:0 20px 50px rgba(0,0,0,0.35); }}
    .modal-card h3 {{ margin:0 0 8px 0; color:var(--text); font-size:15px; font-weight:700; }}
    .modal-in {{ width:100%; background:var(--elev); color:var(--text); border:1px solid var(--border); border-radius:8px; padding:10px 12px; font-size:13px; margin:12px 0; }}
    .modal-in:focus {{ outline:none; border-color:var(--accent); }}
    .modal-actions {{ display:flex; justify-content:flex-end; gap:8px; margin-top:8px; }}
  </style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div class="brand"><span class="brand-dot"></span> Investment OS <span class="badge">Read-Only · Zero Trading Permissions</span></div>
    <div class="top-right">
      <button id="themeToggleBtn" class="theme-btn" title="Switch Light / Dark theme"></button>
      <button id="authToggleBtn" class="action-btn" style="display:none"></button>
      <div id="topStatusPill" class="pill"></div>
    </div>
  </div>

  <!-- HttpOnly Session Unlock Modal -->
  <div id="authModal" class="modal-backdrop" role="dialog" aria-modal="true">
    <div class="modal-card">
      <h3>🔐 Unlock Dashboard APIs</h3>
      <div class="sub">Enter your <code>API_ADMIN_TOKEN</code> from <code>.env</code> once. It is stored as an <b>HttpOnly</b> session cookie for 7 days so all <code>/api/viz/*</code> JSON links and the 1-click Sync button work directly in your browser.</div>
      <form id="authForm">
        <input id="authTokenInput" class="modal-in" type="password" placeholder="Paste API_ADMIN_TOKEN..." autocomplete="current-password" required />
        <div id="authErr" class="sub neg" style="min-height:18px"></div>
        <div class="modal-actions">
          <button type="button" id="authCancelBtn" class="filter-btn">Cancel</button>
          <button type="submit" id="authSubmitBtn" class="action-btn">Unlock APIs</button>
        </div>
      </form>
    </div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" data-tab="overview">💠 Overview</button>
    <button class="tab-btn" data-tab="holdings">📊 Holdings &amp; SIPs</button>
    <button class="tab-btn" data-tab="risk">🛡️ Risk &amp; Research</button>
    <button class="tab-btn" data-tab="tax">🧾 India–US Tax</button>
    <button class="tab-btn" data-tab="supervisor">🤖 Mission Control</button>
  </div>

  <!-- TAB 1: OVERVIEW -->
  <section id="tab-overview" class="tab-panel active">
    <div class="grid-4" id="kpiRow"></div>
    <div class="grid-2">
      <div class="card"><h3>Multi-Asset Allocation (INR)</h3><div class="chart-box"><canvas id="allocChart"></canvas></div></div>
      <div class="card"><h3>US Holdings P&amp;L Attribution ($)</h3><div class="chart-box"><canvas id="pnlChart"></canvas></div></div>
    </div>
    <div class="grid-2">
      <div class="card"><h3>Cumulative Net Invested Cashflow ($)</h3><div class="chart-box"><canvas id="flowChart"></canvas></div></div>
      <div class="card"><h3>2030 Goal Trajectory (₹ Cr)</h3><div class="chart-box"><canvas id="goalChart"></canvas></div></div>
    </div>
    <div class="card" style="margin-bottom:18px">
      <h3>Benchmark Alpha (Public Market Equivalent — Exact Trade Dates)</h3>
      <div id="pmeGrid" class="grid-2" style="margin-bottom:0"></div>
    </div>
  </section>

  <!-- TAB 2: HOLDINGS & SIPS -->
  <section id="tab-holdings" class="tab-panel">
    <div class="card">
      <h3>All Tracked Holdings — Grouped &amp; Filterable</h3>
      <div class="controls">
        <button class="filter-btn active" data-group="all">All</button>
        <button class="filter-btn" data-group="us_stock">US Stocks</button>
        <button class="filter-btn" data-group="etf">ETFs</button>
        <button class="filter-btn" data-group="leveraged">Leveraged (2x/3x)</button>
        <button class="filter-btn" data-group="in_mf">India MFs</button>
        <span style="width:1px;height:18px;background:var(--border);margin:0 4px"></span>
        <button class="filter-btn active" data-pnl="all">All P&amp;L</button>
        <button class="filter-btn" data-pnl="winners">🟢 Winners</button>
        <button class="filter-btn" data-pnl="losers">🔴 Losers</button>
        <span style="width:1px;height:18px;background:var(--border);margin:0 4px"></span>
        <button class="filter-btn active" data-cur="all">USD + INR</button>
        <button class="filter-btn" data-cur="USD">USD ($)</button>
        <button class="filter-btn" data-cur="INR">INR (₹)</button>
        <button class="filter-btn" id="harvestToggle">✂️ Harvestable Only</button>
      </div>
      <div class="controls">
        <input id="holdingSearch" class="search-in" placeholder="Search ticker, company, class..." />
        <select id="holdingSort" class="sort-sel">
          <option value="mv_desc">Sort: Market Value (High → Low)</option>
          <option value="pnl_desc">Sort: P&amp;L (Best → Worst)</option>
          <option value="pnl_asc">Sort: P&amp;L (Worst → Best)</option>
          <option value="pnl_pct_desc">Sort: Return % (High → Low)</option>
          <option value="wt_desc">Sort: Weight % (High → Low)</option>
          <option value="ticker_asc">Sort: Ticker (A → Z)</option>
        </select>
        <button class="filter-btn active" id="modeLive">📡 Live MTM + SIP Est.</button>
        <button class="filter-btn" id="modeSnap">📄 Verified Snapshot</button>
        <span style="width:1px;height:18px;background:var(--border);margin:0 4px"></span>
        <button class="filter-btn active" id="viewGrouped">Grouped by Category</button>
        <button class="filter-btn" id="viewFlat">Flat Table</button>
      </div>
      <div id="holdingsSummaryStrip" class="summary-strip"></div>
      <div style="overflow-x:auto">
        <table>
          <thead><tr><th>Ticker</th><th>Category</th><th>Weight</th><th>Qty</th><th>Market Value</th><th>Unrealised P&amp;L</th><th>Tags &amp; SIP</th></tr></thead>
          <tbody id="holdingsBody"></tbody>
        </table>
      </div>
    </div>
    <div class="card" style="margin-top:16px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
        <h3 style="margin:0">Active Recurring SIP Schedule</h3>
        <div id="sipSummaryBadge" class="pill pill-ok"></div>
      </div>
      <div id="sipCommitStrip" class="sub" style="margin:8px 0 12px 0"></div>
      <div style="overflow-x:auto">
        <table>
          <thead><tr><th>Ticker</th><th>Company</th><th>SIP Amount</th><th>Frequency</th><th>Next Installment</th></tr></thead>
          <tbody id="sipScheduleBody"></tbody>
        </table>
      </div>
    </div>
    <div class="card" style="margin-top:16px">
      <h3>12-Month SIP Drift &amp; Tax-Free Rebalancer (Zero Selling)</h3>
      <div id="rebalAdvice" class="sub" style="margin-bottom:12px"></div>
      <div style="overflow-x:auto">
        <table>
          <thead><tr><th>Bucket</th><th>Now %</th><th>12m Drift %</th><th>Target %</th><th>Current SIP</th><th>Rec. SIP</th><th>Tax-Free Guidance</th></tr></thead>
          <tbody id="rebalBody"></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 3: RISK & RESEARCH -->
  <section id="tab-risk" class="tab-panel">
    <div class="grid-2">
      <div class="card"><h3>Theme Exposure: Actual vs Leverage-Adjusted (%)</h3><div class="chart-box"><canvas id="clusterChart"></canvas></div></div>
      <div class="card"><h3>Risk Radar &amp; Live Statistical Correlations</h3><div id="riskList"></div><div id="corrList" style="margin-top:14px"></div></div>
    </div>
    <div class="grid-2">
      <div class="card">
        <h3>Official SEC EDGAR Filings (10-K / 10-Q / 8-K)</h3>
        <div style="overflow-x:auto">
          <table>
            <thead><tr><th>Ticker</th><th>Filing</th><th>Date</th></tr></thead>
            <tbody id="secFilingsBody"></tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <h3>Persisted FMP Annual Fundamentals</h3>
        <div style="overflow-x:auto">
          <table>
            <thead><tr><th>Ticker</th><th>Period</th><th>Revenue</th><th>Net Income</th><th>EPS</th></tr></thead>
            <tbody id="fmpFundBody"></tbody>
          </table>
        </div>
      </div>
    </div>
  </section>

  <!-- TAB 4: INDIA-US TAX -->
  <section id="tab-tax" class="tab-panel">
    <div class="grid-4" id="taxKpis"></div>
    <div class="grid-2">
      <div class="card"><h3>Quarterly US Dividend Income (₹)</h3><div class="chart-box"><canvas id="divChart"></canvas></div></div>
      <div class="card"><h3>Tax-Loss Harvesting Candidates</h3><table><thead><tr><th>Ticker</th><th>Unrealised Loss ($)</th><th>Est. Loss (₹)</th></tr></thead><tbody id="harvestBody"></tbody></table></div>
    </div>

    <!-- FIFO 24-Month LTCG Countdown -->
    <div class="card" style="margin-bottom:16px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
        <h3 style="margin:0">FIFO 24-Month LTCG Holding-Period Countdown</h3>
        <div id="ltcgBadge" class="pill pill-ok"></div>
      </div>
      <div id="ltcgRuleNote" class="sub" style="margin:6px 0 12px 0"></div>
      <div id="ltcgSoonStrip" class="summary-strip" style="display:none"></div>
      <div style="overflow-x:auto">
        <table>
          <thead><tr><th>Ticker</th><th>Open Lots</th><th>LTCG Eligible ($)</th><th>STCG ($)</th><th>Next LTCG Unlock</th><th>Status</th></tr></thead>
          <tbody id="ltcgBody"></tbody>
        </table>
      </div>
    </div>

    <!-- LRS Remittance & 20% TCS Tracker -->
    <div class="card" style="margin-bottom:16px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
        <h3 style="margin:0">LRS Remittance &amp; 20% TCS Tracker (₹10L Annual Limit)</h3>
        <div id="lrsBadge" class="pill pill-ok"></div>
      </div>
      <div id="lrsMeta" class="sub" style="margin:6px 0 12px 0"></div>
      <form id="lrsForm" class="controls" style="margin-bottom:14px">
        <input id="lrsDate" class="search-in" type="date" style="max-width:150px" required />
        <input id="lrsAmt" class="search-in" type="number" step="0.01" placeholder="Amount ₹ (e.g. 100000)" style="max-width:190px" required />
        <input id="lrsFx" class="search-in" type="number" step="0.01" placeholder="FX ₹/$ (e.g. 92.30)" style="max-width:160px" required />
        <input id="lrsTcs" class="search-in" type="number" step="0.01" placeholder="TCS ₹ (optional)" style="max-width:150px" />
        <button type="submit" class="action-btn">+ Log LRS Wire</button>
        <span id="lrsFormMsg" class="sub"></span>
      </form>
      <div style="overflow-x:auto">
        <table>
          <thead><tr><th>Date</th><th>INR Remitted</th><th>FX Rate</th><th>USD Received</th><th>TCS Paid</th><th>Note</th></tr></thead>
          <tbody id="lrsBody"></tbody>
        </table>
      </div>
    </div>

    <!-- Schedule FA Calendar-Year Working Paper + 1-Click CSV Export -->
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
        <h3 style="margin:0" id="faHeading">ITR-2 Schedule FA (Table A3 — Calendar Year)</h3>
        <a id="faDownloadBtn" class="action-btn viz-api-link" href="/api/viz/export/schedule-fa.csv" target="_blank" style="text-decoration:none">⬇️ Download CA Schedule FA CSV</a>
      </div>
      <div id="faMeta" class="sub" style="margin:6px 0 12px 0"></div>
      <div style="overflow-x:auto">
        <table>
          <thead><tr><th>Ticker</th><th>Earliest Acq.</th><th>Initial Value (₹)</th><th>Peak Value (₹)</th><th>Peak Date</th><th>Closing Value (₹)</th><th>Dividends (₹)</th></tr></thead>
          <tbody id="faBody"></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 4: MISSION CONTROL -->
  <section id="tab-supervisor" class="tab-panel">
    <div class="card" style="margin-bottom:16px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
        <h3 style="margin:0">Core Infrastructure &amp; Data Feeds</h3>
        <button id="refreshAgentsBtn" class="action-btn">🔄 Sync Live Quotes &amp; Run All 9 Agents</button>
      </div>
      <div id="refreshMsg" class="sub" style="margin-top:6px"></div>
      <div class="pills" id="infraPills"></div>
      <div class="pills" id="feedPills" style="margin-top:10px"></div>
    </div>
    <div class="card" style="margin-bottom:16px"><h3>Specialist Agents (9/9 Live Status)</h3><div class="agent-grid" id="agentGrid"></div></div>
    <div class="grid-2">
      <div class="card"><h3>Active Custom Price &amp; FX Alerts</h3><div id="priceAlertList"></div></div>
      <div class="card"><h3>Living Investment Theses</h3><div id="thesisList"></div></div>
    </div>
    <div class="card" style="margin-top:16px">
      <h3>Read-Only Visualization JSON APIs</h3>
      <div id="vizApiHint" class="sub" style="margin-bottom:8px"></div>
      <div class="pills">
        <a class="pill viz-api-link" href="/api/viz/overview" target="_blank">/api/viz/overview</a>
        <a class="pill viz-api-link" href="/api/viz/allocation" target="_blank">/api/viz/allocation</a>
        <a class="pill viz-api-link" href="/api/viz/holdings" target="_blank">/api/viz/holdings</a>
        <a class="pill viz-api-link" href="/api/viz/performance" target="_blank">/api/viz/performance</a>
        <a class="pill viz-api-link" href="/api/viz/tax" target="_blank">/api/viz/tax</a>
        <a class="pill viz-api-link" href="/api/viz/supervisor" target="_blank">/api/viz/supervisor</a>
        <a class="pill viz-api-link" href="/api/viz/sips" target="_blank">/api/viz/sips</a>
        <a class="pill viz-api-link" href="/api/viz/quant" target="_blank">/api/viz/quant</a>
        <a class="pill viz-api-link" href="/api/viz/tax-filing" target="_blank">/api/viz/tax-filing</a>
      </div>
    </div>
  </section>
</div>

<script>
const DATA = {data_json};
const THEMES = {{
  dark: {{
    accent:'#14B8A6', mint:'#34D399', teal:'#0D9488', deep:'#0F766E', slate:'#475569',
    amber:'#FBBF24', coral:'#F87171', grid:'#273449', text:'#94A3B8', card:'#182235', area:'rgba(20,184,166,0.14)',
    donut:['#14B8A6', '#D4A853', '#6366F1', '#64748B', '#38BDF8', '#E29578'],
    goal:['#475569', '#334155', '#3B6E75', '#25968B', '#14B8A6']
  }},
  light: {{
    accent:'#2B7A6B', mint:'#1F8A5B', teal:'#4A9A8A', deep:'#1E5B50', slate:'#A8A29E',
    amber:'#C77D2B', coral:'#C84B4B', grid:'#E6E3DC', text:'#78716C', card:'#FFFFFF', area:'rgba(43,122,107,0.12)',
    donut:['#2B7A6B', '#C9973E', '#4F5D8C', '#8C857B', '#5B8FA8', '#C46D6D'],
    goal:['#A8A29E', '#9CA3AF', '#6B9A90', '#458B7D', '#2B7A6B']
  }},
}};
let currentTheme = document.documentElement.getAttribute('data-theme') || 'dark';
let C = THEMES[currentTheme] || THEMES.dark;
const fmtINR = n => '₹' + Math.round(n || 0).toLocaleString('en-IN');
const fmtUSD = n => '$' + Number(n || 0).toLocaleString('en-US', {{minimumFractionDigits:2, maximumFractionDigits:2}});

const themeBtn = document.getElementById('themeToggleBtn');
function syncThemeButton() {{
  themeBtn.textContent = currentTheme === 'light' ? '🌙 Dark' : '☀️ Light';
}}
syncThemeButton();

// Tab navigation
document.querySelectorAll('.tab-btn').forEach(btn => {{
  btn.addEventListener('click', () => {{
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('tab-' + btn.dataset.tab).classList.add('active');
  }});
}});

// Top status pill
const sup = DATA.supervisor;
const topPill = document.getElementById('topStatusPill');
topPill.className = 'pill ' + (sup.overall_status === 'HEALTHY' ? 'pill-ok' : (sup.overall_status === 'DEGRADED' ? 'pill-warn' : 'pill-err'));
topPill.textContent = `Watchdog: ${{sup.overall_status}} (${{sup.healthy_agents}}/${{sup.total_agents}} Agents)`;

// KPI Row
const ov = DATA.overview;
const mtmOv = ov.live_mtm || {{}};
const deltaSign = (mtmOv.mtm_delta_usd || 0) >= 0 ? '+' : '';
const deltaCls = (mtmOv.mtm_delta_usd || 0) >= 0 ? 'pos' : 'neg';
document.getElementById('kpiRow').innerHTML = `
  <div class="card"><div class="k">Live Est. Net Worth (INR)</div><div class="v">${{fmtINR(ov.live_net_worth_inr || ov.net_worth_inr)}}</div><div class="sub">Snapshot ${{fmtINR(ov.net_worth_inr)}} · US MTM <span class="${{deltaCls}}">${{deltaSign}}${{fmtUSD(mtmOv.mtm_delta_usd || 0)}}</span> (@ ₹${{ov.usd_inr_rate}}/$)</div></div>
  <div class="card"><div class="k">Active SIP Commitment</div><div class="v">${{fmtINR(mtmOv.monthly_sip_inr || 0)}}/mo</div><div class="sub">${{mtmOv.active_sip_count || 0}} active SIPs · +${{mtmOv.est_sip_runs_total || 0}} est. run(s) since ${{mtmOv.snapshot_date || '—'}}</div></div>
  <div class="card"><div class="k">Provisional US XIRR</div><div class="v ${{ov.xirr_pct >= 0 ? 'pos' : 'neg'}}">${{ov.xirr_pct !== null ? (ov.xirr_pct >= 0 ? '+' : '') + ov.xirr_pct.toFixed(2) + '% p.a.' : 'UNAVAILABLE'}}</div><div class="sub">Eff. N ${{ov.effective_positions_n}} / ${{ov.positions_count}} · Lev ${{ov.leverage_multiplier}}x</div></div>
  <div class="card"><div class="k">US Estate Tax ($60k Limit)</div><div class="v">${{ov.estate_tax_used_pct}}% used</div><div class="sub">${{fmtUSD(ov.estate_tax_headroom_usd)}} headroom · Goal ${{ov.goal.target_year}}</div></div>
`;

let charts = [];
function buildAllCharts() {{
  charts.forEach(ch => ch.destroy());
  charts = [];
  C = THEMES[currentTheme] || THEMES.dark;
  Chart.defaults.color = C.text;
  Chart.defaults.borderColor = C.grid;

  const buckets = DATA.allocation.buckets || [];
  charts.push(new Chart(document.getElementById('allocChart'), {{
    type: 'doughnut',
    data: {{
      labels: buckets.map(b => `${{b.label}} (${{b.weight_pct}}%)`),
      datasets: [{{ data: buckets.map(b => b.value_inr), backgroundColor: C.donut, borderColor: C.card, borderWidth: 2 }}]
    }},
    options: {{ responsive:true, maintainAspectRatio:false, cutout:'64%', plugins:{{ legend:{{ position:'right' }} }} }}
  }}));

  const pnl = DATA.performance.pnl_attribution || [];
  charts.push(new Chart(document.getElementById('pnlChart'), {{
    type: 'bar',
    data: {{
      labels: pnl.map(p => p.ticker),
      datasets: [{{ label:'Unrealised P&L ($)', data: pnl.map(p => p.pnl_usd), backgroundColor: pnl.map(p => p.pnl_usd >= 0 ? C.mint : C.coral), borderRadius: 6 }}]
    }},
    options: {{ indexAxis:'y', responsive:true, maintainAspectRatio:false, plugins:{{ legend:{{ display:false }} }} }}
  }}));

  const flows = DATA.performance.monthly_flows || [];
  charts.push(new Chart(document.getElementById('flowChart'), {{
    type: 'line',
    data: {{
      labels: flows.map(f => f.month),
      datasets: [{{ label:'Cumulative Invested ($)', data: flows.map(f => f.cumulative_net_usd), borderColor: C.accent, backgroundColor: C.area, fill:true, tension:0.3 }}]
    }},
    options: {{ responsive:true, maintainAspectRatio:false }}
  }}));

  const g = ov.goal;
  charts.push(new Chart(document.getElementById('goalChart'), {{
    type: 'bar',
    data: {{
      labels: ['Current', '12% CAGR', '15% CAGR', '18% CAGR', 'Target'],
      datasets: [{{ label:'₹ Crore', data: [g.current_inr, g.projected_12pct_inr, g.projected_15pct_inr, g.projected_18pct_inr, g.target_inr].map(v => +(v/1e7).toFixed(2)), backgroundColor: C.goal, borderRadius: 6 }}]
    }},
    options: {{ responsive:true, maintainAspectRatio:false, plugins:{{ legend:{{ display:false }} }} }}
  }}));

  const clusters = DATA.allocation.clusters || [];
  charts.push(new Chart(document.getElementById('clusterChart'), {{
    type: 'bar',
    data: {{
      labels: clusters.map(c => c.name),
      datasets: [
        {{ label:'Actual %', data: clusters.map(c => c.raw_weight_pct), backgroundColor: C.accent, borderRadius: 5 }},
        {{ label:'Leverage-Adjusted %', data: clusters.map(c => c.leverage_adjusted_pct), backgroundColor: C.amber, borderRadius: 5 }}
      ]
    }},
    options: {{ responsive:true, maintainAspectRatio:false }}
  }}));

  const qd = (DATA.tax.quarterly_dividends_inr || []);
  charts.push(new Chart(document.getElementById('divChart'), {{
    type: 'bar',
    data: {{
      labels: qd.length ? qd.map(q => q.quarter) : ['No Tax Report Imported'],
      datasets: [{{ label:'Dividend Income (₹)', data: qd.length ? qd.map(q => q.inr) : [0], backgroundColor: C.accent, borderRadius: 6 }}]
    }},
    options: {{ responsive:true, maintainAspectRatio:false, plugins:{{ legend:{{ display:false }} }} }}
  }}));
}}

themeBtn.addEventListener('click', () => {{
  currentTheme = currentTheme === 'dark' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', currentTheme);
  localStorage.setItem('invos_theme', currentTheme);
  syncThemeButton();
  buildAllCharts();
}});
buildAllCharts();

// Risk & Correlations
document.getElementById('riskList').innerHTML = (DATA.allocation.warnings || []).length
  ? DATA.allocation.warnings.map(w => `<div class="pill pill-warn" style="margin:4px 0;display:block">[${{w.severity}}] ${{w.message}}</div>`).join('')
  : '<div class="pill pill-ok">No active risk warnings</div>';
document.getElementById('corrList').innerHTML = (DATA.allocation.correlations || []).length
  ? '<div class="k" style="margin-bottom:6px">Top Statistical Correlations</div>' + DATA.allocation.correlations.map(c => `<div class="sub">▸ ${{c.pair}}: <b class="acc">r = ${{c.pearson_r}}</b> (${{c.days}}d)</div>`).join('')
  : '';

// Grouped & Multi-Facet Filterable Holdings Table
const GROUP_META = {{
  us_stock:  {{ title: '🇺🇸 US Individual Stocks', order: 1 }},
  etf:       {{ title: '🪙 Commodity & Sector ETFs', order: 2 }},
  leveraged: {{ title: '⚡ Leveraged ETFs (2x/3x)', order: 3 }},
  in_mf:     {{ title: '🇮🇳 Indian Mutual Funds', order: 4 }},
}};
let activeGroup = 'all', activePnl = 'all', activeCur = 'all', harvestOnly = false, groupedMode = true, liveMode = true;

function effVal(h) {{ return liveMode ? (h.live_market_value ?? h.market_value) : h.market_value; }}
function effPnl(h) {{ return liveMode ? (h.live_unrealised_pnl ?? h.unrealised_pnl) : h.unrealised_pnl; }}
function effPnlPct(h) {{ return liveMode ? (h.live_pnl_pct ?? h.pnl_pct) : h.pnl_pct; }}
function effQty(h) {{ return liveMode ? (h.live_quantity ?? h.quantity) : h.quantity; }}

function sortHoldings(list, mode) {{
  const copy = [...list];
  if (mode === 'pnl_desc') copy.sort((a,b) => effPnl(b) - effPnl(a));
  else if (mode === 'pnl_asc') copy.sort((a,b) => effPnl(a) - effPnl(b));
  else if (mode === 'pnl_pct_desc') copy.sort((a,b) => effPnlPct(b) - effPnlPct(a));
  else if (mode === 'wt_desc') copy.sort((a,b) => b.weight_pct - a.weight_pct);
  else if (mode === 'ticker_asc') copy.sort((a,b) => a.ticker.localeCompare(b.ticker));
  else copy.sort((a,b) => effVal(b) - effVal(a));
  return copy;
}}

function renderRow(h) {{
  const cur = h.currency === 'INR' ? '₹' : '$';
  const mv = effVal(h), pnl = effPnl(h), pnlPct = effPnlPct(h), qty = effQty(h);
  const cls = pnl >= 0 ? 'pos' : 'neg';
  const tags = [
    h.is_leveraged ? '<span class="pill pill-warn">2x/3x</span>' : '',
    h.harvest_candidate ? '<span class="pill pill-err">Harvest</span>' : '',
    h.conviction ? `<span class="pill pill-ok">${{h.conviction}}</span>` : '',
    (liveMode && h.sip_runs_since_snapshot > 0) ? `<span class="pill pill-ok">SIP +${{h.sip_runs_since_snapshot}}</span>` : '',
    h.is_provisional_sip_only ? '<span class="pill pill-warn">New SIP</span>' : '',
    h.next_sip_date ? `<span class="sub">Next ${{h.next_sip_date}}</span>` : '',
  ].filter(Boolean).join(' ');
  const catLabel = (GROUP_META[h.group] || {{title: h.asset_class}}).title;
  const priceLine = (liveMode && h.live_price && h.currency === 'USD') ? `<div class="sub">Live $${{h.live_price.toFixed(2)}}</div>` : '';
  return `<tr><td><b>${{h.ticker}}</b><div class="sub">${{h.company_name}}</div></td><td><span class="sub">${{catLabel}}</span></td><td>${{h.weight_pct}}%</td><td>${{qty.toFixed(4)}}${{priceLine}}</td><td>${{cur}}${{mv.toLocaleString(undefined, {{maximumFractionDigits:2}})}}</td><td class="${{cls}}">${{cur}}${{pnl >= 0 ? '+' : ''}}${{pnl.toLocaleString(undefined, {{maximumFractionDigits:2}})}} (${{pnlPct >= 0 ? '+' : ''}}${{pnlPct}}%)</td><td>${{tags || '—'}}</td></tr>`;
}}

function renderHoldings() {{
  const q = (document.getElementById('holdingSearch').value || '').toLowerCase();
  const sortMode = document.getElementById('holdingSort').value;
  const all = (DATA.holdings.holdings || []).filter(h => liveMode || !h.is_provisional_sip_only);
  const filtered = all.filter(h => {{
    if (activeGroup !== 'all' && h.group !== activeGroup) return false;
    if (activePnl === 'winners' && effPnl(h) < 0) return false;
    if (activePnl === 'losers' && effPnl(h) >= 0) return false;
    if (activeCur !== 'all' && h.currency !== activeCur) return false;
    if (harvestOnly && !h.harvest_candidate) return false;
    if (q && !(h.ticker.toLowerCase().includes(q) || h.company_name.toLowerCase().includes(q) || h.asset_class.toLowerCase().includes(q))) return false;
    return true;
  }});

  const usdSum = filtered.filter(h => h.currency === 'USD').reduce((s,h) => s + effVal(h), 0);
  const inrSum = filtered.filter(h => h.currency === 'INR').reduce((s,h) => s + effVal(h), 0);
  const winCnt = filtered.filter(h => effPnl(h) >= 0).length;
  const mtmMeta = DATA.holdings.mtm_summary || {{}};
  const modeBadge = liveMode
    ? `<span class="pill pill-ok">📡 Live MTM + SIP Est. (base ${{mtmMeta.snapshot_date || '—'}})</span>`
    : `<span class="pill">📄 Verified Snapshot (${{mtmMeta.snapshot_date || '—'}})</span>`;
  document.getElementById('holdingsSummaryStrip').innerHTML = `
    ${{modeBadge}}
    <span>Showing <b class="acc">${{filtered.length}}</b> of <b>${{all.length}}</b></span>
    ${{usdSum ? `<span>US Value: <b class="acc">${{fmtUSD(usdSum)}}</b></span>` : ''}}
    ${{inrSum ? `<span>India Value: <b class="acc">${{fmtINR(inrSum)}}</b></span>` : ''}}
    <span><b class="pos">${{winCnt}} winners</b> · <b class="neg">${{filtered.length - winCnt}} losers</b></span>
  `;

  if (!filtered.length) {{
    document.getElementById('holdingsBody').innerHTML = '<tr><td colspan="7" class="sub">No matching holdings.</td></tr>';
    return;
  }}

  if (!groupedMode) {{
    document.getElementById('holdingsBody').innerHTML = sortHoldings(filtered, sortMode).map(renderRow).join('');
    return;
  }}

  const groups = {{}};
  filtered.forEach(h => {{ (groups[h.group] = groups[h.group] || []).push(h); }});
  const orderedKeys = Object.keys(groups).sort((a,b) => ((GROUP_META[a]?.order || 9) - (GROUP_META[b]?.order || 9)));
  let htmlOut = '';
  orderedKeys.forEach(k => {{
    const items = sortHoldings(groups[k], sortMode);
    const cur = items[0].currency === 'INR' ? '₹' : '$';
    const grpVal = items.reduce((s,h) => s + effVal(h), 0);
    const grpPnl = items.reduce((s,h) => s + effPnl(h), 0);
    const pnlCls = grpPnl >= 0 ? 'pos' : 'neg';
    htmlOut += `<tr class="cat-header"><td colspan="4">${{(GROUP_META[k]?.title || k)}} (${{items.length}})</td><td>${{cur}}${{grpVal.toLocaleString(undefined, {{maximumFractionDigits:2}})}}</td><td class="${{pnlCls}}" colspan="2">${{cur}}${{grpPnl >= 0 ? '+' : ''}}${{grpPnl.toLocaleString(undefined, {{maximumFractionDigits:2}})}}</td></tr>`;
    htmlOut += items.map(renderRow).join('');
  }});
  document.getElementById('holdingsBody').innerHTML = htmlOut;
}}

// Render Active Recurring SIP Schedule card
const sipData = DATA.holdings.sips || {{ active_count: 0, sips: [] }};
document.getElementById('sipSummaryBadge').textContent = `${{sipData.active_count || 0}} Active SIPs · ${{fmtINR(sipData.monthly_equivalent_inr || 0)}}/mo`;
document.getElementById('sipCommitStrip').innerHTML = `Weekly SIPs: <b class="acc">${{fmtINR(sipData.weekly_total_inr || 0)}}/wk</b> · Monthly SIPs: <b class="acc">${{fmtINR(sipData.monthly_only_total_inr || 0)}}/mo</b> · Combined Est.: <b class="pos">${{fmtINR(sipData.monthly_equivalent_inr || 0)}}/mo (~${{fmtUSD(sipData.monthly_equivalent_usd || 0)}})</b>`;
document.getElementById('sipScheduleBody').innerHTML = (sipData.sips || []).map(s =>
  `<tr><td><b>${{s.ticker}}</b></td><td>${{s.company_name}}</td><td class="acc">${{s.currency === 'INR' ? fmtINR(s.amount) : fmtUSD(s.amount)}}</td><td><span class="pill ${{s.frequency === 'weekly' ? 'pill-ok' : ''}}">${{s.frequency}}</span></td><td>${{s.next_installment_date}}</td></tr>`
).join('') || '<tr><td colspan="5" class="sub">No active SIPs configured. Use /sip_add or upload a SIP CSV in Telegram.</td></tr>';

document.getElementById('modeLive').addEventListener('click', () => {{
  liveMode = true; document.getElementById('modeLive').classList.add('active'); document.getElementById('modeSnap').classList.remove('active'); renderHoldings();
}});
document.getElementById('modeSnap').addEventListener('click', () => {{
  liveMode = false; document.getElementById('modeSnap').classList.add('active'); document.getElementById('modeLive').classList.remove('active'); renderHoldings();
}});

document.querySelectorAll('[data-group]').forEach(b => b.addEventListener('click', () => {{
  document.querySelectorAll('[data-group]').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); activeGroup = b.dataset.group; renderHoldings();
}}));
document.querySelectorAll('[data-pnl]').forEach(b => b.addEventListener('click', () => {{
  document.querySelectorAll('[data-pnl]').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); activePnl = b.dataset.pnl; renderHoldings();
}}));
document.querySelectorAll('[data-cur]').forEach(b => b.addEventListener('click', () => {{
  document.querySelectorAll('[data-cur]').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); activeCur = b.dataset.cur; renderHoldings();
}}));
document.getElementById('harvestToggle').addEventListener('click', (e) => {{
  harvestOnly = !harvestOnly; e.target.classList.toggle('active', harvestOnly); renderHoldings();
}});
document.getElementById('viewGrouped').addEventListener('click', () => {{
  groupedMode = true; document.getElementById('viewGrouped').classList.add('active'); document.getElementById('viewFlat').classList.remove('active'); renderHoldings();
}});
document.getElementById('viewFlat').addEventListener('click', () => {{
  groupedMode = false; document.getElementById('viewFlat').classList.add('active'); document.getElementById('viewGrouped').classList.remove('active'); renderHoldings();
}});
document.getElementById('holdingSearch').addEventListener('input', renderHoldings);
document.getElementById('holdingSort').addEventListener('change', renderHoldings);
renderHoldings();

// Dashboard HttpOnly Session Unlock / Lock
const authState = DATA.auth || {{ required: false, unlocked: true }};
const authBtn = document.getElementById('authToggleBtn');
const authModal = document.getElementById('authModal');
const authForm = document.getElementById('authForm');
const authInput = document.getElementById('authTokenInput');
const authErr = document.getElementById('authErr');
const vizApiHint = document.getElementById('vizApiHint');
let pendingVizUrl = null;

function renderAuthUI() {{
  if (!authState.required) {{
    authBtn.style.display = 'none';
    vizApiHint.textContent = 'Direct JSON feeds (local dev mode — no admin token configured).';
    return;
  }}
  authBtn.style.display = 'inline-block';
  if (authState.unlocked) {{
    authBtn.textContent = '🟢 APIs Unlocked · Lock';
    vizApiHint.textContent = '🟢 Session unlocked via HttpOnly cookie — click any endpoint to inspect live JSON.';
  }} else {{
    authBtn.textContent = '🔐 Unlock APIs';
    vizApiHint.textContent = '🔐 Protected by API_ADMIN_TOKEN — click "Unlock APIs" above (or any pill below) to unlock for 7 days.';
  }}
}}
function openAuthModal(nextUrl) {{
  pendingVizUrl = nextUrl || null;
  authErr.textContent = '';
  authInput.value = '';
  authModal.classList.add('open');
  setTimeout(() => authInput.focus(), 50);
}}
function closeAuthModal() {{
  authModal.classList.remove('open');
  pendingVizUrl = null;
}}
authBtn.addEventListener('click', async () => {{
  if (!authState.unlocked) {{ openAuthModal(null); return; }}
  await fetch('/api/auth/logout', {{ method: 'POST', credentials: 'same-origin' }});
  authState.unlocked = false;
  renderAuthUI();
}});
document.getElementById('authCancelBtn').addEventListener('click', closeAuthModal);
authModal.addEventListener('click', (e) => {{ if (e.target === authModal) closeAuthModal(); }});
authForm.addEventListener('submit', async (e) => {{
  e.preventDefault();
  authErr.textContent = '';
  const submitBtn = document.getElementById('authSubmitBtn');
  submitBtn.disabled = true;
  try {{
    const r = await fetch('/api/auth/session', {{
      method: 'POST',
      credentials: 'same-origin',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ token: authInput.value }}),
    }});
    if (r.ok) {{
      authState.unlocked = true;
      const target = pendingVizUrl;
      closeAuthModal();
      renderAuthUI();
      if (target) window.open(target, '_blank');
    }} else {{
      authErr.textContent = '🔴 Invalid API_ADMIN_TOKEN. Check your .env file.';
    }}
  }} catch (err) {{
    authErr.textContent = '🔴 Network error: ' + err;
  }} finally {{
    submitBtn.disabled = false;
  }}
}});
document.querySelectorAll('.viz-api-link').forEach(a => a.addEventListener('click', (e) => {{
  if (authState.required && !authState.unlocked) {{
    e.preventDefault();
    openAuthModal(a.getAttribute('href'));
  }}
}}));
renderAuthUI();

// 1-Click Live Sync + Run All 9 Agents button in Mission Control
document.getElementById('refreshAgentsBtn').addEventListener('click', async (e) => {{
  if (authState.required && !authState.unlocked) {{
    openAuthModal(null);
    return;
  }}
  const btn = e.target; const msg = document.getElementById('refreshMsg');
  btn.disabled = true; btn.textContent = '⏳ Syncing live quotes & running 9 agents...';
  msg.textContent = 'Running Finnhub/FX sync and all 9 specialist agents...';
  try {{
    const r = await fetch('/api/viz/refresh', {{ method: 'POST', credentials: 'same-origin' }});
    if (r.ok) {{ msg.textContent = '🟢 Sync complete! Reloading dashboard...'; location.reload(); }}
    else if (r.status === 401) {{
      authState.unlocked = false; renderAuthUI(); openAuthModal(null);
      msg.textContent = '🔐 Session locked — please unlock with your API_ADMIN_TOKEN.';
    }}
    else {{ msg.textContent = '🟡 Sync failed (status ' + r.status + '). Run /sync_market and /review in Telegram.'; }}
  }} catch (err) {{ msg.textContent = '🔴 Network error: ' + err; }}
  finally {{ btn.disabled = false; btn.textContent = '🔄 Sync Live Quotes & Run All 9 Agents'; }}
}});

// Tax Tab
const tx = DATA.tax;
document.getElementById('taxKpis').innerHTML = `
  <div class="card"><div class="k">US Dividends (${{tx.tax_year}})</div><div class="v">${{fmtINR(tx.dividend_total_inr)}}</div><div class="sub">${{fmtUSD(tx.dividend_total_usd)}}</div></div>
  <div class="card"><div class="k">Form 67 US Tax Credit</div><div class="v pos">${{fmtINR(tx.us_tax_withheld_inr)}}</div><div class="sub">${{fmtUSD(tx.us_tax_withheld_usd)}} withheld</div></div>
  <div class="card"><div class="k">Realised Capital Gains</div><div class="v">${{fmtINR(tx.capital_gain_st_inr + tx.capital_gain_lt_inr)}}</div><div class="sub">ST ${{fmtINR(tx.capital_gain_st_inr)}} · LT ${{fmtINR(tx.capital_gain_lt_inr)}}</div></div>
  <div class="card"><div class="k">Schedule FA Scope</div><div class="v">${{tx.fa_a3_lot_count}} lots</div><div class="sub">${{tx.fa_a2_count}} custodial account(s)</div></div>
`;
document.getElementById('harvestBody').innerHTML = (tx.harvest_candidates || []).map(c =>
  `<tr><td><b>${{c.ticker}}</b></td><td class="neg">-${{fmtUSD(c.loss_usd)}}</td><td class="neg">-${{fmtINR(c.loss_inr)}}</td></tr>`
).join('') || '<tr><td colspan="3" class="sub">No harvestable losses &gt; $25.</td></tr>';

// Mission Control Tab
document.getElementById('infraPills').innerHTML = Object.entries(sup.infra || {{}}).map(([k,v]) => `<span class="pill">${{k}}: ${{v}}</span>`).join('');
document.getElementById('feedPills').innerHTML = (sup.feeds || []).map(f => `<span class="pill ${{f.status==='HEALTHY'?'pill-ok':(f.status==='STALE'?'pill-warn':'pill-err')}}">${{f.feed_name}} · ${{f.detail}} (${{f.age_label}})</span>`).join('');
document.getElementById('agentGrid').innerHTML = (sup.agents || []).map(a => `<div class="agent-item"><div class="agent-name ${{a.status==='HEALTHY'?'pos':(a.status==='FAILED'?'neg':'warn')}}">${{a.label}} · ${{a.status}}</div><div class="agent-meta">${{a.age_label}} · ${{a.detail}}</div></div>`).join('');
document.getElementById('priceAlertList').innerHTML = (sup.price_alerts || []).map(r => `<div class="sub">▸ <b>${{r.symbol}}</b> ${{r.operator}} <code class="acc">${{r.target}}</code> (ID ${{r.id}})</div>`).join('') || '<div class="sub">No active custom alerts. Set one via /alert_price.</div>';
document.getElementById('thesisList').innerHTML = (sup.theses || []).map(t => `<div class="sub" style="margin-bottom:8px">▸ <b>${{t.ticker}}</b> (${{t.conviction}}) — <i>Invalidation:</i> ${{t.invalidation_trigger}}</div>`).join('') || '<div class="sub">No living theses saved yet. Run /thesis NVDA in Telegram.</div>';

// Benchmark Alpha (PME) & 12-Month SIP Rebalancer
const qnt = DATA.quant || {{}};
const pme = qnt.benchmark_pme || {{ comparisons: [] }};
document.getElementById('pmeGrid').innerHTML = (pme.comparisons || []).map(c => {{
  if (c.status !== 'AVAILABLE') {{
    return `<div class="agent-item"><div class="agent-name">${{c.name}}</div><div class="agent-meta">${{c.missing_reason || 'Historical EOD backfill needed'}}</div></div>`;
  }}
  const cls = c.alpha_usd >= 0 ? 'pos' : 'neg';
  const sign = c.alpha_usd >= 0 ? '+' : '';
  return `<div class="agent-item">
    <div class="k">vs ${{c.name}} (${{c.trades_replayed}} trades replayed)</div>
    <div class="v ${{cls}}" style="font-size:20px;margin-top:4px">${{sign}}${{fmtUSD(c.alpha_usd)}} (${{sign}}${{c.alpha_pct}}%)</div>
    <div class="sub">Your US Portfolio: <b>${{fmtUSD(c.actual_value_usd)}}</b> · Same cashflows in ${{c.ticker}}: <b>${{fmtUSD(c.benchmark_value_usd)}}</b></div>
  </div>`;
}}).join('') || '<div class="sub">No benchmark comparison available yet.</div>';

const reb = qnt.sip_rebalance || {{ rows: [], summary_advice: [] }};
document.getElementById('rebalAdvice').innerHTML = (reb.summary_advice || []).map(a => `<div>▸ ${{a}}</div>`).join('');
document.getElementById('rebalBody').innerHTML = (reb.rows || []).map(r => {{
  const driftCls = Math.abs(r.drift_12m_pct) > 4 ? 'warn' : 'pos';
  return `<tr><td><b>${{r.bucket}}</b></td><td>${{r.current_weight_pct}}%</td><td class="${{driftCls}}"><b>${{r.projected_12m_weight_pct}}%</b></td><td>${{r.target_weight_pct}}%</td><td>${{fmtINR(r.monthly_sip_inr)}}</td><td class="acc"><b>${{fmtINR(r.recommended_monthly_sip_inr)}}</b></td><td class="sub">${{r.action_note}}</td></tr>`;
}}).join('') || '<tr><td colspan="7" class="sub">No SIP drift data available yet.</td></tr>';

// SEC EDGAR Filings & FMP Fundamentals (Tab 3: Risk & Research)
const fmtBn = v => v ? '$' + (v / 1e9).toFixed(1) + 'B' : '—';
document.getElementById('secFilingsBody').innerHTML = (qnt.sec_filings || []).map(f =>
  `<tr><td><b>${{f.ticker}}</b></td><td><a href="${{f.url}}" target="_blank" style="color:var(--accent);text-decoration:none">${{f.headline}}</a></td><td class="sub">${{f.date}}</td></tr>`
).join('') || '<tr><td colspan="3" class="sub">No SEC filings persisted yet.</td></tr>';
document.getElementById('fmpFundBody').innerHTML = (qnt.fundamentals || []).map(f =>
  `<tr><td><b>${{f.ticker}}</b></td><td class="sub">${{f.period_end}}</td><td>${{fmtBn(f.revenue)}}</td><td>${{fmtBn(f.net_income)}}</td><td>${{f.eps !== null ? '$' + f.eps.toFixed(2) : '—'}}</td></tr>`
).join('') || '<tr><td colspan="5" class="sub">No FMP fundamentals persisted yet.</td></tr>';

// Tier 2 Tax Filing (Tab 4: India-US Tax)
const tf = DATA.tax_filing || {{}};
const ltcg = tf.fifo_ltcg || {{ by_ticker: [], unlocking_soon_lots: [] }};
document.getElementById('ltcgBadge').textContent = `LTCG ${{fmtUSD(ltcg.total_ltcg_value_usd || 0)}} · STCG ${{fmtUSD(ltcg.total_stcg_value_usd || 0)}}`;
document.getElementById('ltcgRuleNote').textContent = `${{ltcg.rule_source || '24-month holding rule'}} — ${{ltcg.ca_disclaimer || ''}}`;
if ((ltcg.unlocking_soon_lots || []).length) {{
  const strip = document.getElementById('ltcgSoonStrip');
  strip.style.display = 'flex';
  strip.innerHTML = `<b class="warn">⏳ Unlocking LTCG within 60 days:</b> ` + ltcg.unlocking_soon_lots.slice(0, 5).map(l =>
    `<span class="pill pill-warn">${{l.ticker}} (${{l.remaining_qty}} sh · ${{l.days_to_ltcg}}d left → ${{l.ltcg_unlock_date}})</span>`
  ).join('');
}}
document.getElementById('ltcgBody').innerHTML = (ltcg.by_ticker || []).map(t => {{
  const hasLtcg = Number(t.ltcg_value_usd) > 0;
  const soon = t.days_to_next_unlock !== null && t.days_to_next_unlock <= 60;
  const badge = soon
    ? `<span class="pill pill-warn">⏳ ${{t.days_to_next_unlock}}d to next LTCG</span>`
    : (hasLtcg ? '<span class="pill pill-ok">🟢 LTCG Ready</span>' : '<span class="pill">STCG</span>');
  return `<tr><td><b>${{t.ticker}}</b></td><td>${{t.total_open_lots}}</td><td class="pos">${{fmtUSD(t.ltcg_value_usd)}}</td><td>${{fmtUSD(t.stcg_value_usd)}}</td><td class="sub">${{t.next_unlock_date || 'All Eligible'}}</td><td>${{badge}}</td></tr>`;
}}).join('') || '<tr><td colspan="6" class="sub">No open FIFO lots found.</td></tr>';

// LRS & 20% TCS Tracker
const lrs = tf.lrs_tcs || {{ entries: [] }};
document.getElementById('lrsBadge').textContent = `${{lrs.financial_year || 'FY'}}: ${{fmtINR(lrs.fy_remitted_inr || 0)}} / ${{fmtINR(lrs.tcs_threshold_inr || 1000000)}} (${{lrs.used_pct || 0}}%)`;
document.getElementById('lrsMeta').textContent = `Headroom before ${{lrs.tcs_rate_pct || 20}}% TCS: ${{fmtINR(lrs.headroom_before_tcs_inr || 1000000)}} · TCS Paid FY: ${{fmtINR(lrs.fy_tcs_paid_inr || 0)}} · ${{lrs.rule_source || ''}}`;
document.getElementById('lrsBody').innerHTML = (lrs.entries || []).map(e =>
  `<tr><td>${{e.remittance_date}}</td><td><b>${{fmtINR(e.amount_inr)}}</b></td><td>₹${{Number(e.fx_rate).toFixed(2)}}/$</td><td class="acc">${{fmtUSD(e.usd_received)}}</td><td>${{fmtINR(e.tcs_paid_inr)}}</td><td class="sub">${{e.note || '—'}}</td></tr>`
).join('') || '<tr><td colspan="6" class="sub">No LRS wires logged yet. Log above or run /lrs_add in Telegram.</td></tr>';

document.getElementById('lrsForm').addEventListener('submit', async (e) => {{
  e.preventDefault();
  if (authState.required && !authState.unlocked) {{ openAuthModal(null); return; }}
  const msg = document.getElementById('lrsFormMsg');
  msg.textContent = 'Saving...';
  try {{
    const r = await fetch('/api/viz/lrs', {{
      method: 'POST',
      credentials: 'same-origin',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{
        remittance_date: document.getElementById('lrsDate').value,
        amount_inr: Number(document.getElementById('lrsAmt').value),
        fx_rate: Number(document.getElementById('lrsFx').value),
        tcs_paid_inr: Number(document.getElementById('lrsTcs').value || 0),
      }}),
    }});
    if (r.ok) {{ msg.textContent = '🟢 Saved! Reloading...'; location.reload(); }}
    else if (r.status === 401) {{ openAuthModal(null); msg.textContent = '🔐 Unlock APIs first.'; }}
    else {{ msg.textContent = '🔴 Error (' + r.status + ')'; }}
  }} catch (err) {{ msg.textContent = '🔴 ' + err; }}
}});

// Schedule FA Calendar-Year Table
const fa = tf.schedule_fa || {{ rows: [] }};
document.getElementById('faHeading').textContent = `ITR-2 Schedule FA (Table A3 — CY ${{fa.calendar_year || ''}})`;
document.getElementById('faMeta').textContent = `FX Basis: ${{fa.fx_basis || ''}} (@ ₹${{fa.fx_rate_used || 0}}/$) · ${{fa.ca_disclaimer || ''}}`;
document.getElementById('faBody').innerHTML = (fa.rows || []).map(r =>
  `<tr><td><b>${{r.ticker}}</b><div class="sub">${{r.entity_name}}</div></td><td class="sub">${{r.earliest_acquisition_date}}</td><td>${{fmtINR(r.initial_value_inr)}}</td><td class="acc"><b>${{fmtINR(r.peak_value_inr)}}</b></td><td class="sub">${{r.peak_date}}</td><td>${{fmtINR(r.closing_value_inr)}}</td><td>${{fmtINR(r.gross_dividends_inr)}}</td></tr>`
).join('') || '<tr><td colspan="7" class="sub">No foreign equity holdings in this Calendar Year.</td></tr>';
</script>
</body>
</html>"""
