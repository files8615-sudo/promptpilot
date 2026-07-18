import { API_BASE_URL } from "../config";

export async function enqueueAnalyzeJob(payload, authHeaders = {}, idempotencyKey = "") {
  const response = await fetch(`${API_BASE_URL}/api/v2/jobs/analyze`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...authHeaders,
      ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const text = await response.text();
    throw new Error(`enqueue failed (${response.status}): ${text || "Unknown error"}`);
  }

  return response.json();
}

export async function getAnalyzeJobStatus(jobId, authHeaders = {}) {
  const response = await fetch(`${API_BASE_URL}/api/v2/jobs/${jobId}`, {
    method: "GET",
    headers: {
      ...authHeaders,
    },
  });

  if (!response.ok) {
    const text = await response.text();
    throw new Error(`status fetch failed (${response.status}): ${text || "Unknown error"}`);
  }

  return response.json();
}
