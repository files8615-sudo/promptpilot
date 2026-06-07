import sys
path = r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

# 1. Update CSS
css_insert = '''
    /* COMPLIANCE OPS */
    .heatmap-grid {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 4px;
      margin-top: 8px;
    }
    .heatmap-cell {
      background: var(--surface-raised);
      border-radius: var(--radius-sm);
      padding: 6px;
      text-align: center;
      font-size: 9px;
      font-weight: 600;
      color: var(--text-muted);
      border: 1px solid transparent;
      transition: all 0.3s ease;
    }
    .heatmap-cell.pass { background: rgba(0,200,83,0.1); color: var(--status-ok); border-color: rgba(0,200,83,0.2); }
    .heatmap-cell.warn { background: rgba(255,171,0,0.1); color: var(--status-warn); border-color: rgba(255,171,0,0.2); }
    .heatmap-cell.fail { background: rgba(255,82,82,0.1); color: var(--status-error); border-color: rgba(255,82,82,0.2); }
    
    .ledger-block {
      background: #0f111a;
      border-left: 3px solid var(--audit-color);
      padding: 10px;
      margin-bottom: 8px;
      font-family: var(--font-mono);
      font-size: 10px;
      border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
    }
    .ledger-hash { color: var(--text-muted); font-size: 9px; word-break: break-all; margin-bottom:4px; }
    .ledger-sig { color: var(--audit-color); font-weight: bold; }
    
    .pipeline-track {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-top: 8px;
    }
    .pipe-node {
      width: 20px; height: 20px;
      border-radius: 50%;
      background: var(--surface-raised);
      display: flex; align-items: center; justify-content: center;
      font-size: 10px;
      border: 1px solid var(--border-default);
    }
    .pipe-node.active { background: var(--audit-color); color: #000; border-color: var(--audit-color); box-shadow: 0 0 8px var(--audit-color); }
    .pipe-line {
      flex: 1; height: 2px;
      background: var(--border-default);
    }
    .pipe-line.active { background: var(--audit-color); }
    
    .workflow-item { margin-bottom: 12px; }
    .workflow-header { display: flex; justify-content: space-between; font-size: 11px; margin-bottom: 4px; }
    .workflow-bar { height: 4px; background: var(--surface-raised); border-radius: 2px; overflow: hidden; }
    .workflow-fill { height: 100%; background: var(--audit-color); transition: width 1s ease; }
'''
if '/* COMPLIANCE OPS */' not in text:
    style_end = text.find('</style>')
    text = text[:style_end] + css_insert + text[style_end:]

# 2. Replace Audit Panel HTML
start_html = text.find('<!-- ────────── AUDIT PANEL ────────── -->')
end_html = text.find('<!-- ────────── SUPERVISE PANEL ────────── -->')

