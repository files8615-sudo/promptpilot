import sys

path = r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

# 1. Update CSS for Enterprise Dark Theme & HUD
css_insert = '''
    /* COCKPIT OVERRIDES & HUD */
    :root {
      --bg-main: #0a0a0a !important;
      --bg-darker: #000000 !important;
      --surface-raised: #141414 !important;
      --border-default: #222222 !important;
      --border-subtle: #1a1a1a !important;
    }
    body {
      background-color: var(--bg-main) !important;
      color: #eaeaea !important;
      padding-top: 50px; /* Space for HUD */
    }
    .panel {
      border: 1px solid var(--border-default) !important;
      background-color: var(--bg-main) !important;
    }
    
    .global-hud {
      position: fixed;
      top: 0; left: 0; right: 0;
      height: 40px;
      background: #000;
      border-bottom: 1px solid #333;
      z-index: 1000;
      display: flex;
      align-items: center;
      padding: 0 16px;
      gap: 16px;
      font-family: var(--font-mono);
      font-size: 11px;
    }
    .hud-brand { font-weight: 900; color: #fff; letter-spacing: 1px; font-family: var(--font-sans); font-size: 13px; }
    .hud-item { display: flex; align-items: center; gap: 6px; }
    .hud-label { color: #888; }
    .hud-val { color: #fff; font-weight: 600; }
    .hud-val.alert { color: var(--status-error); text-shadow: 0 0 4px var(--status-error); animation: pulse-error 2s infinite; }
    
    .kbd-shortcut {
      background: #222; border: 1px solid #444; border-radius: 4px; padding: 2px 6px; font-size: 9px; margin-left: 4px;
    }

    /* ROUTING OPS */
    .provider-grid {
      display: flex;
      flex-direction: column;
      gap: 6px;
      margin-top: 8px;
    }
    .provider-row {
      display: flex;
      align-items: center;
      background: var(--surface-raised);
      padding: 8px;
      border-radius: var(--radius-sm);
      border-left: 3px solid var(--border-default);
      transition: all 0.3s ease;
    }
    .provider-row.active { border-left-color: var(--route-color); background: rgba(0, 188, 212, 0.1); }
    .provider-row.failing { border-left-color: var(--status-error); opacity: 0.6; }
    
    .latency-bar-container {
      flex: 1;
      height: 6px;
      background: var(--bg-darker);
      border-radius: 3px;
      margin: 0 12px;
      position: relative;
    }
    .latency-bar-fill {
      height: 100%;
      border-radius: 3px;
      transition: width 0.3s ease, background 0.3s ease;
    }
'''
if '/* COCKPIT OVERRIDES & HUD */' not in text:
    style_end = text.find('</style>')
    text = text[:style_end] + css_insert + text[style_end:]

# 2. Inject Global HUD HTML
hud_html = '''
    <!-- GLOBAL HUD -->
    <div class="global-hud">
      <div class="hud-brand">AI COCKPIT</div>
      <div style="width: 1px; height: 16px; background: #333;"></div>
      <div class="hud-item"><span class="hud-label">FLEET TPS:</span> <span class="hud-val" id="hudTps">0</span></div>
      <div class="hud-item"><span class="hud-label">SLO BURN:</span> <span class="hud-val" id="hudBurn">1.0x</span></div>
      <div class="hud-item"><span class="hud-label">ANOMALIES:</span> <span class="hud-val" id="hudAnom">0</span></div>
      <div class="hud-item"><span class="hud-label">ISOLATION:</span> <span class="hud-val" id="hudIso">100%</span></div>
      <div style="flex: 1"></div>
      <div class="hud-item"><span class="hud-label">NAV:</span> <span style="color:#aaa">Press <kbd class="kbd-shortcut">Ctrl+1..7</kbd> to switch</span></div>
    </div>
'''
if '<!-- GLOBAL HUD -->' not in text:
    body_start = text.find('<body>') + len('<body>')
    text = text[:body_start] + hud_html + text[body_start:]

