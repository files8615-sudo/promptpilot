import sys

path = r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

# 1. Update CSS
css_insert = '''
    /* TENANT OPS */
    .risk-matrix {
      display: flex;
      flex-direction: column;
      gap: 6px;
      margin-top: 8px;
    }
    .risk-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      background: var(--surface-raised);
      padding: 6px 12px;
      border-radius: var(--radius-sm);
      border-left: 3px solid var(--border-default);
    }
    .risk-row.high { border-left-color: var(--status-error); background: rgba(255,82,82,0.1); }
    .risk-row.medium { border-left-color: var(--status-warn); }
    .risk-row.low { border-left-color: var(--status-ok); }
    
    .noisy-grid {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 8px;
      margin-top: 8px;
    }
    .noisy-card {
      background: var(--bg-darker);
      border: 1px dashed var(--border-subtle);
      padding: 10px;
      border-radius: var(--radius-sm);
      text-align: center;
    }
    .noisy-card.anomalous {
      border-color: var(--status-error);
      border-style: solid;
      background: rgba(255,82,82,0.15);
      animation: pulse-error 2s infinite;
    }
    .noisy-chart-bar {
      height: 4px;
      background: var(--secure-color);
      margin-top: 6px;
      border-radius: 2px;
      transition: width 0.3s ease;
    }
'''
if '/* TENANT OPS */' not in text:
    style_end = text.find('</style>')
    text = text[:style_end] + css_insert + text[style_end:]

# 2. Replace Secure Panel HTML
start_html = text.find('<!-- ────────── SECURE PANEL ────────── -->')
end_html = text.find('<!-- ────────── REPLAY PANEL (OPTIMIZE) ────────── -->')

new_html = '''<!-- ────────── TENANT OPS PANEL (SECURE) ────────── -->
    <section class="panel" id="panel-secure" role="tabpanel" aria-labelledby="sec-title">

      <div class="panel-header">
        <span class="panel-icon" aria-hidden="true">🏢</span>
        <span class="panel-title" id="sec-title" style="color:var(--secure-color)">Tenant Operations</span>
        <span class="panel-badge tag ok" id="topIsolationBadge">ISOLATION: 100%</span>
      </div>

      <!-- Isolation Health KPIs -->
      <div class="section">
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label">API Throughput</div>
            <div class="kpi-value info" id="topThroughput">0 req/s</div>
            <div class="kpi-sub">aggregate multi-tenant</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Active Rate Limits</div>
            <div class="kpi-value warn" id="topRateLimits">0</div>
            <div class="kpi-sub">tenants throttled</div>
          </div>
        </div>
      </div>

      <!-- Cross-Tenant Anomaly Detection -->
      <div class="section">
        <div class="section-title">Noisy Neighbor Detection</div>
        <div class="noisy-grid" id="noisyGrid">
          <!-- Filled by JS -->
        </div>
      </div>

      <!-- Tenant Risk Profiles -->
      <div class="section">
        <div class="section-title">Tenant Risk Profiles</div>
        <div class="risk-matrix" id="riskMatrix">
          <!-- Filled by JS -->
        </div>
      </div>

      <!-- Tenant Incident Timeline -->
      <div class="section">
        <div class="section-title">Governance Violations & Incidents</div>
        <div class="routing-stream" id="topIncidentStream" role="log" aria-live="polite" style="height: 120px;">
          <!-- Filled by JS -->
        </div>
      </div>

    </section>

    '''
text = text[:start_html] + new_html + text[end_html:]

