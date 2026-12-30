# Production Bug Investigator (MCP)

An autonomous, full-stack incident triage agent built with the **Model Context Protocol (MCP SDK v2)**, **Gemini (`gemini-3.5-flash-lite`)**, **FastAPI**, **React + Vite**, and **Supabase Auth** with a **Fernet-encrypted PostgreSQL credential vault**.

It correlates production logs, GitHub commit diffs, and live database schemas across isolated read-only `stdio` MCP servers, streaming every tool invocation and root-cause conclusion live to an **Obsidian Precision** triage workspace.

- **Live App (Vercel):** https://bug-investigator-mcp.vercel.app
- **Backend API (Render):** https://bug-investigator-mcp.onrender.com/api/health
- **Repository:** https://github.com/SheelShende/bug-investigator-mcp

---

## Features

- **Cross-Server Incident Triage:** Orchestrates three specialized MCP servers (`logs`, `github`, `db`) over `stdio` so the agent inspects real error counts, commit diffs, and schemas before proposing fixes.
- **Public Sandbox (`demo-shop`):** Signed-out visitors can run pre-built playbooks (*Checkout 500 Crash Triage*, *Affected Customer Lookup*, *Recent Commits vs. Live Schema*) or custom queries immediately without creating an account.
- **Multi-User Cloud Vault:** Signed-in users can connect up to 5 private projects (GitHub repo + Render API logs + PostgreSQL/MySQL read-only URI). Credentials are encrypted with `MultiFernet` in Supabase PostgreSQL and decrypted only in memory when spawning that user's isolated MCP subprocesses.
- **Live Topology & Telemetry Drawer:** Displays active MCP server status, per-server tool counts, streaming tool arguments, parsed diffs, SQL results, and per-call latency in real time over Server-Sent Events (SSE).
- **Obsidian Precision UI:** 3-pane workspace with collapsible project/report rail, `Ctrl+K` command palette, rendered Markdown post-mortem modal, one-click `.md` export/copy, and matching `AuthModal` (Sign In / Create Account).
- **Dual Deployment Modes:** Supports **hosted multi-user mode** (`ALLOWED_WEB_PROJECTS` set, Supabase Auth + encrypted vault) and **local self-hosted mode** (`ALLOWED_WEB_PROJECTS` unset, `.env` + `projects.json` including local log files and SQLite).

---

## Architecture

```text
React + Vite Frontend (Vercel)
  │  Authorization: Bearer <Supabase JWT> (optional for demo-shop)
  ▼
FastAPI Backend (api.py on Render)
  ├── auth.py              → Local JWKS JWT verification (ES256/RS256) + HS256 fallback
  ├── vault.py             → MultiFernet encryption/decryption, SSRF guard, user-scoped SQL
  ├── SlidingWindowLimiter → Bounded per-user / per-IP rate limiting
  └── ProjectPool (LRU)    → Keyed by (owner_scope, project_name), capped by MAX_ACTIVE_POOLS
        │
        ▼
  InvestigatorSession (agent.py)
  ├── Orchestrator         → google-genai (gemini-3.5-flash-lite), max 12 hops
  └── Isolated stdio MCP Subprocesses (host secrets stripped)
        ├── servers/logs_server.py    (Render API or local log file)
        ├── servers/github_server.py  (GitHub commits, diffs, source files)
        └── servers/db_server.py      (Read-only PostgreSQL, MySQL, or SQLite)
```

---

## Security Guardrails

