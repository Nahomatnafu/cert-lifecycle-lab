// The one dashboard page: header, status cards, a drift panel and a sortable,
// filterable certificate table. It's a Client Component ("use client"): it runs
// in the browser and calls the API directly, which is why FastAPI allows CORS
// for http://127.0.0.1:3000 and http://localhost:3000 (GET only).
"use client";

import { useCallback, useEffect, useState } from "react";
import {
  API_URL, STATUSES, getCertificates, getDrift, getSummary,
  type CertificatePage, type DriftItem, type Status, type Summary,
} from "./api";

const PAGE_SIZE = 20;
const DAY_MS = 86_400_000;

// Human labels and the rule behind each status (see backend/app/status.py).
// Every status is shown as text + symbol + colour, never colour alone.
const STATUS_INFO: Record<Status, { label: string; icon: string; rule: string }> = {
  ok:       { label: "Healthy",  icon: "✓", rule: "more than 33% of lifetime left" },
  warning:  { label: "Warning",  icon: "!", rule: "under 33% of lifetime left" },
  critical: { label: "Critical", icon: "‼", rule: "under 10% of lifetime left" },
  expired:  { label: "Expired",  icon: "✕", rule: "past its not-after date" },
};

// Show times in UTC, like the API and the database, so they match psql output.
function utc(iso: string): string {
  return new Date(iso).toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

// "12 Jan 2026": easy to scan; the full UTC timestamp is in the tooltip.
const dateFmt = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" });
const shortDate = (iso: string) => dateFmt.format(new Date(iso));

function daysLeft(iso: string, now: number): number {
  return Math.floor((new Date(iso).getTime() - now) / DAY_MS);
}
function daysLeftText(d: number): string {
  if (d < 0) return `${Math.abs(d).toLocaleString()} d ago`;
  if (d === 0) return "today";
  return `${d.toLocaleString()} d`;
}

function StatusBadge({ status }: { status: Status }) {
  const info = STATUS_INFO[status];
  return (
    <span className={`badge ${status}`}>
      <span aria-hidden="true">{info.icon}</span> {info.label}
    </span>
  );
}

type SortDir = "asc" | "desc";

// The API always returns soonest expiry first and has no sort parameter.
// For "latest first" across ALL pages (not just the 20 rows on screen) we read
// the same ordered list from the far end using the existing limit/offset, then
// reverse it. Still only GET /certificates.
async function loadPage(team: string, status: string, offset: number, dir: SortDir): Promise<CertificatePage> {
  if (dir === "asc") return getCertificates({ team, status, limit: PAGE_SIZE, offset });
  const { total } = await getCertificates({ team, status, limit: 1, offset: 0 });
  const end = Math.max(0, total - offset);
  const start = Math.max(0, end - PAGE_SIZE);
  if (end === 0) return { total, limit: PAGE_SIZE, offset, items: [] };
  const page = await getCertificates({ team, status, limit: end - start, offset: start });
  return { ...page, offset, items: [...page.items].reverse() };
}

export default function Dashboard() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [drift, setDrift] = useState<DriftItem[] | null>(null);
  const [page, setPage] = useState<CertificatePage | null>(null);
  const [team, setTeam] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [sortDir, setSortDir] = useState<SortDir>("asc");
  const [tableLoading, setTableLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [retry, setRetry] = useState(0);

  // Cards and drift: load when the page opens (and on "Try again").
  useEffect(() => {
    Promise.all([getSummary(), getDrift()])
      .then(([s, d]) => { setSummary(s); setDrift(d); setNow(Date.now()); })
      .catch((e: Error) => setError(e.message));
  }, [retry]);

  // Table: reload whenever a filter, the sort or the page changes.
  useEffect(() => {
    let current = true;
    setTableLoading(true);
    loadPage(team, status, offset, sortDir)
      .then((p) => { if (current) setPage(p); })
      .catch((e: Error) => { if (current) setError(e.message); })
      .finally(() => { if (current) setTableLoading(false); });
    return () => { current = false; };   // ignore answers to superseded requests
  }, [team, status, offset, sortDir, retry]);

  const tryAgain = useCallback(() => { setError(null); setRetry((n) => n + 1); }, []);

  // Team names for the filter, taken from the summary (no extra endpoint needed).
  const teams = summary
    ? [...new Set(summary.by_team.map((t) => t.team))].filter((t) => t !== "unassigned").sort()
    : [];
  const totalCerts = summary ? STATUSES.reduce((n, s) => n + summary.by_status[s], 0) : 0;

  // Changing a filter or the sort starts again at the first page.
  const onTeam = (v: string) => { setTeam(v); setOffset(0); };
  const onStatus = (v: string) => { setStatus(v); setOffset(0); };
  const toggleSort = () => { setSortDir((d) => (d === "asc" ? "desc" : "asc")); setOffset(0); };

  const realDrift = drift?.filter((d) => !d.is_synthetic) ?? [];
  const nothingLoaded = error && !summary && !page;

  return (
    <main>
      <header className="site-header">
        <div className="title-row">
          <h1>Cert Lifecycle Lab</h1>
          <span className="data-label" title="Inventory rows are generated test data, plus a few real lab certs marked “real”">
            Synthetic data
          </span>
        </div>
        <p className="tagline">
          Tracks TLS certificates from issuance to expiry, and flags servers still serving an old cert.
        </p>
        <p className="meta">
          Read-only · <code>{API_URL}</code>
          {summary && <> · data as of {utc(summary.generated_at)}</>}
        </p>
      </header>

      {error && (
        <div className="notice error" role="alert">
          <div>
            <strong>API not reachable.</strong>{" "}
            {nothingLoaded ? "Nothing to show yet." : "Some data below may be out of date."}
            <div className="notice-detail">
              Check that the API is running: <code>docker compose up -d api</code>
              <span className="muted"> ({error})</span>
            </div>
          </div>
          <button className="btn" onClick={tryAgain}>Try again</button>
        </div>
      )}

      {/* ---- Status cards (also a quick status filter) ---- */}
      <section className="cards" aria-label="Certificates by status">
        {STATUSES.map((s) => {
          const count = summary?.by_status[s];
          const pct = summary && totalCerts ? Math.round((summary.by_status[s] / totalCerts) * 100) : null;
          return (
            <button
              key={s}
              className={`card ${s} ${status === s ? "selected" : ""}`}
              onClick={() => onStatus(status === s ? "" : s)}
              aria-pressed={status === s}
              title={status === s ? "Show all certificates" : `Show only ${STATUS_INFO[s].label.toLowerCase()} certificates`}
            >
              <span className="card-head">
                <StatusBadge status={s} />
                {pct !== null && <span className="muted">{pct}%</span>}
              </span>
              <span className={`count ${summary ? "" : "skeleton"}`}>
                {count !== undefined ? count.toLocaleString() : " "}
              </span>
              <span className="rule">{STATUS_INFO[s].rule}</span>
            </button>
          );
        })}
      </section>

      {/* ---- Drift ---- */}
      <section className={`panel ${realDrift.length ? "alarm" : ""}`} aria-labelledby="drift-h">
        <div className="panel-head">
          <h2 id="drift-h">
            Drift
            {drift && drift.length > 0 && (
              <span className="count-badge">{drift.length} server{drift.length === 1 ? "" : "s"}</span>
            )}
          </h2>
          <p className="muted">Servers still serving an older cert than the one last issued for them.</p>
        </div>
        {drift === null ? (
          error ? <p className="state">Drift data unavailable until the API is reachable.</p>
                : <p className="state"><span className="spinner" aria-hidden="true" /> Loading drift…</p>
        ) : drift.length === 0 ? (
          <p className="state ok-text">
            <span aria-hidden="true">✓</span> No drift: every endpoint serves the cert last issued for it.
          </p>
        ) : (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Endpoint</th><th>Team</th><th>Serving (old)</th><th>Should serve (issued)</th>
                  <th>Old cert expires</th><th>Last scan</th>
                </tr>
              </thead>
              <tbody>
                {drift.map((d) => {
                  const left = d.served_not_after ? daysLeft(d.served_not_after, now) : null;
                  return (
                    <tr key={d.endpoint_id}>
                      <td>
                        <span className="mono">{d.hostname}:{d.port}</span>
                        {d.is_synthetic ? <span className="tag">synthetic</span> : <span className="tag real">real</span>}
                      </td>
                      <td>{d.team}</td>
                      <td><code title={d.served_serial}>#{d.served_cert_id} · {d.served_serial.slice(0, 10)}…</code></td>
                      <td>
                        <code title={d.issued_serial}>#{d.issued_cert_id} · {d.issued_serial.slice(0, 10)}…</code>
                        <div className="sub">issued {shortDate(d.issued_at)}</div>
                      </td>
                      <td className="nowrap">
                        {d.served_not_after && left !== null ? (
                          <span title={utc(d.served_not_after)} className={left < 0 ? "critical-text" : left <= 14 ? "warning-text" : ""}>
                            {shortDate(d.served_not_after)}
                            <div className="sub">{left < 0 ? `expired ${daysLeftText(left)}` : `in ${daysLeftText(left)}`}</div>
                          </span>
                        ) : <span className="muted">unknown</span>}
                      </td>
                      <td className="nowrap" title={utc(d.observed_at)}>{shortDate(d.observed_at)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* ---- Certificate table ---- */}
      <section className="panel" aria-labelledby="certs-h">
        <div className="panel-head row">
          <h2 id="certs-h">Certificates</h2>
          <div className="filters">
            <label>
              <span>Team</span>
              <select value={team} onChange={(e) => onTeam(e.target.value)}>
                <option value="">All teams</option>
                {teams.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </label>
            <label>
              <span>Status</span>
              <select value={status} onChange={(e) => onStatus(e.target.value)}>
                <option value="">All statuses</option>
                {STATUSES.map((s) => <option key={s} value={s}>{STATUS_INFO[s].label}</option>)}
              </select>
            </label>
            {(team || status) && (
              <button className="btn link" onClick={() => { onTeam(""); onStatus(""); }}>Clear filters</button>
            )}
          </div>
        </div>

        <div className={`scroll ${tableLoading && page ? "stale" : ""}`} aria-busy={tableLoading}>
          <table className="certs">
            <thead>
              <tr>
                <th>Common name</th>
                <th>Team</th>
                <th className="hide-narrow">Issuer</th>
                <th aria-sort={sortDir === "asc" ? "ascending" : "descending"}>
                  <button className="sort" onClick={toggleSort} title="Sort by expiry date">
                    Expires <span aria-hidden="true">{sortDir === "asc" ? "▲" : "▼"}</span>
                    <span className="sr-only">{sortDir === "asc" ? "(soonest first)" : "(latest first)"}</span>
                  </button>
                </th>
                <th className="num">Days left</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {!page && tableLoading && Array.from({ length: 6 }, (_, i) => (
                <tr key={`sk${i}`} className="skeleton-row" aria-hidden="true">
                  <td colSpan={6}><span className="skeleton" /></td>
                </tr>
              ))}
              {page?.items.map((c) => {
                const d = daysLeft(c.not_after, now);
                return (
                  <tr key={c.id}>
                    <td className="cn">
                      <span className="mono">{c.common_name}</span>
                      {!c.is_synthetic && <span className="tag real">real</span>}
                    </td>
                    <td>{c.team ?? <span className="muted">unassigned</span>}</td>
                    <td className="hide-narrow muted">{c.issuer}</td>
                    <td className="nowrap" title={utc(c.not_after)}>{shortDate(c.not_after)}</td>
                    <td className={`num nowrap ${c.status}-text`}>{daysLeftText(d)}</td>
                    <td><StatusBadge status={c.status} /></td>
                  </tr>
                );
              })}
              {page && page.items.length === 0 && (
                <tr>
                  <td colSpan={6} className="empty">
                    No certificates match these filters.{" "}
                    <button className="btn link" onClick={() => { onTeam(""); onStatus(""); }}>Clear filters</button>
                  </td>
                </tr>
              )}
              {!page && !tableLoading && error && (
                <tr><td colSpan={6} className="empty">Certificates will appear here once the API is reachable.</td></tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination: the API caps limit at 100; we ask for 20 at a time. */}
        <div className="pager">
          <button className="btn" disabled={offset === 0 || tableLoading} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
            ← Previous
          </button>
          <span className="muted">
            {page
              ? page.total === 0
                ? "0 results"
                : `${(offset + 1).toLocaleString()}–${Math.min(offset + PAGE_SIZE, page.total).toLocaleString()} of ${page.total.toLocaleString()}`
              : "…"}
          </span>
          <button
            className="btn"
            disabled={!page || tableLoading || offset + PAGE_SIZE >= page.total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            Next →
          </button>
        </div>
      </section>

      <footer className="muted">
        Dates are UTC. “Days left” is counted from when this page loaded. Hover a date for the exact time.
      </footer>
    </main>
  );
}
