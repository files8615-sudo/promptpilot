import sys
path = r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

start_idx = text.find('// --- COMPLIANCE SIMULATION ---')
end_idx = text.find('function tickSupervision() {')

if start_idx != -1 and end_idx != -1:
    block = text[start_idx:end_idx]
    
    # Fix renderHeatmap
    block = block.replace('`\\<div class="heatmap-cell \\${c.state}" title="\\${c.id} \\${c.name}">\\${c.id}<br/>\\${c.name}\\</div>`',
                          "'<div class=\"heatmap-cell ' + c.state + '\" title=\"' + c.id + ' ' + c.name + '\">' + c.id + '<br/>' + c.name + '</div>'")
    # Some older versions could be there:
    block = block.replace('`\\<div class="heatmap-cell ${c.state}" title="${c.id} ${c.name}">${c.id}<br/>${c.name}\\</div>`',
                          "'<div class=\"heatmap-cell ' + c.state + '\" title=\"' + c.id + ' ' + c.name + '\">' + c.id + '<br/>' + c.name + '</div>'")

    # Fallback regex if replace doesn't match perfectly
    import re
    block = re.sub(r'`<div class="heatmap-cell .*?</div>`', r"'<div class=\"heatmap-cell ' + c.state + '\" title=\"' + c.id + ' ' + c.name + '\">' + c.id + '<br/>' + c.name + '</div>'", block)

    # Fix appendCryptoLedger innerHTML
    ledger_str = "'<div class=\"ledger-hash\">' + hash + '</div>' + '<div style=\"margin-bottom: 4px\"><span class=\"ledger-sig\">[SIG_OK]</span> ' + ts + '</div>' + '<div style=\"color: #fff\"><strong>' + action + '</strong>: ' + details + '</div>'"
    block = re.sub(r'`\s*<div class="ledger-hash">.*?</div>`', ledger_str, block, flags=re.DOTALL)

    # Fix DEGRADATION_DETECTED
    block = re.sub(r'`Automated scan detected failure in .*?\.`', r"'Automated scan detected failure in ' + victim.id + ' (' + victim.name + ').'", block)

    # Put it back
    text = text[:start_idx] + block + text[end_idx:]
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    print('Replaced backticks with normal strings.')
else:
    print('Block not found')
