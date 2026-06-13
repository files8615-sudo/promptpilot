FROM python:3.11-slim

# Prevent python from writing pyc files and buffering stdout
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Create a non-root user
RUN groupadd -r appuser && useradd -r -g appuser appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source with correct permissions
COPY --chown=appuser:appuser . .

USER appuser

# Workers = (2 × vCPU) + 1 = 9 for a 4-core pod (20 pods = 180 total Uvicorn workers).
# --max-requests-jitter staggers worker recycling to prevent 12 simultaneous restarts.
# --graceful-timeout lets in-flight requests complete before the worker exits.
CMD ["gunicorn", "api:app", \
  "--workers", "9", \
  "--worker-class", "uvicorn.workers.UvicornWorker", \
  "--bind", "0.0.0.0:8000", \
  "--timeout", "90", \
  "--graceful-timeout", "30", \
  "--keep-alive", "5", \
  "--backlog", "2048", \
  "--max-requests", "2000", \
  "--max-requests-jitter", "400", \
  "--worker-connections", "1000", \
  "--log-level", "warning", \
  "--access-logfile", "-"]