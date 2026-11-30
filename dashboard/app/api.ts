// Talks to the FastAPI inventory API. The dashboard NEVER touches the database.
//
// Read-only on purpose: only GET requests, and no API key anywhere in this
// code. Anything shipped to a browser can be read by whoever opens the page,
// so a key here would not be a secret. POST /scan stays a command-line action.

// NEXT_PUBLIC_ variables are baked into the browser bundle: fine for a URL,
// never for a secret.
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export const STATUSES = ["ok", "warning", "critical", "expired"] as const;
export type Status = (typeof STATUSES)[number];

// These types mirror the Pydantic response models in backend/app/main.py.
export interface Certificate {
  id: number;
  common_name: string;
  issuer: string;
  serial_number: string;
  not_before: string;     // ISO 8601, UTC
  not_after: string;
  is_synthetic: boolean;
  team: string | null;    // null = no issuance recorded
  hostname: string | null;
  port: number | null;
  status: Status;
}

export interface CertificatePage {
  total: number;
  limit: number;
  offset: number;
  items: Certificate[];
}

export interface Summary {
  generated_at: string;
  by_status: Record<Status, number>;
  by_team: { team: string; status: Status; count: number }[];
}

export interface DriftItem {
  endpoint_id: number;
  hostname: string;
  port: number;
  team: string;
  issued_cert_id: number;
  issued_serial: string;
  issued_at: string;
  served_cert_id: number;
  served_serial: string;
  observed_at: string;
  served_not_after?: string | null;   // expiry of the (old) cert still being served
  is_synthetic: boolean;
}

// One small helper so every call handles errors the same way.
async function getJson<T>(path: string, params?: Record<string, string>): Promise<T> {
  const url = new URL(path, API_URL);
  // URLSearchParams escapes values, so a filter can't break the URL.
  for (const [k, v] of Object.entries(params ?? {})) if (v !== "") url.searchParams.set(k, v);
  const res = await fetch(url, { method: "GET", cache: "no-store" });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText} from ${url.pathname}`);
  return res.json() as Promise<T>;
}

export const getSummary = () => getJson<Summary>("/analytics/summary");
export const getDrift = () => getJson<DriftItem[]>("/endpoints/drift");
export const getCertificates = (p: { team: string; status: string; limit: number; offset: number }) =>
  getJson<CertificatePage>("/certificates", {
    team: p.team,
    status: p.status,
    limit: String(p.limit),
    offset: String(p.offset),
  });
