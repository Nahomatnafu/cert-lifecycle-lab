// The one dashboard page: status cards, a filterable certificate table, and
// a drift panel. It's a Client Component ("use client"): it runs in the
// browser and calls the API directly, which is why FastAPI allows CORS for
// http://127.0.0.1:3000 and http://localhost:3000 (GET only).
"use client";

import { useEffect, useState } from "react";
import {
  API_URL, STATUSES, getCertificates, getDrift, getSummary,
  type CertificatePage, type DriftItem, type Summary,
} from "./api";

const PAGE_SIZE = 20;

// Show times in UTC, like the API and the database, so they match psql output.
function utc(iso: string): string {
  return new Date(iso).toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

export default function Dashboard() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [drift, setDrift] = useState<DriftItem[] | null>(null);
  const [page, setPage] = useState<CertificatePage | null>(null);
  const [team, setTeam] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);

  // Cards and drift: load once when the page opens.
  useEffect(() => {
    Promise.all([getSummary(), getDrift()])
      .then(([s, d]) => { setSummary(s); setDrift(d); })
      .catch((e: Error) => setError(e.message));
  }, []);

  // Table: reload whenever a filter or the page changes.
  useEffect(() => {
    getCertificates({ team, status, limit: PAGE_SIZE, offset })
      .then(setPage)
      .catch((e: Error) => setError(e.message));
  }, [team, status, offset]);

  // Team names for the filter, taken from the summary (no extra endpoint needed).
  const teams = summary
    ? [...new Set(summary.by_team.map((t) => t.team))].filter((t) => t !== "unassigned").sort()
    : [];

  // Changing a filter starts again at the first page.
  const onTeam = (v: string) => { setTeam(v); setOffset(0); };
  const onStatus = (v: string) => { setStatus(v); setOffset(0); };

  const realDrift = drift?.filter((d) => !d.is_synthetic) ?? [];

  return (
    <main>
      <header>
        <h1>Cert Lab</h1>
        <p className="muted">
          Read-only view of the inventory API at <code>{API_URL}</code>
          {summary && <> · as of {utc(summary.generated_at)}</>}
        </p>
      </header>

      {error && (
        <p className="error" role="alert">
          Can&apos;t reach the API ({error}). Is <code>docker compose up -d api</code> running?
        </p>
      )}

      {/* ---- Status cards ---- */}
      <section className="cards" aria-label="Certificates by status">
        {STATUSES.map((s) => (
          <button
            key={s}
            className={`card ${s} ${status === s ? "selected" : ""}`}
            onClick={() => onStatus(status === s ? "" : s)}
            title={`Show only ${s} certificates`}
          >
            <span className="count">{summary ? summary.by_status[s].toLocaleString() : "…"}</span>
            <span className="label">{s}</span>
          </button>
        ))}
      </section>

      {/* ---- Drift panel ---- */}
      <section className={`panel ${realDrift.length ? "alarm" : ""}`}>
        <h2>Drift <span className="muted">(served ≠ last issued)</span></h2>
        {drift === null ? (
          <p className="muted">Loading…</p>
        ) : drift.length === 0 ? (
          <p>No drift: every endpoint serves the cert we last issued for it.</p>
        ) : (
          <div className="scroll">
            <table>
              <thead>
                <tr><th>Endpoint</th><th>Team</th><th>Issued</th><th>Served</th><th>Last scan</th></tr>
              </thead>
              <tbody>
                {drift.map((d) => (
                  <tr key={d.endpoint_id}>
                    <td>
                      {d.hostname}:{d.port}
                      {d.is_synthetic ? <span className="tag">synthetic</span> : <span className="tag real">real</span>}
                    </td>
                    <td>{d.team}</td>
                    <td><code>#{d.issued_cert_id} {d.issued_serial.slice(0, 12)}…</code></td>
                    <td><code>#{d.served_cert_id} {d.served_serial.slice(0, 12)}…</code></td>
                    <td>{utc(d.observed_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* ---- Certificate table ---- */}
      <section className="panel">
        <h2>Certificates</h2>
        <div className="filters">
          <label>
            Team{" "}
            <select value={team} onChange={(e) => onTeam(e.target.value)}>
              <option value="">all</option>
              {teams.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </label>
          <label>
            Status{" "}
            <select value={status} onChange={(e) => onStatus(e.target.value)}>
              <option value="">all</option>
              {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
        </div>

        <div className="scroll">
          <table>
            <thead>
              <tr><th>Common name</th><th>Team</th><th>Issuer</th><th>Not after (UTC)</th><th>Status</th></tr>
            </thead>
            <tbody>
              {page?.items.map((c) => (
                <tr key={c.id}>
                  <td>
                    {c.common_name}
                    {!c.is_synthetic && <span className="tag real">real</span>}
                  </td>
                  <td>{c.team ?? <span className="muted">unassigned</span>}</td>
                  <td>{c.issuer}</td>
                  <td className="nowrap">{utc(c.not_after)}</td>
                  <td><span className={`pill ${c.status}`}>{c.status}</span></td>
                </tr>
              ))}
              {page && page.items.length === 0 && (
                <tr><td colSpan={5} className="muted">No certificates match these filters.</td></tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination: the API caps limit at 100; we ask for 20 at a time. */}
        <div className="pager">
          <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
            ← Previous
          </button>
          <span className="muted">
            {page
              ? page.total === 0
                ? "0 results"
                : `${offset + 1}–${Math.min(offset + PAGE_SIZE, page.total)} of ${page.total}`
              : "…"}
          </span>
          <button
            disabled={!page || offset + PAGE_SIZE >= page.total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            Next →
          </button>
        </div>
      </section>
    </main>
  );
}
