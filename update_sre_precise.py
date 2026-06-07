import sys

path = r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

# 1. Update CSS
css_insert = '''
    /* SRE OPS */
    .blast-grid {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 6px;
      margin-top: 8px;
    }
    .region-card {
      background: var(--surface-raised);
      border: 1px solid var(--border-default);
      border-radius: var(--radius-sm);
      padding: 8px;
      text-align: center;
      position: relative;
      overflow: hidden;
      transition: all 0.5s ease;
    }
    .region-card.healthy { border-color: rgba(0,200,83,0.3); }
    .region-card.degraded { border-color: rgba(255,171,0,0.5); background: rgba(255,171,0,0.1); }
    .region-card.outage { border-color: rgba(255,82,82,0.8); background: rgba(255,82,82,0.15); animation: pulse-error 2s infinite; }
    .region-title { font-size: 10px; font-weight: 600; margin-bottom: 4px; color: var(--text-normal); }
    .region-status { font-size: 9px; color: var(--text-muted); font-family: var(--font-mono); }
    
    .timeline-scrubber {
      width: 100%;
      height: 4px;
      background: var(--surface-raised);
      border-radius: 2px;
      margin: 16px 0;
      position: relative;
    }
    .timeline-progress {
      height: 100%;
      background: var(--observe-color);
      width: 0%;
      transition: width 0.5s linear;
    }
    .timeline-marker {
      position: absolute;
      top: -4px;
      width: 12px; height: 12px;
      border-radius: 50%;
      background: var(--surface-raised);
      border: 2px solid var(--observe-color);
      transform: translateX(-50%);
    }
    .mitigation-btn {
      flex: 1;
      padding: 6px;
      font-size: 10px;
    }
'''
if '/* SRE OPS */' not in text:
    style_end = text.find('</style>')
    text = text[:style_end] + css_insert + text[style_end:]

# 2. Replace Observe Panel HTML
start_html = text.find('<!-- ────────── OBSERVE PANEL ────────── -->')
end_html = text.find('<!-- ────────── GOVERN PANEL ────────── -->')

new_html = '''<!-- ────────── OBSERVE PANEL ────────── -->
    <section class="panel active" id="panel-observe" role="tabpanel" aria-labelledby="obs-title">

      <div class="panel-header">
        <span class="panel-icon" aria-hidden="true">📡</span>
        <span class="panel-title" id="obs-title" style="color:var(--observe-color)">Reliability Ops</span>
        <span class="panel-badge tag ok" id="sreModeStatus">MODE: NORMAL</span>
      </div>

      <!-- SRE Telemetry -->
      <div class="section">
        <div class="telemetry-grid">
          <div class="kpi-card">
            <div class="kpi-label">SLO Burn Rate</div>
            <div class="kpi-value ok" id="sreBurnRate">1.0x</div>
            <div class="kpi-sub">72h budget remaining</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Retry Storms</div>
            <div class="kpi-value info" id="sreRetries">0/s</div>
            <div class="kpi-sub">p99 backoff: 2s</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Queue Congestion</div>
            <div class="kpi-value warn" id="sreQueue">Normal</div>
            <div class="health-bar"><div class="health-fill warn" id="sreQueueBar" style="width:15%"></div></div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Autoscaling</div>
            <div class="kpi-value purple" id="sreReplicas">12</div>
            <div class="kpi-sub">active replicas</div>
          </div>
        </div>
      </div>

      <!-- Blast Radius & Regional Map -->
      <div class="section">
        <div class="section-title">
          Regional Health & Blast Radius
          <div style="flex:1"></div>
          <span class="tag info">GLOBAL</span>
        </div>
        <div class="blast-grid" id="regionMap">
          <!-- Filled by JS -->
        </div>
      </div>

      <!-- Active Incidents & Timeline Playback -->
      <div class="section">
        <div class="section-title">Incident Timeline Playback</div>
        
        <div class="incident-card" style="margin-bottom: 8px;">
          <div class="incident-header">
            <span class="incident-sev sev1" id="incSev">[SEV1]</span>
            <span class="incident-title" id="incTitle">Cascading Failure in US-East</span>
          </div>
          <div class="incident-desc" id="incDesc">Event replay in progress. Monitoring failover.</div>
        </div>

        <div class="timeline-scrubber">
          <div class="timeline-progress" id="incProgress"></div>
          <div class="timeline-marker" style="left: 0%" title="Incident Start"></div>
          <div class="timeline-marker" style="left: 33%" title="Chaos Injected"></div>
          <div class="timeline-marker" style="left: 66%" title="Failover Triggered"></div>
          <div class="timeline-marker" style="left: 100%" title="Recovered"></div>
        </div>

        <div class="btn-row" style="margin-top: 12px;">
          <button class="btn btn-ghost mitigation-btn" onclick="triggerChaos()" style="color:var(--status-warn)">🌪 Inject Chaos</button>
          <button class="btn btn-ghost mitigation-btn" onclick="forceFailover()" style="color:var(--observe-color)">🔄 Force Failover</button>
          <button class="btn btn-ghost mitigation-btn" onclick="shedLoad()" style="color:var(--status-error)">🛑 Shed Load</button>
        </div>
      </div>

      <!-- Live SRE Log -->
      <div class="section">
        <div class="section-title">Operational Command Stream</div>
        <div class="routing-stream" id="sreLogStream" role="log" aria-live="polite" style="height: 120px;">
          <!-- Populated by JS -->
        </div>
      </div>

    </section>

    '''