| Layer | Protection |
| :--- | :--- |
| **SQL Execution** | Strictly read-only enforcement across PostgreSQL, MySQL, and SQLite. |
| **Log Scrubbing** | Redacts secrets and PII before returning log output to the model or UI. |
| **Path Traversal** | Blocks `..`, slashes, and escapes outside `REPORTS_DIR` on report routes and file targets. |
| **Subprocess Isolation** | `agent.py` strips `GEMINI_API_KEY`, `VAULT_DATABASE_URL`, `VAULT_ENCRYPTION_KEYS`, and `SUPABASE_*` from all child MCP processes. Isolated cloud sessions start from a minimal OS allowlist (`SAFE_BASE_ENV_KEYS`). |
| **Credential Vault** | Secrets are encrypted with `cryptography.fernet.MultiFernet` (supports comma-separated keys for rotation) and bound to `(user_id, field)` so ciphertexts cannot be swapped across users or columns. |
| **Supabase RLS & Grants** | Row-Level Security is enabled on `public.user_projects` and `public.user_reports`, and direct grants to `anon`/`authenticated` are revoked so encrypted columns are accessible only through FastAPI. |
| **SSRF Guard** | `vault.validate_remote_db_url()` resolves hostnames, rejects `localhost`, `.local`, `.internal`, private, loopback, link-local, and IPv4-mapped non-global IPs (including re-validation on decryption), and enforces `sslmode=require` for PostgreSQL. |
| **JWT Verification** | `auth.py` verifies `ES256`/`RS256` tokens locally against `/.well-known/jwks.json` using `PyJWT` and verifies legacy `HS256` tokens via `/auth/v1/user`. |
| **Rate Limiting** | In-memory bounded sliding-window limiter keyed by `user:{id}` (authenticated) or `ip:{client_ip}` (anonymous), returning HTTP `429` with `Retry-After` and `X-RateLimit-*` headers. |
| **Shared Disk Isolation** | `export_markdown_report` is hidden and rejected inside isolated cloud-vault sessions so private findings are never written to the shared `reports/` directory. Users download reports directly via the UI **Export .md** button. |

---

## Tech Stack

- **Backend:** Python 3.14, FastAPI, MCP SDK v2 (`mcp`), `google-genai` (`gemini-3.5-flash-lite`), SQLAlchemy, `PyJWT[crypto]>=2.15.1`, `cryptography>=51.0.0`, `httpx`, `python-dotenv`
- **Frontend:** React, Vite (`vite` 8), `@supabase/supabase-js` (`^2.121.0`), `react-markdown`, `remark-gfm`, `lucide-react`
- **Auth & Vault:** Supabase Auth (JWT / JWKS) + Supabase PostgreSQL (`public.user_projects`, `public.user_reports`)
- **Testing & CI:** `pytest`, GitHub Actions CI
- **Hosting:** Render (FastAPI backend), Vercel (React/Vite frontend)

---

## Project Structure

```text
bug-investigator-mcp/
├── agent.py                           # InvestigatorSession, MCP orchestration, env isolation
├── api.py                             # FastAPI routes, SSE stream, LRU pool, rate limiter
├── auth.py                            # Supabase JWT verification (JWKS + HS256 fallback)
├── vault.py                           # MultiFernet vault, SSRF guard, user-scoped queries
├── client.py                          # CLI MCP client entry point
├── projects.json                      # Public/local project registry
├── requirements.txt                   # Runtime Python dependencies
├── requirements-dev.txt               # Dev/test dependencies
├── servers/
│   ├── logs_server.py                 # Logs MCP server (Render API / local file)
│   ├── github_server.py               # GitHub MCP server (commits, diffs, files)
│   └── db_server.py                   # Database MCP server (Postgres, MySQL, SQLite)
├── supabase/
│   └── migrations/
│       └── 001_user_projects.sql      # Vault tables, constraints, RLS, grant revocations
├── data/                              # Sample sandbox log & SQLite DB for demo-shop
├── reports/                           # Public/local exported Markdown post-mortems
├── tests/                             # Automated pytest guardrail tests
└── frontend/
    ├── package.json
    └── src/
        ├── App.jsx                    # Main 3-pane workspace + auth state wiring
        ├── index.css                  # Obsidian Precision theme styles
        ├── lib/
        │   ├── api.js                 # Fetch/SSE helpers with Bearer token injection
        │   └── supabase.js            # Supabase client & getAccessToken()
        └── components/
            ├── AuthModal.jsx          # Sign In / Create Account modal
            ├── ConnectProjectModal.jsx# Local (.env) & cloud-vault project form
            ├── McpTopology.jsx        # Live MCP runtime topology strip
            ├── TracePanel.jsx         # Right telemetry drawer
            ├── ReportModal.jsx        # Rendered Markdown post-mortem modal
            └── CommandPalette.jsx     # Ctrl+K quick actions palette
```

