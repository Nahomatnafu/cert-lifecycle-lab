# Step 7 run log: read-only Next.js dashboard (Nov 28–29)

What was run, the real output (no secrets), what changed, and a pass/fail checklist. Commands run from `~/cert-lifecycle-lab` in WSL Ubuntu.

---

## 1. Node check (7.1)

```bash
node -v && npm -v && which node npm
```
```
v22.23.5
10.9.9
/home/luminous/.nvm/versions/node/v22.23.5/bin/node
/home/luminous/.nvm/versions/node/v22.23.5/bin/npm
```
Before the install, the only `npm` on the PATH was the Windows one (`/mnt/c/Program Files/nodejs/npm`) and there was no `node` in WSL. Node 22 was installed with nvm (no sudo); see `docs/step6-run-log.md` §1. In non-interactive shells nvm must be loaded first: `export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh"`.

## 2. Choosing versions (at least two weeks old)

```bash
npm view next time --json      # and the same for the other packages
```
| Package | Picked | Released | Why |
|---|---|---|---|
| next | 16.4.6 | 2026-11-09 | latest, > 2 weeks old |
| react / react-dom | 19.3.1 | 2026-10-14 | latest |
| typescript | 5.9.3 | 2025-09-30 | stayed on 5.x; 7.0 (the new compiler) is too new to bet a demo on |
| @types/react | 19.3.0 | 2026-09-09 | 19.3.3 was only 4 days old |
| @types/react-dom | 19.3.0 | 2026-09-09 | latest |
| @types/node | 22.20.5 | 2026-10-01 | matches Node 22; 22.20.7 was only 4 days old |

## 3. Files written by hand (7.2)

`package.json` was written by hand instead of `create-next-app`, so every file is explainable:

| File | What it does |
|---|---|
| `dashboard/package.json` | exact versions; `dev` = `next dev -H 127.0.0.1 -p 3000` |
| `dashboard/tsconfig.json` | standard Next.js TypeScript settings, `strict: true` |
| `dashboard/.gitignore` | `node_modules/`, `.next/`, `next-env.d.ts`, `*.tsbuildinfo` |
| `dashboard/app/layout.tsx` | the HTML shell + page title |
| `dashboard/app/api.ts` | GET-only fetch helper + TypeScript types mirroring the Pydantic models; no API key |
| `dashboard/app/page.tsx` | status cards, drift panel, filterable/paginated table (Client Component) |
| `dashboard/app/globals.css` | plain CSS with light/dark colour variables |

## 4. CORS in FastAPI (7.3)

`backend/app/main.py`:
```python
DASHBOARD_ORIGINS = ["http://127.0.0.1:3000", "http://localhost:3000"]
app.add_middleware(CORSMiddleware, allow_origins=DASHBOARD_ORIGINS,
                   allow_methods=["GET"], allow_headers=[], allow_credentials=False)
```
`backend/tests/test_cors.py`: 6 tests (both origins allowed; other origin refused; POST preflight refused; simple GET carries the header; a non-browser POST is still stopped by the API key, not CORS).

```bash
docker compose restart api
cd backend && ../.venv/bin/python -m pytest -q
```
```
55 passed, 1 warning
```

## 5. Install + build

The first `npm install` was cut off when the session ended. Result: a half-installed `node_modules`:
```
npm error invalid: typescript@ .../dashboard/node_modules/typescript
npm error extraneous: semver@7.8.6 ... sharp@0.35.6 ... styled-jsx@5.1.6 ...
```
Fix: delete what npm regenerates anyway, then reinstall.
```bash
cd dashboard && rm -rf node_modules package-lock.json .next && npm install --no-fund --no-audit && npm ls --depth=0
```
```
npm warn tarball cached data for next@.../next-16.4.6.tgz (sha512-...) seems to be corrupted. Refreshing cache.
added 30 packages in 28s
├── @types/node@22.20.5
├── @types/react-dom@19.3.0
├── @types/react@19.3.0
├── next@16.4.6
├── react-dom@19.3.1
├── react@19.3.1
└── typescript@5.9.3
```
Finding: npm checks every package against its SHA-512 checksum (in the lock file / registry metadata), so the tarball damaged by the interruption was detected and downloaded again. That's the same idea as a certificate fingerprint. (`@emnapi/runtime` and `@img/sharp-wasm32` show as "extraneous": an optional image-processing fallback that `next` pulls in; harmless.)

```bash
NEXT_TELEMETRY_DISABLED=1 npm run build
```
```
▲ Next.js 16.4.6 (Turbopack)
✓ Compiled successfully in 4.0s
  Running TypeScript ...
  Finished TypeScript in 2.6s ...
✓ Generating static pages using 4 workers (3/3) in 598ms
Route (app)
┌ ○ /
└ ○ /_not-found
exit=0
```
(Next.js sends anonymous usage telemetry by default; `NEXT_TELEMETRY_DISABLED=1` turns it off for one command, `npx next telemetry disable` permanently.)

