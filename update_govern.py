import sys

path = r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

# 1. Update CSS
css_insert = '''
    /* COST GOVERNANCE */
    .tenant-heatmap {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 6px;
      margin-top: 8px;
    }
    .tenant-card {
      background: var(--surface-raised);
      border: 1px solid var(--border-default);
      border-radius: var(--radius-sm);
      padding: 8px;
      position: relative;
      transition: all 0.3s ease;
    }
    .tenant-card.safe { border-left: 3px solid rgba(0,200,83,0.8); }
    .tenant-card.warn { border-left: 3px solid rgba(255,171,0,0.8); background: rgba(255,171,0,0.05); }
    .tenant-card.danger { border-left: 3px solid rgba(255,82,82,0.8); background: rgba(255,82,82,0.1); }
    .tenant-card.throttled { border-left: 3px solid #8e24aa; opacity: 0.7; filter: grayscale(1); }
    
    .tenant-name { font-size: 10px; font-weight: 600; margin-bottom: 2px; }
    .tenant-spend { font-family: var(--font-mono); font-size: 11px; margin-bottom: 4px; }
    .tenant-quota { height: 3px; background: var(--surface-raised); border-radius: 2px; overflow: hidden; margin-top: 4px; }
    .tenant-quota-fill { height: 100%; transition: width 0.3s ease; }
    
    .anomaly-queue {
      max-height: 200px;
      overflow-y: auto;
    }
'''
if '/* COST GOVERNANCE */' not in text:
    style_end = text.find('</style>')
    text = text[:style_end] + css_insert + text[style_end:]

# 2. Replace Govern Panel HTML
start_html = text.find('<!-- ────────── GOVERN PANEL ────────── -->')
end_html = text.find('<!-- ────────── ROUTE PANEL ────────── -->')

new_html = '''<!-- ────────── GOVERN PANEL ────────── -->
    <section class="panel" id="panel-govern" role="tabpanel" aria-labelledby="gov-title">

      <div class="panel-header">
        <span class="panel-icon" aria-hidden="true">⚖️</span>
        <span class="panel-title" id="gov-title" style="color:var(--govern-color)">AI Cost Governance</span>
        <span class="panel-badge tag ok" id="govGlobalStatus">FINOPS ACTIVE</span>
      </div>

      <!-- Financial Observability KPIs -->
      <div class="section">
        <div class="section-title">Token Economics</div>
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label">Provider Spend</div>
            <div class="kpi-value ok" id="govTotalSpend">$0.00</div>
            <div class="kpi-sub">month-to-date</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Projected EOM</div>
            <div class="kpi-value warn" id="govProjected">$0.00</div>
            <div class="kpi-sub" id="govBudgetPct">0% of budget</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Routing Savings</div>
            <div class="kpi-value ok" id="govRouteSavings">$0.00</div>
            <div class="kpi-sub">via model cascade</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Cache Savings</div>
            <div class="kpi-value purple" id="govCacheSavings">$0.00</div>
            <div class="kpi-sub">semantic hits</div>
          </div>
        </div>
      </div>

      <!-- Tenant Spend Heatmaps -->
      <div class="section">
        <div class="section-title">
          Tenant Spend Velocity
          <div style="flex:1"></div>
          <button class="btn btn-ghost btn-sm" onclick="expandTenantLimits()">📊 Adjust Quotas</button>
        </div>
        <div class="tenant-heatmap" id="tenantHeatmap">
          <!-- Filled by JS -->
        </div>
      </div>

      <!-- Anomaly Alerts -->
      <div class="section">
        <div class="section-title">Anomaly Detection Alerts <span class="tag warn" style="margin-left:4px" id="anomalyBadge">0</span></div>
        <div class="anomaly-queue" id="anomalyQueue">
          <div style="font-size:10px;color:var(--text-muted);text-align:center;padding:10px;">No spending anomalies detected.</div>
        </div>
      </div>

      <!-- Enterprise Budgeting Workflows -->
      <div class="section">
        <div class="section-title">Cost Optimization Opportunities</div>
        
        <div class="incident-card" style="margin-bottom: 8px;">
          <div class="incident-header">
            <span class="incident-sev sev3">[INSIGHT]</span>
            <span class="incident-title">Shift generic chat to Gemini Flash</span>
          </div>
          <div class="incident-desc">
            Tenant "Marketing" is using GPT-4o for internal summaries. Routing this workload to Gemini Flash could save <strong>$1,200/wk</strong> with no loss in BLEU score.
          </div>
          <div class="incident-footer">
            <span class="tag info">ROUTING EFFICIENCY</span>
            <button class="btn btn-ghost btn-sm" onclick="applyCostOptimization(this, 1200)" style="color:var(--status-ok)">✨ Apply Strategy</button>
          </div>
        </div>
        
        <div class="incident-card">
          <div class="incident-header">
            <span class="incident-sev sev3">[INSIGHT]</span>
            <span class="incident-title">Increase semantic cache TTL</span>
          </div>
          <div class="incident-desc">
            "Data Science" tenant has a 68% semantic overlap on repetitive code queries. Increasing cache TTL from 1h to 24h will save <strong>$450/wk</strong>.
          </div>
          <div class="incident-footer">
            <span class="tag purple">CACHE EFFICIENCY</span>
            <button class="btn btn-ghost btn-sm" onclick="applyCostOptimization(this, 450)" style="color:var(--status-ok)">✨ Apply Strategy</button>
          </div>
        </div>

      </div>

    </section>

    '''
