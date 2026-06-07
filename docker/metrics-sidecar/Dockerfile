FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY . /app
ENV METRICS_SIDECAR_PORT=9101
ENV METRICS_SIDECAR_POLL_INTERVAL=5
CMD ["python", "-u", "scripts/run_metrics_sidecar.py"]
