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
  <title>Investment OS — Obsidian Mint Dashboard</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
  <style>
    :root {{
      --bg:#070D12; --card:#0D161D; --elev:#13202A; --border:#1C2F3B;
      --accent:#2DD4BF; --mint:#34D399; --teal:#0F766E; --amber:#FBBF24; --coral:#FB7185;
      --text:#F0FDFA; --muted:#8BA3B0;
    }}
    * {{ box-sizing:border-box; }}
    body {{ font-family:-apple-system,BlinkMacSystemFont,'Inter',sans-serif; background:var(--bg); color:var(--text); margin:0; padding:20px; }}
    .wrap {{ max-width:1180px; margin:0 auto; }}
    .topbar {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:18px; }}
    .brand {{ display:flex; align-items:center; gap:10px; font-size:22px; font-weight:700; letter-spacing:-.02em; }}
    .badge {{ background:rgba(45,212,191,0.12); color:var(--accent); border:1px solid rgba(45,212,191,0.3); padding:4px 12px; border-radius:99px; font-size:12px; font-weight:500; }}
    .tabs {{ display:flex; gap:8px; flex-wrap:wrap; margin-bottom:20px; border-bottom:1px solid var(--border); padding-bottom:12px; }}
    .tab-btn {{ background:var(--card); color:var(--muted); border:1px solid var(--border); padding:9px 16px; border-radius:10px; cursor:pointer; font-size:13px; font-weight:600; transition:all .15s; }}
    .tab-btn:hover {{ color:var(--text); border-color:var(--accent); }}
    .tab-btn.active {{ background:rgba(45,212,191,0.14); color:var(--accent); border-color:var(--accent); }}
    .tab-panel {{ display:none; }}
    .tab-panel.active {{ display:block; }}
    .grid-4 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:14px; margin-bottom:18px; }}
    .grid-2 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(360px,1fr)); gap:16px; margin-bottom:18px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:18px; }}
    .card h3 {{ margin:0 0 12px 0; color:var(--accent); font-size:12px; text-transform:uppercase; letter-spacing:.08em; }}
    .k {{ font-size:11px; color:var(--muted); text-transform:uppercase; letter-spacing:.06em; }}
    .v {{ font-size:24px; font-weight:700; margin-top:6px; }}
    .sub {{ font-size:12px; color:var(--muted); margin-top:4px; }}
    .chart-box {{ position:relative; height:260px; width:100%; }}
    .pos {{ color:var(--mint); }} .warn {{ color:var(--amber); }} .neg {{ color:var(--coral); }} .acc {{ color:var(--accent); }}
    .pills {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:8px; }}
    .pill {{ font-size:12px; padding:5px 11px; border-radius:99px; border:1px solid var(--border); background:var(--elev); color:var(--text); text-decoration:none; }}
    .pill-ok {{ color:var(--mint); border-color:rgba(52,211,153,0.35); }}
    .pill-warn {{ color:var(--amber); border-color:rgba(251,191,36,0.35); }}
    .pill-err {{ color:var(--coral); border-color:rgba(251,113,133,0.35); }}
    .controls {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:14px; }}
    .filter-btn {{ background:var(--elev); color:var(--muted); border:1px solid var(--border); padding:6px 12px; border-radius:8px; cursor:pointer; font-size:12px; }}
    .filter-btn.active {{ color:var(--accent); border-color:var(--accent); background:rgba(45,212,191,0.12); }}
    .search-in {{ background:var(--elev); color:var(--text); border:1px solid var(--border); padding:6px 12px; border-radius:8px; font-size:13px; margin-left:auto; min-width:180px; }}
    .search-in:focus {{ outline:none; border-color:var(--accent); }}
    table {{ width:100%; border-collapse:collapse; font-size:13px; }}
    th {{ color:var(--muted); font-weight:600; font-size:11px; text-transform:uppercase; letter-spacing:.05em; }}
    th,td {{ text-align:left; padding:10px 8px; border-bottom:1px solid var(--border); }}
    tr:hover {{ background:rgba(45,212,191,0.04); }}
    .agent-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:10px; }}
    .agent-item {{ background:var(--elev); border:1px solid var(--border); border-radius:10px; padding:12px; }}
    .agent-name {{ font-weight:600; font-size:13px; }}
    .agent-meta {{ font-size:12px; color:var(--muted); margin-top:4px; }}
  </style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div class="brand">💠 Investment OS <span class="badge">Read-Only · Zero Trading Permissions</span></div>
    <div id="topStatusPill" class="pill"></div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" data-tab="overview">💠 Overview</button>
    <button class="tab-btn" data-tab="holdings">📊 Holdings &amp; Risk</button>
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
  </section>

  <!-- TAB 2: HOLDINGS & RISK -->
  <section id="tab-holdings" class="tab-panel">
    <div class="grid-2">
      <div class="card"><h3>Theme Exposure: Actual vs Leverage-Adjusted (%)</h3><div class="chart-box"><canvas id="clusterChart"></canvas></div></div>
      <div class="card"><h3>Risk Radar &amp; Correlations</h3><div id="riskList"></div><div id="corrList" style="margin-top:14px"></div></div>
    </div>
    <div class="card">
      <h3>All Tracked Holdings</h3>
      <div class="controls">
        <button class="filter-btn active" data-group="all">All</button>
        <button class="filter-btn" data-group="us_stock">US Stocks</button>
        <button class="filter-btn" data-group="etf">ETFs</button>
        <button class="filter-btn" data-group="leveraged">Leveraged (2x/3x)</button>
        <button class="filter-btn" data-group="in_mf">India MFs</button>
        <input id="holdingSearch" class="search-in" placeholder="Filter ticker or name..." />
      </div>
      <div style="overflow-x:auto">
        <table>
          <thead><tr><th>Ticker</th><th>Class</th><th>Weight</th><th>Qty</th><th>Market Value</th><th>Unrealised P&amp;L</th><th>Status</th></tr></thead>
          <tbody id="holdingsBody"></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 3: INDIA-US TAX -->
  <section id="tab-tax" class="tab-panel">
    <div class="grid-4" id="taxKpis"></div>
    <div class="grid-2">
      <div class="card"><h3>Quarterly US Dividend Income (₹)</h3><div class="chart-box"><canvas id="divChart"></canvas></div></div>
      <div class="card"><h3>Tax-Loss Harvesting Candidates</h3><table><thead><tr><th>Ticker</th><th>Unrealised Loss ($)</th><th>Est. Loss (₹)</th></tr></thead><tbody id="harvestBody"></tbody></table></div>
    </div>
  </section>

  <!-- TAB 4: MISSION CONTROL -->
  <section id="tab-supervisor" class="tab-panel">
    <div class="card" style="margin-bottom:16px"><h3>Core Infrastructure &amp; Data Feeds</h3><div class="pills" id="infraPills"></div><div class="pills" id="feedPills" style="margin-top:10px"></div></div>
    <div class="card" style="margin-bottom:16px"><h3>Specialist Agents (9/9 Live Status)</h3><div class="agent-grid" id="agentGrid"></div></div>
    <div class="grid-2">
      <div class="card"><h3>Active Custom Price &amp; FX Alerts</h3><div id="priceAlertList"></div></div>
      <div class="card"><h3>Living Investment Theses</h3><div id="thesisList"></div></div>
    </div>
    <div class="card" style="margin-top:16px">
      <h3>Read-Only Visualization JSON APIs</h3>
      <div class="pills">
        <a class="pill" href="/api/viz/overview" target="_blank">/api/viz/overview</a>
        <a class="pill" href="/api/viz/allocation" target="_blank">/api/viz/allocation</a>
        <a class="pill" href="/api/viz/holdings" target="_blank">/api/viz/holdings</a>
        <a class="pill" href="/api/viz/performance" target="_blank">/api/viz/performance</a>
        <a class="pill" href="/api/viz/tax" target="_blank">/api/viz/tax</a>
        <a class="pill" href="/api/viz/supervisor" target="_blank">/api/viz/supervisor</a>
      </div>
    </div>
  </section>
