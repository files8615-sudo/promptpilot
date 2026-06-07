import httpx
import json

token = 'eyJhbGciOiJFUzI1NiIsImtpZCI6ImU5NmFlYjA4LTQyYmQtNDU4MS1hYmU5LWNhNjk2ZjUwY2ZhNiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJodHRwczovL3RhY3hjbmdwcXdsd25jcXd5amhoLnN1cGFiYXNlLmNvL2F1dGgvdjEiLCJzdWIiOiJjZDY4ZmU5My05ODFlLTQ1MzQtODhkMS02YmQ2ODZiNWI1YTEiLCJhdWQiOiJhdXRoZW50aWNhdGVkIiwiZXhwIjoxNzc2NzAyMjMwLCJpYXQiOjE3NzY2OTg2MzAsImVtYWlsIjoibG9hZHRlc3RAZXhhbXBsZS5jb20iLCJwaG9uZSI6IiIsImFwcF9tZXRhZGF0YSI6eyJwcm92aWRlciI6ImVtYWlsIiwicHJvdmlkZXJzIjpbImVtYWlsIl19LCJ1c2VyX21ldGFkYXRhIjp7ImVtYWlsIjoibG9hZHRlc3RAZXhhbXBsZS5jb20iLCJlbWFpbF92ZXJpZmllZCI6dHJ1ZSwicGhvbmVfdmVyaWZpZWQiOmZhbHNlLCJzdWIiOiJjZDY4ZmU5My05ODFlLTQ1MzQtODhkMS02YmQ2ODZiNWI1YTEifSwicm9sZSI6ImF1dGhlbnRpY2F0ZWQiLCJhYWwiOiJhYWwxIiwiYW1yIjpbeyJtZXRob2QiOiJwYXNzd29yZCIsInRpbWVzdGFtcCI6MTc3NjY5ODYzMH1dLCJzZXNzaW9uX2lkIjoiZWZjZjI3YmUtOTAzMS00NTczLTkzMTctMTkyNWVmYzEyMjNmIiwiaXNfYW5vbnltb3VzIjpmYWxzZX0.s2_83amVCw-eAuO6FOTwTEFOkKBUVfFzMZKiMVjnxBwYD5pxu83w-NNk_hh5l_cnW-SYlZhp6NLgiWZvOXtY_w'
headers = { 'Authorization': f'Bearer {token}' }

try:
    # 1. Verify User Subscription
    res = httpx.get('http://localhost:8000/user/subscription', headers=headers)
    print('--- User Subscription ---')
    print('Status:', res.status_code)
    print(res.text)
    
    # 2. Test Deep Reasoning Mode Analysis
    res2 = httpx.post(
        'http://localhost:8000/analyze-prompt',
        headers=headers,
        json={
            'raw_prompt': 'Explain quantum computing',
            'target_mode': 'pro', # Deep Reasoning
            'enable_optimization': True
        },
        timeout=30.0
    )
    print('\n--- Analysis (Deep Reasoning Mode) ---')
    print('Status:', res2.status_code)
    try:
        data = res2.json()
        print('Task Type:', data.get('analysis', {}).get('task_type'))
        print('Optimized Prompt Length:', len(data.get('best_prompt', '')))
    except:
        print(res2.text)
except Exception as e:
    print('Error:', e)
