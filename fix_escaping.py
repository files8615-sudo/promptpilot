import sys
path = r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

start_idx = text.find('// --- COMPLIANCE SIMULATION ---')
end_idx = text.find('function tickSupervision() {')

if start_idx != -1 and end_idx != -1:
    block = text[start_idx:end_idx]
    block = block.replace('${', '\\\\${') # Double escape for JS interpolation inside TS template string
    text = text[:start_idx] + block + text[end_idx:]
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    print('Escaped variables in template literal.')
else:
    print('Block not found')