</div>

<script>
const DATA = {data_json};
const C = {{ accent:'#2DD4BF', mint:'#34D399', teal:'#14B8A6', deep:'#0F766E', slate:'#475569', amber:'#FBBF24', coral:'#FB7185', grid:'#1C2F3B', text:'#8BA3B0' }};
const fmtINR = n => '₹' + Math.round(n || 0).toLocaleString('en-IN');
const fmtUSD = n => '$' + Number(n || 0).toLocaleString('en-US', {{minimumFractionDigits:2, maximumFractionDigits:2}});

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
document.getElementById('kpiRow').innerHTML = `
  <div class="card"><div class="k">Tracked Net Worth (INR)</div><div class="v acc">${{fmtINR(ov.net_worth_inr)}}</div><div class="sub">US ${{ov.usd_exposure_pct}}% · India ${{ov.inr_exposure_pct}}% (@ ₹${{ov.usd_inr_rate}}/$)</div></div>
  <div class="card"><div class="k">Provisional US XIRR</div><div class="v ${{ov.xirr_pct >= 0 ? 'pos' : 'neg'}}">${{ov.xirr_pct !== null ? (ov.xirr_pct >= 0 ? '+' : '') + ov.xirr_pct.toFixed(2) + '% p.a.' : 'UNAVAILABLE'}}</div><div class="sub">${{ov.xirr_status}}</div></div>
  <div class="card"><div class="k">Diversification (Effective N)</div><div class="v">${{ov.effective_positions_n}} / ${{ov.positions_count}}</div><div class="sub">Leverage ${{ov.leverage_multiplier}}x · HHI ${{ov.hhi_index}}</div></div>
  <div class="card"><div class="k">US Estate Tax ($60k Limit)</div><div class="v">${{ov.estate_tax_used_pct}}% used</div><div class="sub">${{fmtUSD(ov.estate_tax_headroom_usd)}} headroom · Goal ${{ov.goal.target_year}}</div></div>
`;