text = text[:start_html] + new_html + text[end_html:]

# 3. Inject JS simulation loop
js_insert = '''
  // --- SRE SIMULATION ---
  const sreState = {
    mode: 'NORMAL',
    burnRate: 1.0,
    retries: 0,
    queueDepth: 15,
    replicas: 12,
    regions: [
      { id: 'us-east', name: 'US East (N. Virginia)', status: 'healthy', traffic: 45 },
      { id: 'eu-west', name: 'EU West (Ireland)', status: 'healthy', traffic: 35 },
      { id: 'ap-south', name: 'AP South (Mumbai)', status: 'healthy', traffic: 20 }
    ],
    playbackStep: 0,
    isChaos: false
  };

  function renderRegions() {
    const grid = document.getElementById('regionMap');
    if (!grid) return;
    grid.innerHTML = sreState.regions.map(r => 
      '<div class="region-card ' + r.status + '">' +
      '<div class="region-title">' + r.name + '</div>' +
      '<div class="region-status">' + r.status.toUpperCase() + ' · ' + r.traffic + '% Load</div>' +
      '</div>'
    ).join('');
  }

  function appendSreLog(msg, type = 'info') {
    const stream = document.getElementById('sreLogStream');
    if (!stream) return;
    const item = document.createElement('div');
    item.className = 'stream-item ' + type;
    const ts = new Date().toISOString().split('T')[1].slice(0, 12);
    item.innerHTML = '<span style="opacity:0.6;margin-right:8px">[' + ts + ']</span>' + msg;
    stream.prepend(item);
    if (stream.children.length > 20) {
      stream.removeChild(stream.lastChild);
    }
  }

  function triggerChaos() {
    if (sreState.isChaos) return;
    sreState.isChaos = true;
    sreState.mode = 'CHAOS_TEST_ACTIVE';
    sreState.playbackStep = 0;
    
    document.getElementById('sreModeStatus').innerText = 'MODE: CHAOS';
    document.getElementById('sreModeStatus').className = 'panel-badge tag warn';
    document.getElementById('incTitle').innerText = 'Simulated Regional Outage';
    document.getElementById('incDesc').innerText = 'Injecting latency and packet loss into us-east...';
    
    appendSreLog('CHAOS: Injecting network partition in us-east.', 'warn');
  }

  function forceFailover() {
    if (!sreState.isChaos) return;
    sreState.playbackStep = 66;
    appendSreLog('OPERATOR: Force failover triggered. Draining us-east.', 'ok');
  }

  function shedLoad() {
    sreState.queueDepth = Math.max(0, sreState.queueDepth - 40);
    sreState.burnRate = 1.0;
    appendSreLog('OPERATOR: Load shedding enabled. Rejecting 15% of low-priority traffic.', 'error');
  }

  function tickSimulation() {
    // Basic jitter
    sreState.retries = Math.max(0, sreState.retries + Math.floor(Math.random() * 5 - 2));
    
    if (sreState.isChaos) {
      sreState.playbackStep += 5;
      
      if (sreState.playbackStep >= 33 && sreState.playbackStep < 66) {
        // Degraded phase
        sreState.regions[0].status = 'outage';
        sreState.regions[0].traffic = Math.max(0, sreState.regions[0].traffic - 5);
        sreState.queueDepth = Math.min(100, sreState.queueDepth + 10);
        sreState.burnRate = 45.2; // SLO bleeding rapidly
        
        if (Math.random() > 0.5) appendSreLog('ALERT: p99 latency in us-east breached 4000ms threshold.', 'error');
      } else if (sreState.playbackStep >= 66 && sreState.playbackStep < 100) {
        // Failover phase
        sreState.regions[0].status = 'degraded';
        sreState.regions[1].traffic += 2; // Shift traffic to EU
        sreState.regions[2].traffic += 2; // Shift traffic to AP
        sreState.queueDepth = Math.max(20, sreState.queueDepth - 5);
        sreState.burnRate = 12.5;
        sreState.replicas += 4; // Autoscaling
        
        if (Math.random() > 0.7) appendSreLog('SYSTEM: Autoscaling eu-west up to ' + sreState.replicas + ' replicas to absorb traffic.', 'info');
      } else if (sreState.playbackStep >= 100) {
        // Recovered
        sreState.isChaos = false;
        sreState.mode = 'NORMAL';
        sreState.regions[0].status = 'healthy';
        sreState.regions[1].traffic = 35;
        sreState.regions[2].traffic = 20;
        sreState.regions[0].traffic = 45;
        sreState.burnRate = 1.0;
        sreState.queueDepth = 15;
        
        document.getElementById('sreModeStatus').innerText = 'MODE: NORMAL';
        document.getElementById('sreModeStatus').className = 'panel-badge tag ok';
        document.getElementById('incDesc').innerText = 'Chaos test completed successfully. System recovered.';
        appendSreLog('CHAOS: Test concluded. Baseline restored.', 'ok');
      }
      
      const prog = document.getElementById('incProgress');
      if (prog) prog.style.width = Math.min(100, sreState.playbackStep) + '%';
    } else {
      // Normal jitter
      sreState.queueDepth = Math.max(10, Math.min(30, sreState.queueDepth + Math.floor(Math.random() * 5 - 2)));
      sreState.burnRate = 1.0 + (Math.random() * 0.2);
    }
    
    // Update DOM
    document.getElementById('sreBurnRate').innerText = sreState.burnRate.toFixed(1) + 'x';
    document.getElementById('sreBurnRate').className = 'kpi-value ' + (sreState.burnRate > 5 ? 'error' : 'ok');
    
    document.getElementById('sreRetries').innerText = sreState.retries + '/s';
    
    document.getElementById('sreQueue').innerText = sreState.queueDepth > 80 ? 'Congested' : 'Normal';
    document.getElementById('sreQueue').className = 'kpi-value ' + (sreState.queueDepth > 80 ? 'error' : 'warn');
    document.getElementById('sreQueueBar').style.width = sreState.queueDepth + '%';
    document.getElementById('sreQueueBar').className = 'health-fill ' + (sreState.queueDepth > 80 ? 'error' : 'warn');
    
    document.getElementById('sreReplicas').innerText = sreState.replicas;
    
    renderRegions();
  }

  // Init SRE
  renderRegions();
  appendSreLog('SYSTEM_INIT: Reliability Ops Center online.', 'ok');
'''

# Find the old tickSimulation() block and replace it using brace counting
sim_start = text.find('function tickSimulation() {')
if sim_start != -1:
    brace_count = 0
    in_function = False
    sim_end = -1
    for i in range(sim_start, len(text)):
        if text[i] == '{':
            brace_count += 1
            in_function = True
        elif text[i] == '}':
            brace_count -= 1
            if in_function and brace_count == 0:
                sim_end = i + 1
                break
                
    if sim_end != -1:
        text = text[:sim_start] + js_insert + '\n  ' + text[sim_end:]
    else:
        print('Could not find end of tickSimulation')
else:
    print('Could not find tickSimulation')

with open(path, 'w', encoding='utf-8') as f:
    f.write(text)
print('SRE Ops update applied successfully.')
