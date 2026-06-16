import type {
  AuthLoginResponse,
  GenerationAcceptedResponse,
  JobArtifactsResponse,
  JobStatusResponse,
  TopicRequestPayload,
} from "./types";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "http://127.0.0.1:8000";

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...authHeader(),
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!response.ok) {
    throw new Error(`Request failed: ${response.status} ${response.statusText}`);
  }
  return (await response.json()) as T;
}

export function buildArtifactUrl(jobId: string, artifactName: string): string {
  return `${API_BASE_URL}/jobs/${encodeURIComponent(jobId)}/artifacts/${encodeURIComponent(artifactName)}`;
}

export function buildArtifactViewerUrl(jobId: string, artifactName: string): string {
  return `/jobs/${encodeURIComponent(jobId)}/artifacts/${encodeURIComponent(artifactName)}`;
}

export function buildJobUrl(jobId: string): string {
  return `${API_BASE_URL}/jobs/${encodeURIComponent(jobId)}`;
}

export async function submitGeneration(payload: TopicRequestPayload): Promise<GenerationAcceptedResponse> {
  return requestJson<GenerationAcceptedResponse>("/modules/generate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function loginAdmin(username: string, password: string): Promise<AuthLoginResponse> {
  const response = await fetch(`${API_BASE_URL}/auth/login`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ username, password }),
  });
  if (!response.ok) {
    throw new Error(`Request failed: ${response.status} ${response.statusText}`);
  }
  return (await response.json()) as AuthLoginResponse;
}

export async function fetchJob(jobId: string): Promise<JobStatusResponse> {
  return requestJson<JobStatusResponse>(`/jobs/${encodeURIComponent(jobId)}`);
}

export async function fetchArtifacts(jobId: string): Promise<JobArtifactsResponse> {
  return requestJson<JobArtifactsResponse>(`/jobs/${encodeURIComponent(jobId)}/artifacts`);
}

export async function fetchArtifactText(jobId: string, artifactName: string): Promise<string> {
  const response = await fetch(buildArtifactUrl(jobId, artifactName), {
    headers: authHeader(),
  });
  if (!response.ok) {
    throw new Error(`Request failed: ${response.status} ${response.statusText}`);
  }
  return response.text();
}

export async function downloadArtifact(jobId: string, artifactName: string): Promise<void> {
  const response = await fetch(buildArtifactUrl(jobId, artifactName), {
    headers: authHeader(),
  });
  if (!response.ok) {
    throw new Error(`Request failed: ${response.status} ${response.statusText}`);
  }
  const blob = await response.blob();
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = artifactName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
}

function authHeader(): Record<string, string> {
  const token = window.localStorage.getItem("acadflip_admin_token");
  return token ? { Authorization: `Bearer ${token}` } : {};
}