# 3. Replace Route Panel HTML
start_route = text.find('<!-- ────────── ROUTE PANEL ────────── -->')
end_route = text.find('<!-- ────────── TENANT OPS PANEL (SECURE) ────────── -->')

new_route_html = '''<!-- ────────── ROUTE PANEL ────────── -->
    <section class="panel" id="panel-route" role="tabpanel" aria-labelledby="rte-title">

      <div class="panel-header">
        <span class="panel-icon" aria-hidden="true">🔀</span>
        <span class="panel-title" id="rte-title" style="color:var(--route-color)">AI Routing Ops</span>
        <span class="panel-badge tag info">CASCADING</span>
      </div>

      <!-- Strategy Selector -->
      <div class="section">
        <div class="section-title">Global Routing Strategy</div>
        <div class="form-group">
          <select class="form-select" id="routeStrategy" aria-label="Select routing strategy">
            <option value="HYBRID" selected>⚡ Hybrid (Cost + Latency)</option>
            <option value="COST_OPTIMIZED">💰 Cost Optimized</option>
            <option value="LATENCY_OPTIMIZED">🚀 Latency Optimized</option>
            <option value="CAPABILITY">🎯 Capability Match</option>
          </select>
        </div>
      </div>

      <!-- Provider Health Matrix -->
      <div class="section">
        <div class="section-title">Provider Health & Latency</div>
        <div class="provider-grid" id="providerGrid">
          <!-- Filled by JS -->
        </div>
      </div>

      <!-- Fallback Simulation -->
      <div class="section">
        <div class="section-title">Routing Simulation</div>
        <div class="incident-card" style="margin-bottom:8px;">
          <div class="incident-header">
            <span class="incident-sev sev2" id="routeMode">[ACTIVE]</span>
            <span class="incident-title" id="routeTitle">Primary Edge</span>
          </div>
          <div class="incident-desc" id="routeDesc">
            Routing 95% of traffic to GPT-4o. P99 Latency: 250ms.
          </div>
        </div>
        <div class="btn-row">
          <button class="btn btn-ghost mitigation-btn" onclick="triggerProviderOutage()" style="color:var(--status-error)">💥 Induce Latency Spike</button>
        </div>
      </div>
      
    </section>

    '''
if start_route != -1 and end_route != -1:
    text = text[:start_route] + new_route_html + text[end_route:]

