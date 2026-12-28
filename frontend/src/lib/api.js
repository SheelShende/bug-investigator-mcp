import { getAccessToken } from "./supabase";

async function authHeaders(extra = {}) {
  const token = await getAccessToken();
  return token ? { ...extra, Authorization: `Bearer ${token}` } : { ...extra };
}


const API_BASE = (import.meta.env.VITE_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

async function requestJson(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, options);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      detail = data.detail || detail;
    } catch {
      // ignore JSON parse errors on error responses
    }
    throw new Error(detail);
  }
  return res.json();
}

export function fetchProjects() {
  return requestJson("/api/projects");
}

export function fetchProjectStatus(projectName) {
  return requestJson(`/api/projects/${encodeURIComponent(projectName)}/status`);
}

export function fetchEnvKeyNames() {
  return requestJson("/api/env-keys");
}

export function createProject(payload) {
  return requestJson("/api/projects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteProject(projectName) {
  return requestJson(`/api/projects/${encodeURIComponent(projectName)}`, {
    method: "DELETE",
  });
}

export function fetchReports() {
  return requestJson("/api/reports");
}

export async function fetchReportContent(filename) {
  const res = await fetch(`${API_BASE}/api/reports/${encodeURIComponent(filename)}`);
  if (!res.ok) {
    throw new Error(`Failed to load report (${res.status})`);
  }
  return res.text();
}

export function clearSession(projectName, sessionId) {
  return requestJson(
    `/api/sessions/${encodeURIComponent(projectName)}/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" }
  );
}

/**
 * Streams Server-Sent Events from POST /api/investigate.
 * Calls onEvent(parsedPayload) for each frame as it arrives.
 */
export async function streamInvestigation({ prompt, project, sessionId, signal, onEvent }) {
  const res = await fetch(`${API_BASE}/api/investigate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prompt,
      project,
      session_id: sessionId || null,
    }),
    signal,
  });

  if (!res.ok || !res.body) {
    let detail = `Investigation request failed (HTTP ${res.status})`;
    try {
      const errData = await res.json();
      detail = errData.detail || detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const flushFrame = (rawFrame) => {
    const lines = rawFrame.split("\n");
    const dataLines = [];
    for (const line of lines) {
      if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (!dataLines.length) return;
    try {
      const payload = JSON.parse(dataLines.join("\n"));
      onEvent(payload);
    } catch {
      // ignore malformed frame
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    const frames = buffer.split("\n\n");
    buffer = frames.pop() || "";

    for (const frame of frames) {
      if (frame.trim()) flushFrame(frame);
    }
  }

  if (buffer.trim()) {
    flushFrame(buffer);
  }
}