# 3. Inject JS simulation loop
js_insert = '''
// --- TENANT OPS SIMULATION ---
const topState = {
  tenants: [
    { id: 'T1', name: 'Engineering', throughput: 120, baseline: 100, risk: 15 },
    { id: 'T2', name: 'Data Science', throughput: 450, baseline: 400, risk: 40 },
    { id: 'T3', name: 'Finance', throughput: 30, baseline: 30, risk: 5 },
    { id: 'T4', name: 'Marketing', throughput: 80, baseline: 80, risk: 10 }
  ],
  anomalousTenant: null,
  activeLimits: 0
};

function renderTenantOps() {
  // Update KPIs
  let totalTp = 0;
  topState.tenants.forEach(t => totalTp += t.throughput);
  document.getElementById('topThroughput').innerText = totalTp + ' req/s';
  document.getElementById('topRateLimits').innerText = topState.activeLimits;
  
  // Render Noisy Neighbors
  const ng = document.getElementById('noisyGrid');
  if (ng) {
    ng.innerHTML = topState.tenants.map(t => {
      const isAnomalous = topState.anomalousTenant === t.id;
      const cardClass = isAnomalous ? 'noisy-card anomalous' : 'noisy-card';
      const pct = Math.min(100, (t.throughput / (t.baseline * 2)) * 100);
      return '<div class="' + cardClass + '">' +
        '<div style="font-size:10px;font-weight:600">' + t.name + '</div>' +
        '<div style="font-size:11px;font-family:var(--font-mono);margin-top:4px">' + t.throughput + ' req/s</div>' +
        '<div class="noisy-chart-bar" style="width:' + pct + '%;' + (isAnomalous ? 'background:var(--status-error)' : '') + '"></div>' +
      '</div>';
    }).join('');
  }
  
  // Render Risk Matrix
  const rm = document.getElementById('riskMatrix');
  if (rm) {
    // Sort by risk descending
    const sorted = [...topState.tenants].sort((a,b) => b.risk - a.risk);
    rm.innerHTML = sorted.map(t => {
      let rClass = 'low';
      if (t.risk > 70) rClass = 'high';
      else if (t.risk > 30) rClass = 'medium';
      
      return '<div class="risk-row ' + rClass + '">' +
        '<div><strong>' + t.name + '</strong></div>' +
        '<div style="font-family:var(--font-mono);font-size:11px">Risk Score: ' + Math.floor(t.risk) + '/100</div>' +
      '</div>';
    }).join('');
  }
}

function appendTopIncident(msg, type = 'warn') {
  const stream = document.getElementById('topIncidentStream');
  if (!stream) return;
  const item = document.createElement('div');
  item.className = 'stream-item ' + type;
  const ts = new Date().toISOString().split('T')[1].slice(0, 12);
  item.innerHTML = '<span style="opacity:0.6;margin-right:8px">[' + ts + ']</span>' + msg;
  stream.prepend(item);
  if (stream.children.length > 20) stream.removeChild(stream.lastChild);
}

function tickTenantOps() {
  // Randomize throughput around baseline
  topState.tenants.forEach(t => {
    if (topState.anomalousTenant !== t.id) {
      t.throughput = t.baseline + Math.floor(Math.random() * 20 - 10);
      // Risk slowly decays
      t.risk = Math.max(0, t.risk - 0.5);
    }
  });
  
  // Occasional anomaly injection
  if (!topState.anomalousTenant && Math.random() < 0.05) {
    const target = topState.tenants[Math.floor(Math.random() * topState.tenants.length)];
    topState.anomalousTenant = target.id;
    target.throughput = target.baseline * 4; // Massive spike
    target.risk = Math.min(100, target.risk + 40);
    appendTopIncident('NOISY NEIGHBOR: ' + target.name + ' throughput spiked by 400%.', 'error');
    
    // Impact isolation health
    document.getElementById('topIsolationBadge').innerText = 'ISOLATION: DEGRADED';
    document.getElementById('topIsolationBadge').className = 'panel-badge tag warn';
    
    // Auto-resolve after a few ticks
    setTimeout(() => {
      topState.anomalousTenant = null;
      topState.activeLimits = 1;
      appendTopIncident('RATE LIMITER: ' + target.name + ' heavily throttled. Baseline restored.', 'info');
      document.getElementById('topIsolationBadge').innerText = 'ISOLATION: 100%';
      document.getElementById('topIsolationBadge').className = 'panel-badge tag ok';
      
      setTimeout(() => topState.activeLimits = 0, 4000);
    }, 4000);
  }
  
  // Occasional policy violation
  if (Math.random() < 0.08) {
    const t = topState.tenants[Math.floor(Math.random() * topState.tenants.length)];
    t.risk = Math.min(100, t.risk + 15);
    appendTopIncident('POLICY VIOLATION: ' + t.name + ' attempted cross-tenant data read. Blocked.', 'warn');
  }

  renderTenantOps();
}

// Init Tenant Ops
appendTopIncident('SYSTEM_INIT: SaaS Multi-Tenant Ops active.', 'ok');
renderTenantOps();
'''

js_init_target = "appendSreLog('SYSTEM_INIT: Reliability Ops Center online.', 'ok');"
js_idx = text.find(js_init_target)

if js_idx != -1:
    # We will just append the Tenant Ops code to the end of the script block right before `</script>`
    script_end = text.rfind('</script>')
    if script_end != -1:
        text = text[:script_end] + js_insert + '\n  setInterval(tickTenantOps, 2000);\n' + text[script_end:]
    else:
        print('Could not find </script>')
else:
    print('Target JS Init not found.')

with open(path, 'w', encoding='utf-8') as f:
    f.write(text)
print('Tenant Operations Dashboard update applied successfully.')
