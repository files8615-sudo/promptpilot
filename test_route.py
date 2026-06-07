from flask import Flask, request, jsonify, Response
from model_gateway import generate_response
import logging

from flask_cors import CORS

app = Flask(__name__)
CORS(
    app,
    resources={r"/*": {"origins": ["http://localhost:5173", "http://127.0.0.1:5173"]}},
    methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Loadtest-Bypass", "X-Idempotency-Key"],
    expose_headers=["Content-Type", "X-Total-Count"],
    supports_credentials=False,
)


@app.before_request
def handle_preflight():
    if request.method != 'OPTIONS':
        return None

    response = Response(status=204)
    origin = request.headers.get('Origin', 'http://localhost:5173')
    response.headers['Access-Control-Allow-Origin'] = origin
    response.headers['Access-Control-Allow-Methods'] = 'GET,POST,PUT,DELETE,OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type,Authorization,X-Loadtest-Bypass,X-Idempotency-Key'
    response.headers['Access-Control-Max-Age'] = '3600'
    response.headers['Vary'] = 'Origin'
    return response


@app.after_request
def add_cors_headers(response):
    origin = request.headers.get('Origin')
    if origin in {'http://localhost:5173', 'http://127.0.0.1:5173'}:
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers['Vary'] = 'Origin'
    response.headers['Access-Control-Allow-Methods'] = 'GET,POST,PUT,DELETE,OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type,Authorization,X-Loadtest-Bypass,X-Idempotency-Key'
    response.headers['Access-Control-Expose-Headers'] = 'Content-Type,X-Total-Count'
    return response

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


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
    import uuid
    payload = request.get_json(silent=True)
    if not payload or 'raw_prompt' not in payload:
        return jsonify({"success": False, "error": "invalid request, 'raw_prompt' required"}), 400
    
    # Extract prompt from frontend format
    prompt = payload.get('raw_prompt', '')
    
    # Call model gateway
    resp = generate_response(prompt)
    
    # Convert to frontend job format
    job_id = str(uuid.uuid4())
    return jsonify({
        "job_id": job_id,
        "status": "completed",
        "result": {
            "success": resp.get('success'),
            "output": resp.get('output'),
            "provider": resp.get('provider'),
            "latency_ms": resp.get('latency_ms'),
            "raw_prompt": prompt,
        }
    }), 200 if resp.get('success') else 502


@app.route('/v2/jobs/<job_id>', methods=['GET'])
def get_job_status(job_id):
    """Return job status (stub for frontend compatibility)."""
    return jsonify({
        "job_id": job_id,
        "status": "completed",
    }), 200


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
