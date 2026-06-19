import logging
import uuid
from dotenv import load_dotenv
load_dotenv()

from flask import Flask, request, jsonify, Response
from model_gateway import generate_response
from flask_cors import CORS

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True)

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


import time
import json

JOBS = {}


@app.route('/test/generate', methods=['POST'])
def test_generate():
    payload = request.get_json(silent=True)
    if not payload or 'prompt' not in payload or not isinstance(payload['prompt'], str):
        return jsonify({"success": False, "provider": "none", "error": "invalid request, 'prompt' required"}), 400

    resp = generate_response(payload['prompt'])
    status = 200 if resp.get('success') else 502
    return jsonify(resp), status


@app.route('/v2/jobs/analyze', methods=['POST'])
def analyze_job():
    """Adapter endpoint for frontend compatibility.
    Converts frontend request format to model gateway format and back."""
    payload = request.get_json(silent=True)
    if not payload or 'raw_prompt' not in payload:
        return jsonify({"success": False, "error": "invalid request, 'raw_prompt' required"}), 400
    
    # Extract prompt from frontend format
    prompt = payload.get('raw_prompt', '')
    
    # Call model gateway
    resp = generate_response(prompt)
    
    # Convert to frontend job format
    job_id = str(uuid.uuid4())
    job_data = {
        "job_id": job_id,
        "status": "completed",
        "result": {
            "success": resp.get('success'),
            "output": resp.get('output'),
            "provider": resp.get('provider'),
            "latency_ms": resp.get('latency_ms'),
            "raw_prompt": prompt,
            "analysis": {
                "task_type": "optimization",
                "domain": "general",
                "tone": "professional"
            },
            "best_prompt": resp.get('output')
        }
    }
    JOBS[job_id] = job_data
    return jsonify(job_data), 200 if resp.get('success') else 502


@app.route('/v2/jobs/<job_id>', methods=['GET'])
def get_job_status(job_id):
    """Return job status (stub for frontend compatibility)."""
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "not found"}), 404
    return jsonify(job), 200


@app.route('/v2/jobs/<job_id>/events', methods=['GET'])
def job_events(job_id):
    """Stream events for a job."""
    job = JOBS.get(job_id)
    if not job:
        return "Not Found", 404

    def generate():
        # 1. Analysis event
        yield f"event: analysis\ndata: {json.dumps({'analysis': job['result']['analysis']})}\n\n"
        time.sleep(0.1)

        # 2. Chunks (simulate streaming)
        output = job['result'].get('output', '')
        words = output.split()
        for i, word in enumerate(words):
            chunk = word + (" " if i < len(words) - 1 else "")
            yield f"event: chunk\ndata: {json.dumps({'delta': chunk})}\n\n"
            time.sleep(0.01)

        # 3. Done event
        yield f"event: done\ndata: {json.dumps(job['result'])}\n\n"

    return Response(generate(), mimetype='text/event-stream')


@app.route('/user/subscription', methods=['GET'])
def user_subscription():
    """Mock subscription endpoint — returns a free-tier plan in test mode."""
    return jsonify({
        "plan_code": "free",
        "plan": "free",
        "status": "active",
        "credits_used": 0,
        "credits_limit": 50,
        "messages_used": 0,
        "messages_limit": 50,
    }), 200


@app.route('/user/analyses', methods=['GET'])
def user_analyses():
    """Mock analyses/history endpoint — returns an empty list in test mode."""
    return jsonify([]), 200


@app.route('/v1/keys', methods=['GET'])
def list_keys():
    """Mock BYOK keys endpoint."""
    return jsonify([]), 200


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)