Chart.defaults.color = C.text;
Chart.defaults.borderColor = C.grid;

// 1. Allocation Donut
const buckets = DATA.allocation.buckets || [];
new Chart(document.getElementById('allocChart'), {{
  type: 'doughnut',
  data: {{
    labels: buckets.map(b => `${{b.label}} (${{b.weight_pct}}%)`),
    datasets: [{{ data: buckets.map(b => b.value_inr), backgroundColor: [C.accent, C.mint, C.teal, C.deep, C.amber, C.coral], borderColor: '#0D161D', borderWidth: 2 }}]
  }},
  options: {{ responsive:true, maintainAspectRatio:false, cutout:'64%', plugins:{{ legend:{{ position:'right' }} }} }}
}});

// 2. P&L Attribution Horizontal Bar
const pnl = DATA.performance.pnl_attribution || [];
new Chart(document.getElementById('pnlChart'), {{
  type: 'bar',
  data: {{
    labels: pnl.map(p => p.ticker),
    datasets: [{{ label:'Unrealised P&L ($)', data: pnl.map(p => p.pnl_usd), backgroundColor: pnl.map(p => p.pnl_usd >= 0 ? C.mint : C.coral), borderRadius: 6 }}]
  }},
  options: {{ indexAxis:'y', responsive:true, maintainAspectRatio:false, plugins:{{ legend:{{ display:false }} }} }}
}});

// 3. Cumulative Invested Cashflow Area
const flows = DATA.performance.monthly_flows || [];
new Chart(document.getElementById('flowChart'), {{
  type: 'line',
  data: {{
    labels: flows.map(f => f.month),
    datasets: [{{ label:'Cumulative Invested ($)', data: flows.map(f => f.cumulative_net_usd), borderColor: C.accent, backgroundColor:'rgba(45,212,191,0.14)', fill:true, tension:0.3 }}]
  }},
  options: {{ responsive:true, maintainAspectRatio:false }}
}});