new_html = '''<!-- ────────── AUDIT PANEL ────────── -->
    <section class="panel" id="panel-audit" role="tabpanel" aria-labelledby="aud-title">

      <div class="panel-header">
        <span class="panel-icon" aria-hidden="true">📋</span>
        <span class="panel-title" id="aud-title" style="color:var(--audit-color)">Compliance Ops</span>
        <span class="panel-badge tag orange">ISO 27001 / SOC 2</span>
      </div>

      <!-- Governance Telemetry -->
      <div class="section">
        <div class="section-title">Governance Telemetry</div>
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label">Audit Readiness</div>
            <div class="kpi-value ok" id="compReadiness">98%</div>
            <div class="kpi-sub">ISO 27001</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Open Gaps</div>
            <div class="kpi-value warn" id="compGaps">2</div>
            <div class="kpi-sub">Action Required</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Evidence</div>
            <div class="kpi-value info" id="compEvidence">100%</div>
            <div class="kpi-sub">Freshness</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">DPIA Lifecycle</div>
            <div class="kpi-value purple" id="compDpia">4</div>
            <div class="kpi-sub">Pending Review</div>
          </div>
        </div>
      </div>

      <!-- Control Framework Heatmaps -->
      <div class="section">
        <div class="section-title">
          Control Degradation Heatmaps
          <div style="flex:1"></div>
          <span class="tag ok" id="soc2Status">SOC2 READY</span>
        </div>
        <div class="heatmap-grid" id="heatmapGrid">
          <!-- Filled by JS -->
        </div>
      </div>

      <!-- Workflows & Pipelines -->
      <div class="section">
        <div class="section-title">Evidence & Policy Pipelines</div>
        
        <div class="workflow-item">
          <div class="workflow-header">
            <span>Access Review Campaign (Q3)</span>
            <span id="accessCampaignPct">85%</span>
          </div>
          <div class="workflow-bar"><div class="workflow-fill" id="accessCampaignBar" style="width: 85%"></div></div>
        </div>
        
        <div class="workflow-item">
          <div class="workflow-header">
            <span>Policy Attestation (AUP)</span>
            <span id="policyAttPct">92%</span>
          </div>
          <div class="workflow-bar"><div class="workflow-fill" id="policyAttBar" style="width: 92%; background: var(--status-ok)"></div></div>
        </div>

        <div style="font-size: 11px; margin-bottom: 4px; margin-top: 12px;">AWS Config Evidence Pipeline</div>
        <div class="pipeline-track" id="awsPipeline">
          <div class="pipe-node active">✓</div>
          <div class="pipe-line active"></div>
          <div class="pipe-node active">✓</div>
          <div class="pipe-line"></div>
          <div class="pipe-node">↻</div>
          <div class="pipe-line"></div>
          <div class="pipe-node">○</div>
        </div>
      </div>

      <!-- Risk Register & Incidents -->
      <div class="section">
        <div class="section-title">Control Alerts & Risk Register</div>
        
        <div id="complianceAlertsQueue">
          <div class="incident-card sev2">
            <div class="incident-header">
              <span class="incident-sev sev2">[DEGRADED]</span>
              <span class="incident-title">CC5.2 — Missing MFA on Jump Host</span>
            </div>
            <div class="incident-desc">Discovered by continuous scanning. Remediation SLA: 4 hours.</div>
            <div class="incident-footer">
              <span class="tag warn">OPEN</span>
              <button class="btn btn-ghost btn-sm" onclick="acknowledgeCompAlert()">Acknowledge</button>
            </div>
          </div>
        </div>
      </div>

      <!-- Cryptographic Ledger -->
      <div class="section">
        <div class="section-title">
          Cryptographic Ledger
          <div style="flex:1"></div>
          <span class="tag ok">IMMUTABLE</span>
        </div>
        <div id="cryptoLedger" style="max-height: 250px; overflow-y: auto;">
          <!-- Filled by JS -->
        </div>
      </div>

    </section>

    '''
text = text[:start_html] + new_html + text[end_html:]