## 6. Run it (7.4) and check what's exposed

```bash
cd dashboard && npm run dev          # runs in the foreground; Ctrl+C stops it
```
```
▲ Next.js 16.4.6 (Turbopack)
- Local:         http://127.0.0.1:3000
- Network:       http://127.0.0.1:3000
✓ Ready in 434ms
```
```bash
ss -ltnH 'sport = :3000'
curl -s -w '\nHTTP %{http_code}\n' http://127.0.0.1:3000 | grep -o '<title>[^<]*</title>'
```
```
LISTEN 0      511    127.0.0.1:3000 0.0.0.0:*        <- localhost only, not 0.0.0.0
<title>Cert Lab Dashboard</title>                     HTTP 200
```

CORS from the live API:
```bash
curl -s -o /dev/null -D - -H "Origin: http://localhost:3000" http://127.0.0.1:8000/analytics/summary | grep -i access-control-allow-origin
```
```
http://localhost:3000    GET  -> access-control-allow-origin: http://localhost:3000
http://127.0.0.1:3000    GET  -> access-control-allow-origin: http://127.0.0.1:3000
evil.example: no Access-Control-* headers (browser would block the read)
localhost:3000 POST preflight to /scan -> 400
```
**CORS is not security**, shown for real: the same `evil.example` request from curl still gets the data:
```
{'ok': 133, 'warning': 67, 'critical': 35, 'expired': 693}
```
Only a browser enforces CORS. What actually protects the API: ports bound to `127.0.0.1`, and the API key on POST /scan.

### Finding: `next dev` writes `dashboard/AGENTS.md`
`git status` showed a file nobody wrote by hand: `dashboard/AGENTS.md`, a short note for AI coding tools ("This is NOT the Next.js you know… read `node_modules/next/dist/docs/`"). Confirmed it's generated by Next.js itself (`node_modules/next/dist/server/lib/generate-agent-files.js`), so it's treated like `next-env.d.ts`: git-ignored, not committed. Its warning about breaking changes doesn't apply here: the code compiles and type-checks against the installed 16.4.6.

## 7. Visual check in the browser

Checked by me in Chrome at http://127.0.0.1:3000 (Nov 29):
- Status cards: PASS
- Drift panel (6 `synthetic` rows, no `web.lab.local`): PASS
- Team/status filters + Next/Previous paging: PASS
- Network tab: PASS. At first it showed **`0 / 85 requests`**: 85 requests were made but a DevTools filter (the highlighted funnel, with its settings row collapsed) hid all of them. After opening the filter row, clearing it and choosing **Fetch/XHR**:
  - the dashboard's requests (Initiator **`api.ts:61`**): `summary`, `drift`, `certificates?limit=20&offset=0`, all `200`
  - each appears **twice**: in development, React Strict Mode deliberately runs page-load effects twice to catch bugs (not in a production build)
  - 3 other rows (`c`, `c`, `rls`, initiator `(index):1` / `VM865`) are **not ours**: not from `api.ts`, never reached the API or the Next.js server (checked both logs); most likely a browser extension
- Methods confirmed from the server side, `docker compose logs --since 30m api`: every dashboard request was `GET` (`/analytics/summary`, `/endpoints/drift`, `/certificates?...` including my filter/paging clicks like `team=inventory&status=expired&limit=20&offset=40`). No POST at all; the single `OPTIONS /scan` was the earlier curl preflight test. `api.ts` sends no `X-API-Key` (and grep found no key in `dashboard/`).

Finding: the console showed 2 errors about `<body cz-shortcut-listen="true">`. That attribute is added by the **ColorZilla** browser extension before React loads, so React reports a "hydration mismatch" (the HTML in the page isn't what React rendered). Not a bug in our code. Fix: `suppressHydrationWarning` on `<body>` in `app/layout.tsx`. It ignores attribute differences on that ONE element only; mismatches anywhere else are still reported. `tsc --noEmit` clean afterwards.

## 8. Checklist

| Done-when | Result | Evidence |
|---|---|---|
| 7.1 Node ≥ 20 in WSL | PASS | v22.23.5 from `~/.nvm` |
| 7.2 status cards, filtered + paginated table, drift panel | PASS | build + TypeScript clean; checked in the browser (§7) |
| 7.2 read-only: GET only, no API key in the browser | PASS | Network tab (initiator `api.ts:61`, all 200) + API access log: only GETs; no key in `dashboard/` |
| 7.3 dashboard → FastAPI only, never the DB | PASS | only `NEXT_PUBLIC_API_URL` (default `http://127.0.0.1:8000`); no DB driver in `package.json` |
| 7.3 CORS: two origins, GET only | PASS | live headers above; 6 CORS tests; 55 passed |
| 7.4 runs on 127.0.0.1:3000; node_modules/.next ignored | PASS | `ss` shows `127.0.0.1:3000`; `dashboard/.gitignore` |
| No secrets staged | PASS | see commit check |