// 4. 2030 Goal Trajectory
const g = ov.goal;
new Chart(document.getElementById('goalChart'), {{
  type: 'bar',
  data: {{
    labels: ['Current', '12% CAGR', '15% CAGR', '18% CAGR', 'Target'],
    datasets: [{{ label:'₹ Crore', data: [g.current_inr, g.projected_12pct_inr, g.projected_15pct_inr, g.projected_18pct_inr, g.target_inr].map(v => +(v/1e7).toFixed(2)), backgroundColor: [C.slate, C.deep, C.teal, C.mint, C.accent], borderRadius: 6 }}]
  }},
  options: {{ responsive:true, maintainAspectRatio:false, plugins:{{ legend:{{ display:false }} }} }}
}});

// 5. Theme Clusters Grouped Bar
const clusters = DATA.allocation.clusters || [];
new Chart(document.getElementById('clusterChart'), {{
  type: 'bar',
  data: {{
    labels: clusters.map(c => c.name),
    datasets: [
      {{ label:'Actual %', data: clusters.map(c => c.raw_weight_pct), backgroundColor: C.accent, borderRadius: 5 }},
      {{ label:'Leverage-Adjusted %', data: clusters.map(c => c.leverage_adjusted_pct), backgroundColor: C.amber, borderRadius: 5 }}
    ]
  }},
  options: {{ responsive:true, maintainAspectRatio:false }}
}});

// Risk & Correlations
document.getElementById('riskList').innerHTML = (DATA.allocation.warnings || []).length
  ? DATA.allocation.warnings.map(w => `<div class="pill pill-warn" style="margin:4px 0;display:block">[${{w.severity}}] ${{w.message}}</div>`).join('')
  : '<div class="pill pill-ok">No active risk warnings</div>';
document.getElementById('corrList').innerHTML = (DATA.allocation.correlations || []).length
  ? '<div class="k" style="margin-bottom:6px">Top Statistical Correlations</div>' + DATA.allocation.correlations.map(c => `<div class="sub">▸ ${{c.pair}}: <b class="acc">r = ${{c.pearson_r}}</b> (${{c.days}}d)</div>`).join('')
  : '';

// Filterable Holdings Table
let activeGroup = 'all';
function renderHoldings() {{
  const q = (document.getElementById('holdingSearch').value || '').toLowerCase();
  const rows = (DATA.holdings.holdings || []).filter(h => (activeGroup === 'all' || h.group === activeGroup) && (h.ticker.toLowerCase().includes(q) || h.company_name.toLowerCase().includes(q)));
  document.getElementById('holdingsBody').innerHTML = rows.map(h => {{
    const cur = h.currency === 'INR' ? '₹' : '$';
    const cls = h.unrealised_pnl >= 0 ? 'pos' : 'neg';
    const tags = [h.is_leveraged ? '<span class="pill pill-warn">2x/3x</span>' : '', h.harvest_candidate ? '<span class="pill pill-err">Harvest</span>' : '', h.conviction ? `<span class="pill pill-ok">${{h.conviction}}</span>` : ''].filter(Boolean).join(' ');
    return `<tr><td><b>${{h.ticker}}</b><div class="sub">${{h.company_name}}</div></td><td>${{h.asset_class}}</td><td>${{h.weight_pct}}%</td><td>${{h.quantity.toFixed(4)}}</td><td>${{cur}}${{h.market_value.toLocaleString()}}</td><td class="${{cls}}">${{cur}}${{h.unrealised_pnl >= 0 ? '+' : ''}}${{h.unrealised_pnl.toLocaleString()}} (${{h.pnl_pct >= 0 ? '+' : ''}}${{h.pnl_pct}}%)</td><td>${{tags || '—'}}</td></tr>`;
  }}).join('') || '<tr><td colspan="7" class="sub">No matching holdings.</td></tr>';
}}
document.querySelectorAll('.filter-btn').forEach(b => b.addEventListener('click', () => {{
  document.querySelectorAll('.filter-btn').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); activeGroup = b.dataset.group; renderHoldings();
}}));
document.getElementById('holdingSearch').addEventListener('input', renderHoldings);
renderHoldings();