# 3. Inject JS simulation loop
js_insert = '''
  // --- COMPLIANCE SIMULATION ---
  const compState = {
    readiness: 98,
    gaps: 2,
    evidenceFresh: 100,
    dpiaPending: 4,
    accessPct: 85,
    controls: [
      { id: 'A.5', name: 'Pol', state: 'pass' },
      { id: 'A.6', name: 'Org', state: 'pass' },
      { id: 'A.7', name: 'HR', state: 'pass' },
      { id: 'A.8', name: 'Asset', state: 'pass' },
      { id: 'A.9', name: 'Access', state: 'warn' },
      { id: 'A.10', name: 'Crypto', state: 'pass' },
      { id: 'A.11', name: 'Phys', state: 'pass' },
      { id: 'A.12', name: 'Ops', state: 'pass' },
      { id: 'A.13', name: 'Comm', state: 'pass' },
      { id: 'A.14', name: 'Dev', state: 'pass' },
      { id: 'A.15', name: 'Supp', state: 'pass' },
      { id: 'A.16', name: 'Inc', state: 'warn' }
    ],
    ledgerCount: 0
  };

  function renderHeatmap() {
    const grid = document.getElementById('heatmapGrid');
    if (!grid) return;
    grid.innerHTML = compState.controls.map(c => 
      `<div class="heatmap-cell ${c.state}" title="${c.id} ${c.name}">${c.id}<br/>${c.name}</div>`
    ).join('');
  }

  function appendCryptoLedger(action, details) {
    const ledger = document.getElementById('cryptoLedger');
    if (!ledger) return;
    compState.ledgerCount++;
    const hash = '0x' + Array.from({length: 64}, () => Math.floor(Math.random()*16).toString(16)).join('');
    const ts = new Date().toISOString();
    
    const block = document.createElement('div');
    block.className = 'ledger-block';
    block.innerHTML = `
      <div class="ledger-hash">${hash}</div>
      <div style="margin-bottom: 4px"><span class="ledger-sig">[SIG_OK]</span> ${ts}</div>
      <div style="color: #fff"><strong>${action}</strong>: ${details}</div>
    `;
    ledger.prepend(block);
    if (ledger.children.length > 5) {
      ledger.removeChild(ledger.lastChild);
    }
  }

  function acknowledgeCompAlert() {
    const q = document.getElementById('complianceAlertsQueue');
    if(q) q.innerHTML = '<div style="color:var(--status-ok); font-size:11px; padding:10px; text-align:center;">All control degradations acknowledged.</div>';
    compState.gaps = Math.max(0, compState.gaps - 1);
    compState.readiness = Math.min(100, compState.readiness + 1);
    updateCompKPIs();
    
    const degraded = compState.controls.find(c => c.state !== 'pass');
    if (degraded) {
      degraded.state = 'pass';
      renderHeatmap();
    }
    
    appendCryptoLedger('ATTESTATION', 'Operator acknowledged CC5.2 degradation and commenced remediation.');
  }

  function updateCompKPIs() {
    const r = document.getElementById('compReadiness');
    if (r) { r.innerText = compState.readiness + '%'; r.className = 'kpi-value ' + (compState.readiness < 95 ? 'warn' : 'ok'); }
    const g = document.getElementById('compGaps');
    if (g) { g.innerText = compState.gaps; g.className = 'kpi-value ' + (compState.gaps > 0 ? 'warn' : 'ok'); }
    const dp = document.getElementById('compDpia');
    if (dp) dp.innerText = compState.dpiaPending;
  }

  function tickCompliance() {
    // 1. Advance Access Review Campaign
    if (compState.accessPct < 100) {
      compState.accessPct += (Math.random() * 2);
      if (compState.accessPct > 100) compState.accessPct = 100;
      const bar = document.getElementById('accessCampaignBar');
      const text = document.getElementById('accessCampaignPct');
      if (bar) bar.style.width = compState.accessPct + '%';
      if (text) text.innerText = Math.floor(compState.accessPct) + '%';
      
      if (compState.accessPct >= 100) {
        if (bar) bar.style.background = 'var(--status-ok)';
        appendCryptoLedger('ACCESS_CAMPAIGN', 'Q3 Access Review Campaign completed and locked.');
      }
    }

    // 2. Random Control Degradation
    if (Math.random() > 0.95 && compState.gaps < 4) {
      const healthy = compState.controls.filter(c => c.state === 'pass');
      if (healthy.length > 0) {
        const victim = healthy[Math.floor(Math.random() * healthy.length)];
        victim.state = 'fail';
        compState.gaps++;
        compState.readiness -= 2;
        renderHeatmap();
        updateCompKPIs();
        appendCryptoLedger('DEGRADATION_DETECTED', `Automated scan detected failure in ${victim.id} (${victim.name}).`);
      }
    }

    // 3. Evidence Pipeline Animation
    const pipe = document.getElementById('awsPipeline');
    if (pipe && Math.random() > 0.7) {
      const nodes = pipe.querySelectorAll('.pipe-node');
      const lines = pipe.querySelectorAll('.pipe-line');
      let advanced = false;
      for (let i=0; i<lines.length; i++) {
        if (!lines[i].classList.contains('active')) {
          lines[i].classList.add('active');
          nodes[i+1].classList.add('active');
          nodes[i+1].innerText = '✓';
          advanced = true;
          break;
        }
      }
      if (!advanced) {
        // Reset pipeline
        lines.forEach(l => l.classList.remove('active'));
        nodes.forEach((n, i) => { 
          if(i>0) { n.classList.remove('active'); n.innerText = i === nodes.length-1 ? '○' : '↻'; }
        });
        appendCryptoLedger('EVIDENCE_COLLECTED', 'AWS Config snapshot successfully verified and archived.');
      }
    }
  }

  // Init Compliance
  renderHeatmap();
  appendCryptoLedger('SYSTEM_INIT', 'Enterprise Compliance Operations Runtime initialized.');
  setInterval(tickCompliance, 3500);
'''
if '// --- COMPLIANCE SIMULATION ---' not in text:
    js_target = 'function tickSupervision() {'
    js_idx = text.find(js_target)
    text = text[:js_idx] + js_insert + '\n  ' + text[js_idx:]

with open(path, 'w', encoding='utf-8') as f:
    f.write(text)
print('Compliance Ops update applied successfully.')