# 4. Inject Javascript
js_insert = '''
// --- GLOBAL COCKPIT HUD & KEYBINDS ---
document.addEventListener('keydown', function(e) {
  if (e.ctrlKey) {
    const keyMap = {
      '1': 'panel-observe',
      '2': 'panel-govern',
      '3': 'panel-route',
      '4': 'panel-secure',
      '5': 'panel-optimize',
      '6': 'panel-audit',
      '7': 'panel-supervise'
    };
    if (keyMap[e.key]) {
      e.preventDefault();
      switchTab(keyMap[e.key]);
    }
  }
});

function tickGlobalHUD() {
  // Aggregate from SRE
  if (typeof sreState !== 'undefined') {
    const tps = sreState.tps ? sreState.tps[sreState.tps.length - 1] : 0;
    document.getElementById('hudTps').innerText = tps.toLocaleString();
    const br = sreState.burnRate || 1.0;
    document.getElementById('hudBurn').innerText = br.toFixed(1) + 'x';
    document.getElementById('hudBurn').className = 'hud-val ' + (br > 5 ? 'alert' : '');
  }
  
  // Aggregate from Govern & Tenant Ops
  let anom = 0;
  if (typeof govState !== 'undefined') anom += govState.anomalies;
  if (typeof topState !== 'undefined' && topState.anomalousTenant) anom += 1;
  
  const anomEl = document.getElementById('hudAnom');
  if (anomEl) {
    anomEl.innerText = anom;
    anomEl.className = 'hud-val ' + (anom > 0 ? 'alert' : '');
  }
  
  if (typeof topState !== 'undefined') {
    const iso = topState.anomalousTenant ? 'DEGRADED' : '100%';
    document.getElementById('hudIso').innerText = iso;
    document.getElementById('hudIso').className = 'hud-val ' + (iso !== '100%' ? 'alert' : '');
  }
}
setInterval(tickGlobalHUD, 1000);

// --- ROUTING SIMULATION ---
const routeState = {
  providers: [
    { id: 'p1', name: 'GPT-4o (Azure East)', latency: 250, target: 200, status: 'active', load: 85 },
    { id: 'p2', name: 'Claude 3.5 Sonnet', latency: 450, target: 400, status: 'standby', load: 10 },
    { id: 'p3', name: 'Local Llama 3 (Edge)', latency: 80, target: 80, status: 'standby', load: 5 }
  ],
  outage: false
};

function renderRouting() {
  const grid = document.getElementById('providerGrid');
  if (!grid) return;
  
  grid.innerHTML = routeState.providers.map(p => {
    let color = 'var(--status-ok)';
    if (p.latency > 1500) color = 'var(--status-error)';
    else if (p.latency > 800) color = 'var(--status-warn)';
    
    let pct = Math.min(100, (p.latency / 2000) * 100);
    
    return '<div class="provider-row ' + (p.status === 'failing' ? 'failing' : (p.status === 'active' ? 'active' : '')) + '">' +
      '<div style="width:120px"><strong>' + p.name + '</strong></div>' +
      '<div class="latency-bar-container"><div class="latency-bar-fill" style="width:' + pct + '%; background:' + color + '"></div></div>' +
      '<div style="width:60px; text-align:right; font-family:var(--font-mono)">' + p.latency + 'ms</div>' +
    '</div>';
  }).join('');
}

function triggerProviderOutage() {
  routeState.outage = true;
  routeState.providers[0].latency = 3500;
  routeState.providers[0].status = 'failing';
  routeState.providers[0].load = 0;
  
  routeState.providers[1].status = 'active';
  routeState.providers[1].load = 95;
  
  document.getElementById('routeMode').innerText = '[FAILOVER]';
  document.getElementById('routeMode').className = 'incident-sev sev1';
  document.getElementById('routeTitle').innerText = 'Cascading to Secondary';
  document.getElementById('routeDesc').innerText = 'Primary API latency > 3000ms. Shifted 95% traffic to Claude 3.5 Sonnet.';
  
  renderRouting();
  
  setTimeout(() => {
    routeState.outage = false;
    routeState.providers[0].latency = 250;
    routeState.providers[0].status = 'active';
    routeState.providers[0].load = 85;
    
    routeState.providers[1].status = 'standby';
    routeState.providers[1].load = 10;
    
    document.getElementById('routeMode').innerText = '[ACTIVE]';
    document.getElementById('routeMode').className = 'incident-sev sev2';
    document.getElementById('routeTitle').innerText = 'Primary Edge';
    document.getElementById('routeDesc').innerText = 'Routing 95% of traffic to GPT-4o. P99 Latency: 250ms.';
  }, 6000);
}

function tickRouting() {
  routeState.providers.forEach(p => {
    if (routeState.outage && p.id === 'p1') {
      p.latency = 3000 + Math.floor(Math.random() * 1000);
    } else {
      p.latency = p.target + Math.floor(Math.random() * 40 - 20);
    }
  });
  renderRouting();
}
setInterval(tickRouting, 1500);
'''

# We append the new JS logic before `</script>`
script_end = text.rfind('</script>')
if script_end != -1:
    text = text[:script_end] + js_insert + '\n' + text[script_end:]
else:
    print('Failed to inject JS')

with open(path, 'w', encoding='utf-8') as f:
    f.write(text)
print('Cockpit Unification update applied successfully.')