// Tax Tab
const tx = DATA.tax;
document.getElementById('taxKpis').innerHTML = `
  <div class="card"><div class="k">US Dividends (${{tx.tax_year}})</div><div class="v acc">${{fmtINR(tx.dividend_total_inr)}}</div><div class="sub">${{fmtUSD(tx.dividend_total_usd)}}</div></div>
  <div class="card"><div class="k">Form 67 US Tax Credit</div><div class="v pos">${{fmtINR(tx.us_tax_withheld_inr)}}</div><div class="sub">${{fmtUSD(tx.us_tax_withheld_usd)}} withheld</div></div>
  <div class="card"><div class="k">Realised Capital Gains</div><div class="v">${{fmtINR(tx.capital_gain_st_inr + tx.capital_gain_lt_inr)}}</div><div class="sub">ST ${{fmtINR(tx.capital_gain_st_inr)}} · LT ${{fmtINR(tx.capital_gain_lt_inr)}}</div></div>
  <div class="card"><div class="k">Schedule FA Scope</div><div class="v">${{tx.fa_a3_lot_count}} lots</div><div class="sub">${{tx.fa_a2_count}} custodial account(s)</div></div>
`;
const qd = tx.quarterly_dividends_inr || [];
new Chart(document.getElementById('divChart'), {{
  type: 'bar',
  data: {{
    labels: qd.length ? qd.map(q => q.quarter) : ['No Tax Report Imported'],
    datasets: [{{ label:'Dividend Income (₹)', data: qd.length ? qd.map(q => q.inr) : [0], backgroundColor: C.accent, borderRadius: 6 }}]
  }},
  options: {{ responsive:true, maintainAspectRatio:false, plugins:{{ legend:{{ display:false }} }} }}
}});
document.getElementById('harvestBody').innerHTML = (tx.harvest_candidates || []).map(c =>
  `<tr><td><b>${{c.ticker}}</b></td><td class="neg">-${{fmtUSD(c.loss_usd)}}</td><td class="neg">-${{fmtINR(c.loss_inr)}}</td></tr>`
).join('') || '<tr><td colspan="3" class="sub">No harvestable losses &gt; $25.</td></tr>';

// Mission Control Tab
document.getElementById('infraPills').innerHTML = Object.entries(sup.infra || {{}}).map(([k,v]) => `<span class="pill">${{k}}: ${{v}}</span>`).join('');
document.getElementById('feedPills').innerHTML = (sup.feeds || []).map(f => `<span class="pill ${{f.status==='HEALTHY'?'pill-ok':(f.status==='STALE'?'pill-warn':'pill-err')}}">${{f.feed_name}} · ${{f.detail}} (${{f.age_label}})</span>`).join('');
document.getElementById('agentGrid').innerHTML = (sup.agents || []).map(a => `<div class="agent-item"><div class="agent-name ${{a.status==='HEALTHY'?'pos':(a.status==='FAILED'?'neg':'warn')}}">${{a.label}} · ${{a.status}}</div><div class="agent-meta">${{a.age_label}} · ${{a.detail}}</div></div>`).join('');
document.getElementById('priceAlertList').innerHTML = (sup.price_alerts || []).map(r => `<div class="sub">▸ <b>${{r.symbol}}</b> ${{r.operator}} <code class="acc">${{r.target}}</code> (ID ${{r.id}})</div>`).join('') || '<div class="sub">No active custom alerts. Set one via /alert_price.</div>';
document.getElementById('thesisList').innerHTML = (sup.theses || []).map(t => `<div class="sub" style="margin-bottom:8px">▸ <b>${{t.ticker}}</b> (${{t.conviction}}) — <i>Invalidation:</i> ${{t.invalidation_trigger}}</div>`).join('') || '<div class="sub">No living theses saved yet. Run /thesis NVDA in Telegram.</div>';
</script>
</body>
</html>"""