---

## API Endpoints

| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/health` | Public | Health check and loaded public project names. |
| `GET` | `/api/env-keys` | Local only | Returns local `.env` key names (never values). Empty array in public mode. |
| `GET` | `/api/projects` | Optional | Lists public projects plus the signed-in user's saved cloud projects. |
| `POST` | `/api/projects` | Required in hosted mode | Saves an encrypted project to Supabase (hosted) or writes `.env` + `projects.json` (local). |
| `DELETE` | `/api/projects/{project_name}` | Required in hosted mode | Deletes a user's cloud project and drops its warm MCP pool (cannot delete `demo-shop`). |
| `GET` | `/api/projects/{project_name}/status` | Optional / Owner | Boots the project's MCP servers and returns tool/context metadata. |
| `POST` | `/api/investigate` | Optional / Owner | Rate-limited SSE stream running the multi-hop investigation loop. |
| `DELETE` | `/api/sessions/{project_name}/{session_id}` | Optional / Owner | Clears in-memory conversation history for the caller's session. |
| `GET` | `/api/reports` | Optional | Lists public reports plus private reports belonging to the signed-in user. |
| `GET` | `/api/reports/{filename}` | Optional / Owner | Returns raw Markdown for a matching private or public report. |

---

## Environment Variables

### Backend (`.env` locally or Render Environment)

| Variable | Required | Default | Purpose |
| :--- | :--- | :--- | :--- |
| `GEMINI_API_KEY` | Yes | — | Google AI Studio / Gemini API key used by `agent.py`. |
| `ALLOWED_WEB_PROJECTS` | Hosted mode | *(unset)* | Comma-separated public sandbox slugs (e.g., `demo-shop`). Leave unset for local `.env` + `projects.json` mode. |
| `CORS_ORIGINS` | Hosted mode | `localhost:5173` | Comma-separated allowed frontend origins (e.g., `https://bug-investigator-mcp.vercel.app`). |
| `SUPABASE_URL` | Hosted auth | — | Supabase project URL (`https://<project-ref>.supabase.co`). |
| `SUPABASE_PUBLISHABLE_KEY` | Hosted auth | — | Supabase publishable key (`sb_publishable_...`), used for legacy `HS256` verification fallback. |
| `VAULT_DATABASE_URL` | Hosted vault | — | Supabase **Transaction pooler** (port `6543`) or **Session pooler** (port `5432`) PostgreSQL URI. Avoid direct IPv6 host on Render. |
| `VAULT_ENCRYPTION_KEYS` | Hosted vault | — | Comma-separated Fernet key(s) for `MultiFernet`. Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. |
| `MAX_ACTIVE_POOLS` | No | `3` | Maximum warm `(owner_scope, project)` MCP subprocess pools kept in memory. |
| `RATE_LIMIT_ENABLED` | No | `true` | Enables or disables `/api/investigate` rate limiting. |
| `RATE_LIMIT_MAX_REQUESTS` | No | `5` | Maximum investigation requests per window. |
| `RATE_LIMIT_WINDOW_SECONDS` | No | `300` | Sliding window duration in seconds. |
| `TRUST_PROXY_HEADERS` | No | `false` | Reads `true-client-ip` / `cf-connecting-ip` / `x-forwarded-for`. Enabled automatically when `RENDER=true`. |
| `DB_REDACT_MODE` | No | `full` | Controls database redaction level passed to `db_server.py`. |

*(In local mode, `projects.json` also references env variable names such as `GITHUB_TOKEN`, `RENDER_API_KEY`, or `<PROJECT>_DATABASE_URL`.)*

### Frontend (`frontend/.env` locally or Vercel Environment)

