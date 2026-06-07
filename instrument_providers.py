import sys

def instrument_provider(file_path):
    with open(file_path, 'r', encoding='utf-8') as f:
        text = f.read()
    
    if 'import telemetry' not in text:
        text = text.replace('import os\n', 'import os\nimport telemetry\n')
    
    if 'def generate(prompt: str, timeout: float = 8.0) -> dict:' in text:
        target = 'def generate(prompt: str, timeout: float = 8.0) -> dict:\n'
        replacement = target + '''    with telemetry.start_span(f"provider.{PROVIDER_NAME}.invoke", model=_model_name()) as span:
        return _generate_internal(prompt, timeout, span)

def _generate_internal(prompt: str, timeout: float, span) -> dict:\n'''
        text = text.replace(target, replacement)
        
        # Inject OTEL attributes into the return blocks
        text = text.replace('latency_ms = int((time.monotonic() - start) * 1000)',
                            'latency_ms = int((time.monotonic() - start) * 1000)\n        if span:\n            span.set_attribute("provider_latency_ms", latency_ms)\n            span.set_attribute("token_count", len(parts) * 3) # Approximate tokens')
        
        text = text.replace('return {"success": False', 'if span: span.set_attribute("error", True)\n        return {"success": False')
        
    with open(file_path, 'w', encoding='utf-8') as f:
        f.write(text)

instrument_provider(r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\provider_glm.py')
instrument_provider(r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\provider_minimax.py')
print("Instrumented providers with OTEL.")
