import sys
path = r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

start_idx = text.find('// --- COMPLIANCE SIMULATION ---')
end_idx = text.find('function tickSupervision() {')

if start_idx != -1 and end_idx != -1:
    block = text[start_idx:end_idx]
    
    # RenderHeatmap replacement
    start_hm = block.find('grid.innerHTML = compState.controls.map(c =>')
    end_hm = block.find(".join('');", start_hm) + len(".join('');")
    if start_hm != -1 and end_hm != -1:
        new_hm = "grid.innerHTML = compState.controls.map(c => '\\n' + '<div class=\"heatmap-cell ' + c.state + '\" title=\"' + c.id + ' ' + c.name + '\">' + c.id + '<br/>' + c.name + '</div>' + '\\n').join('');"
        block = block[:start_hm] + new_hm + block[end_hm:]
        
    # AppendCryptoLedger replacement
    start_lg = block.find('block.innerHTML = `')
    end_lg = block.find('`;', start_lg) + 2
    if start_lg != -1 and end_lg != -1:
        new_lg = "block.innerHTML = '\\n' + '      <div class=\"ledger-hash\">' + hash + '</div>\\n' + '      <div style=\"margin-bottom: 4px\"><span class=\"ledger-sig\">[SIG_OK]</span> ' + ts + '</div>\\n' + '      <div style=\"color: #fff\"><strong>' + action + '</strong>: ' + details + '</div>\\n';"
        block = block[:start_lg] + new_lg + block[end_lg:]
        
    # TickCompliance alert replace
    alert_str = r"`Automated scan detected failure in \${victim.id} (\${victim.name}).`"
    alert_str2 = r"`Automated scan detected failure in \\${victim.id} (\\${victim.name}).`"
    alert_rep = "'Automated scan detected failure in ' + victim.id + ' (' + victim.name + ').'"
    block = block.replace(alert_str, alert_rep).replace(alert_str2, alert_rep)

    text = text[:start_idx] + block + text[end_idx:]
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    print('Replaced ALL backticks reliably.')
else:
    print('Block not found')
