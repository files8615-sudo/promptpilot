const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

export async function analyzePrompt(payload, accessToken) {
  const response = await fetch(`${API_BASE_URL}/v1/optimize`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {})
    },
    body: JSON.stringify(payload)
  });

  if (!response.ok) {
    const text = await response.text();
    throw new Error(`Analyze failed (${response.status}): ${text || "Unknown error"}`);
  }

  return response.json();
}

export async function syncOfflineHistory(history, accessToken) {
  const response = await fetch(`${API_BASE_URL}/user/sync-offline-history`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {})
    },
    body: JSON.stringify({ history })
  });
  
  if (!response.ok) {
    console.error("Failed to sync offline history");
  }
}

