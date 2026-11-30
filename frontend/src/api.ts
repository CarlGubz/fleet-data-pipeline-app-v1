import type { CsvPreview, Customer, Health, RunFile, RunState } from "./types";

// Same-origin by default (Vite dev proxy / reverse proxy). Set VITE_API_BASE to call another host.
const BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, "") ?? "";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, init);
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) message = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* non-JSON error body */
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

const enc = encodeURIComponent;

export const api = {
  health: () => request<Health>("/api/health"),
  customers: () => request<Customer[]>("/api/customers"),
  runs: () => request<RunState[]>("/api/runs"),
  run: (id: string) => request<RunState>(`/api/runs/${enc(id)}`),
  files: (id: string) => request<RunFile[]>(`/api/runs/${enc(id)}/files`),
  preview: (id: string, path: string, limit = 50) =>
    request<CsvPreview>(`/api/runs/${enc(id)}/preview?path=${enc(path)}&limit=${limit}`),
  downloadUrl: (id: string, path: string) =>
    `${BASE}/api/runs/${enc(id)}/files/${path.split("/").map(enc).join("/")}`,
  createRun: (form: FormData) => request<RunState>("/api/runs", { method: "POST", body: form }),
};
