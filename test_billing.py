import urllib.request
import urllib.error

req = urllib.request.Request('http://localhost:8000/api/billing/plans')
req.add_header('Authorization', 'Bearer dummy_token')
try:
    resp = urllib.request.urlopen(req)
    print("SUCCESS", resp.status)
    print(resp.headers)
    print(resp.read().decode())
except urllib.error.HTTPError as e:
    print("ERROR", e.code, e.reason)
    print(e.headers)
    print(e.read().decode())
except Exception as e:
    print("FAILED", e)
