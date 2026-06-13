import urllib.request
import json
import sys

# Ensure stdout uses utf-8
sys.stdout.reconfigure(encoding='utf-8')

token = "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"
repo = "omkarkhutwad/agent-prompt-saas"
run_id = 27467394163

class StripAuthRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        new_req.remove_header('Authorization')
        return new_req

opener = urllib.request.build_opener(StripAuthRedirectHandler)
urllib.request.install_opener(opener)

def get_json(url):
    req = urllib.request.Request(url)
    req.add_header('Authorization', f'token {token}')
    req.add_header('Accept', 'application/vnd.github.v3+json')
    req.add_header('User-Agent', 'Python-Urllib')
    try:
        with urllib.request.urlopen(req) as response:
            return json.loads(response.read().decode('utf-8'))
    except Exception as e:
        print(f"Error fetching {url}: {e}")
        return None

def fetch_job_logs(job_id):
    url = f"https://api.github.com/repos/{repo}/actions/jobs/{job_id}/logs"
    req = urllib.request.Request(url)
    req.add_header('Authorization', f'token {token}')
    req.add_header('User-Agent', 'Python-Urllib')
    try:
        with urllib.request.urlopen(req) as response:
            return response.read().decode('utf-8', errors='ignore')
    except Exception as e:
        return f"Error fetching logs: {e}"

def main():
    jobs_data = get_json(f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs")
    if not jobs_data or 'jobs' not in jobs_data:
        print("No jobs data found")
        return
        
    for job in jobs_data['jobs']:
        name = job.get('name')
        job_id = job.get('id')
        if name.lower() == "extension":
            print(f"Fetching logs for job: {name} ({job_id})")
            logs = fetch_job_logs(job_id)
            lines = logs.splitlines()
            print(f"Total lines: {len(lines)}")
            # Print the last 150 lines
            start = max(0, len(lines) - 150)
            for j in range(start, len(lines)):
                print(f"{j}: {lines[j]}")

if __name__ == '__main__':
    main()