| Variable | Required | Example | Purpose |
| :--- | :--- | :--- | :--- |
| `VITE_API_URL` | Hosted mode | `https://bug-investigator-mcp.onrender.com` | Base URL for FastAPI requests (baked in at Vite build time). |
| `VITE_SUPABASE_URL` | Hosted auth | `https://<project-ref>.supabase.co` | Supabase project URL for browser authentication. |
| `VITE_SUPABASE_PUBLISHABLE_KEY` | Hosted auth | `sb_publishable_...` | Public publishable key safe for browser exposure alongside RLS. |

> Never put `VAULT_DATABASE_URL`, `VAULT_ENCRYPTION_KEYS`, `GEMINI_API_KEY`, `GITHUB_TOKEN`, or Supabase secret/`service_role` keys in Vercel (`VITE_*`).

---

## Local Development

### 1. Backend Setup

```bash
git clone [https://github.com/SheelShende/bug-investigator-mcp.git](https://github.com/SheelShende/bug-investigator-mcp.git)
cd bug-investigator-mcp

python -m venv venv
# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# macOS / Linux:
# source venv/bin/activate

python -m pip install -r requirements-dev.txt
```

Create `.env` in the repository root with at least `GEMINI_API_KEY` (plus `GITHUB_TOKEN` / `RENDER_API_KEY` / DB URIs for any projects defined in `projects.json`). Leave `ALLOWED_WEB_PROJECTS` unset to run in full local mode.

Start FastAPI:

```bash
python -m uvicorn api:app --reload --port 8000
```

### 2. Frontend Setup

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

### 3. Tests & Production Build Check

```bash
# Run guardrail test suite
python -m pytest -v

# Verify frontend production build
cd frontend
npm run build
```

---

## Hosted Deployment (Supabase + Render + Vercel)

1. **Supabase:**
   - Run `supabase/migrations/001_user_projects.sql` in **SQL Editor** to create `public.user_projects` and `public.user_reports` with RLS enabled and direct `anon`/`authenticated` grants revoked.
   - Under **Authentication → URL Configuration**, set **Site URL** to `https://bug-investigator-mcp.vercel.app` and add `https://bug-investigator-mcp.vercel.app` and `http://localhost:5173/**` to **Redirect URLs**.
   - Generate a Fernet master key:
     ```bash
     python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
     ```
   - Copy the IPv4-compatible **Transaction pooler** URI (port `6543`) for `VAULT_DATABASE_URL` (URL-encoding any special characters in the password).

2. **Render (Backend):**
   - Deploy from `main` with all required backend environment variables (`GEMINI_API_KEY`, `ALLOWED_WEB_PROJECTS=demo-shop`, `CORS_ORIGINS=https://bug-investigator-mcp.vercel.app`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `VAULT_DATABASE_URL`, `VAULT_ENCRYPTION_KEYS`, `MAX_ACTIVE_POOLS=3`).
   - Confirm `GET /api/projects` returns `"public_mode": true` and `"cloud_vault_enabled": true`.

3. **Vercel (Frontend):**
   - Set **Root Directory** to `frontend` and **Framework Preset** to `Vite`.
   - Configure `VITE_API_URL`, `VITE_SUPABASE_URL`, and `VITE_SUPABASE_PUBLISHABLE_KEY` for **Production** (and **Preview** if desired).
   - Trigger a fresh deployment whenever any `VITE_*` variable changes—Vite embeds them at build time, and missing Supabase variables will omit the auth UI during bundling.

---

## Cloud Vault Constraints & Roadmap

- **Current cloud vault limits:** Max 5 saved projects per account; slugs must match `^[a-z0-9][a-z0-9-]{1,40}$` (`demo-shop` is reserved); logs accept Render service IDs (`srv-...`) only; databases accept publicly reachable PostgreSQL or MySQL URIs only.
- **Planned:**
  - Persist private investigation reports directly into `public.user_reports` from isolated cloud sessions.
  - Add dedicated unit tests covering encryption `(user_id, field)` binding, SSRF rejection cases, and `401` auth enforcement (`tests/test_vault_security.py`).
  - Optional Demo Replay Mode for offline walkthroughs.