text = text[:start_html] + new_html + text[end_html:]

# 3. Inject JS simulation loop
js_insert = '''
  // --- GOVERNANCE SIMULATION ---
  const govState = {
    spend: 4250.00,
    budget: 10000.00,
    routeSavings: 1105.00,
    cacheSavings: 340.00,
    tenants: [
      { id: 't1', name: 'Engineering', spend: 2100, quota: 4000, rate: 0.5, throttled: false },
      { id: 't2', name: 'Data Science', spend: 1450, quota: 1500, rate: 2.5, throttled: false },
      { id: 't3', name: 'Marketing', spend: 200, quota: 500, rate: 0.1, throttled: false },
      { id: 't4', name: 'Support', spend: 400, quota: 1000, rate: 0.3, throttled: false },
      { id: 't5', name: 'Finance', spend: 50, quota: 100, rate: 0.05, throttled: false },
      { id: 't6', name: 'HR', spend: 50, quota: 200, rate: 0.02, throttled: false }
    ],
    anomalies: 0,
    optimizationApplied: false
  };

  function renderTenantHeatmap() {
    const grid = document.getElementById('tenantHeatmap');
    if (!grid) return;
    grid.innerHTML = govState.tenants.map(t => {
      const pct = (t.spend / t.quota) * 100;
      let state = 'safe';
      let color = 'var(--status-ok)';
      if (t.throttled) { state = 'throttled'; color = '#8e24aa'; }
      else if (pct > 90) { state = 'danger'; color = 'var(--status-error)'; }
      else if (pct > 75) { state = 'warn'; color = 'var(--status-warn)'; }
      
      return '<div class="tenant-card ' + state + '">' +
        '<div class="tenant-name">' + t.name + '</div>' +
        '<div class="tenant-spend">$' + t.spend.toFixed(0) + ' <span style="font-size:8px;opacity:0.5">/ $' + t.quota + '</span></div>' +
        '<div class="tenant-quota"><div class="tenant-quota-fill" style="width:' + Math.min(100, pct) + '%; background:' + color + '"></div></div>' +
        '</div>';
    }).join('');
  }

  function applyCostOptimization(btn, amount) {
    btn.innerText = 'Applied ✓';
    btn.disabled = true;
    btn.style.color = 'var(--text-muted)';
    
    if (amount === 1200) {
      govState.routeSavings += 1200;
      govState.tenants[2].rate *= 0.2; // reduce marketing spend rate
    } else {
      govState.cacheSavings += 450;
      govState.tenants[1].rate *= 0.5; // reduce DS spend rate
    }
    updateGovKPIs();
  }

  function throttleTenant(id, btn) {
    const t = govState.tenants.find(x => x.id === id);
    if (t) {
      t.throttled = true;
      t.rate = 0; // stop spending
      renderTenantHeatmap();
    }
    const card = btn.closest('.incident-card');
    if (card) {
      card.innerHTML = '<div style="color:var(--status-ok); font-size:11px; padding:10px; text-align:center;">Tenant ' + t.name + ' access revoked. Anomaly mitigated.</div>';
    }
    govState.anomalies = Math.max(0, govState.anomalies - 1);
    const badge = document.getElementById('anomalyBadge');
    if (badge) badge.innerText = govState.anomalies;
  }

  function triggerAnomaly(tenant) {
    const q = document.getElementById('anomalyQueue');
    if (!q) return;
    
    // Clear "No anomalies" message if present
    if (q.innerText.includes('No spending anomalies')) {
      q.innerHTML = '';
    }
    
    govState.anomalies++;
    const badge = document.getElementById('anomalyBadge');
    if (badge) badge.innerText = govState.anomalies;
    
    const spike = Math.floor(Math.random() * 800 + 400);
    const card = document.createElement('div');
    card.className = 'incident-card sev1';
    card.style.marginBottom = '8px';
    card.innerHTML = 
      '<div class="incident-header">' +
        '<span class="incident-sev sev1">[ANOMALY]</span>' +
        '<span class="incident-title">Velocity Spike — ' + tenant.name + '</span>' +
      '</div>' +
      '<div class="incident-desc">' +
        'Detected $'+spike+' spend velocity over last 15m. Projected to breach organizational quota in 4 hours.' +
      '</div>' +
      '<div class="incident-footer">' +
        '<span class="tag error">ACTION REQ</span>' +
        '<button class="btn btn-ghost btn-sm" onclick="throttleTenant(\\'' + tenant.id + '\\', this)" style="color:var(--status-error)">🛑 Throttle Tenant</button>' +
      '</div>';
      
    q.prepend(card);
  }

  function updateGovKPIs() {
    // Total spend
    const spendEl = document.getElementById('govTotalSpend');
    if (spendEl) spendEl.innerText = '$' + govState.spend.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
    
    // Projected EOM (simple mult)
    const proj = govState.spend * 2.4;
    const projEl = document.getElementById('govProjected');
    if (projEl) {
      projEl.innerText = '$' + proj.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
      projEl.className = 'kpi-value ' + (proj > govState.budget ? 'error' : 'warn');
    }
    const pctEl = document.getElementById('govBudgetPct');
    if (pctEl) {
      const pct = Math.floor((proj / govState.budget) * 100);
      pctEl.innerText = pct + '% of $10k budget';
      pctEl.style.color = proj > govState.budget ? 'var(--status-error)' : 'var(--text-muted)';
    }
    
    // Savings
    const rEl = document.getElementById('govRouteSavings');
    if (rEl) rEl.innerText = '$' + govState.routeSavings.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
    const cEl = document.getElementById('govCacheSavings');
    if (cEl) cEl.innerText = '$' + govState.cacheSavings.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
  }

  function tickGovernance() {
    let tickSpend = 0;
    let didHeatmapChange = false;
    
    govState.tenants.forEach(t => {
      if (!t.throttled) {
        // Random jitter to rate
        const r = t.rate * (0.8 + Math.random() * 0.4);
        t.spend += r;
        tickSpend += r;
        
        // Check if we just crossed 90%
        const prevPct = ((t.spend - r) / t.quota) * 100;
        const curPct = (t.spend / t.quota) * 100;
        if (prevPct <= 90 && curPct > 90) {
          triggerAnomaly(t);
        }
        
        // We consider it changed if it crosses 75 or 90
        if ((prevPct <= 75 && curPct > 75) || (prevPct <= 90 && curPct > 90)) {
          didHeatmapChange = true;
        }
      }
    });
    
    govState.spend += tickSpend;
    
    // Background savings slowly accumulate
    govState.routeSavings += (Math.random() * 0.5);
    govState.cacheSavings += (Math.random() * 0.3);
    
    updateGovKPIs();
    
    // Update heatmap visual widths/colors
    renderTenantHeatmap();
  }

  // Init Govern
  renderTenantHeatmap();
  updateGovKPIs();
'''

# Find insertion point for JS (just after SRE initialization)
js_init_target = "appendSreLog('SYSTEM_INIT: Reliability Ops Center online.', 'ok');"
js_idx = text.find(js_init_target)

if js_idx != -1:
    js_idx += len(js_init_target)
    # Insert Gov simulation block
    text = text[:js_idx] + '\n\n' + js_insert + '\n  setInterval(tickGovernance, 2000);' + text[js_idx:]
else:
    print('Target JS Init not found.')

with open(path, 'w', encoding='utf-8') as f:
    f.write(text)
print('AI Cost Governance update applied successfully.')
