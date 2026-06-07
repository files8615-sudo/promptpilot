import urllib.request
import urllib.error

req = urllib.request.Request('http://localhost:8000/api/billing/plans')
try:
    resp = urllib.request.urlopen(req)
    print("SUCCESS", resp.status)
    print(resp.read().decode())
except urllib.error.HTTPError as e:
    print(f"ERROR {e.status} {e.reason}")
    print(e.read().decode())
