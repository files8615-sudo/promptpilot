import urllib.request
import json
import sys

# Ensure stdout uses utf-8
sys.stdout.reconfigure(encoding='utf-8')

token = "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"
repo = "omkarkhutwad/agent-prompt-saas"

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

def analyze_all_failures():
    runs_data = get_json(f"https://api.github.com/repos/{repo}/actions/runs?per_page=12")
    if not runs_data or 'workflow_runs' not in runs_data:
        print("No runs found.")
        return

    runs = runs_data['workflow_runs']
    failures_summary = []

    for run in runs:
        conclusion = run.get('conclusion')
        run_number = run.get('run_number')
        run_id = run.get('id')
        name = run.get('name')
        
        # We want to check all failed runs from the last push
        if conclusion in ('failure', 'startup_failure'):
            jobs_data = get_json(f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs")
            if not jobs_data or 'jobs' not in jobs_data:
                continue
            
            run_summary = {
                'run_number': run_number,
                'run_id': run_id,
                'name': name,
                'conclusion': conclusion,
                'failed_jobs': []
            }
            
            for job in jobs_data['jobs']:
                job_name = job.get('name')
                job_conclusion = job.get('conclusion')
                job_id = job.get('id')
                
                if job_conclusion == 'failure':
                    # Find failed step
                    failed_step = None
                    for step in job.get('steps', []):
                        if step.get('conclusion') == 'failure':
                            failed_step = step.get('name')
                            break
                    
                    logs = fetch_job_logs(job_id)
                    log_lines = [line for line in logs.splitlines() if line.strip()]
                    
                    # Look for error or exit code messages
                    error_lines = []
                    # Scan backwards or collect all errors
                    for line in log_lines:
                        ll = line.lower()
                        if "error" in ll or "failed" in ll or "exception" in ll or "exit code" in ll or "assertionerror" in ll:
                            if "erroraction" not in ll and "ignore-not-found" not in ll and "npm warn" not in ll:
                                error_lines.append(line)
                    
                    # Last 15 lines of log
                    last_lines = log_lines[-15:] if len(log_lines) >= 15 else log_lines
                    
                    run_summary['failed_jobs'].append({
                        'job_name': job_name,
                        'failed_step': failed_step,
                        'error_lines': error_lines[-10:],
                        'last_lines': last_lines
                    })
            
            failures_summary.append(run_summary)

    # Output to a file
    out_path = r"C:\Users\omkar\OneDrive\Desktop\Agent_Promte\scratch\github_errors_summary.txt"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("GITHUB WORKFLOW FAILURES SUMMARY\n")
        f.write("================================\n\n")
        for r in failures_summary:
            f.write(f"Run #{r['run_number']}: {r['name']} (ID: {r['run_id']})\n")
            f.write(f"Conclusion: {r['conclusion']}\n")
            f.write("-" * 40 + "\n")
            for job in r['failed_jobs']:
                f.write(f"  ❌ Job: {job['job_name']}\n")
                f.write(f"     Failed Step: {job['failed_step']}\n")
                f.write(f"     Last log lines:\n")
                for line in job['last_lines']:
                    f.write(f"       {line}\n")
                if job['error_lines']:
                    f.write(f"     Key error matches:\n")
                    for line in job['error_lines']:
                        f.write(f"       {line}\n")
                f.write("\n")
            f.write("=" * 80 + "\n\n")
            
    print(f"Analysis written to {out_path}")

if __name__ == '__main__':
    analyze_all_failures()
