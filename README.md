# Bug Investigator MCP

![CI](https://github.com/SheelShende/bug-investigator-mcp/actions/workflows/ci.yml/badge.svg)

A multi-project production bug investigation agent built on the **Model Context Protocol (MCP)**. It connects **Gemini** (`gemini-3.5-flash-lite`) to three isolated, read-only `stdio` MCP servers—logs, GitHub, and SQL databases—and streams tool calls, diffs, query tables, and post-mortem reports live over Server-Sent Events (SSE) into an **Obsidian Precision** SRE incident console.

* **Backend API (Render):** https://bug-investigator-mcp.onrender.com/api/health
* **Source:** https://github.com/SheelShende/bug-investigator-mcp

> The public deployment typically locks traffic to the synthetic `demo-shop` profile via `ALLOWED_WEB_PROJECTS=demo-shop`, with full PII redaction and per-IP rate limiting enabled. Render's free tier spins down when idle, so the first request after inactivity can take ~30–50 seconds to wake up.

---

## Architecture

```mermaid
flowchart LR
    UI["React Console<br/>(Obsidian Precision)"] -->|SSE Stream / REST| API["FastAPI API<br/>(api.py + Rate Limiter)"]
    API --> Agent["Investigator Orchestrator<br/>(agent.py + Gemini)"]
    Agent -->|stdio| Logs["Logs MCP<br/>(logs_server.py)"]
    Agent -->|stdio| GH["GitHub MCP<br/>(github_server.py)"]
    Agent -->|stdio| DB["Database MCP<br/>(db_server.py)"]
    Logs --> LSrc["Local Logs / Render API"]
    GH --> GHSrc["GitHub REST API<br/>(Read-Only PAT)"]
    DB --> DBSrc["SQLite / PostgreSQL / MySQL<br/>(Read-Only Transactions)"]
```

Each project profile boots its own isolated set of three `stdio` MCP subprocesses via `AsyncExitStack` with per-project environment variable injection, keeping credentials segregated across repositories, log providers, and databases.

---

## Key Features

* **Multi-Server MCP Orchestration:** Dynamic tool routing across `logs_server.py`, `github_server.py`, and `db_server.py` managed by `agent.py` and cached per project in `api.py`.
* **Live SRE Incident Console (`frontend/`):**
  * Animated SVG MCP topology strip tracking tool counts and active server connections.
  * Real-time SSE telemetry timeline with rich renderers for log highlights, red/green commit diffs (`get_commit_diff`), and Markdown SQL data grids.
  * Rendered Markdown post-mortem report modal (`react-markdown`).
  * `Ctrl+K` Command Palette (`CommandPalette.jsx`) for switching projects, triggering incident scenarios, resetting sessions, and opening saved reports.
* **Config-Driven Multi-Project Support:** Onboard new services with zero code changes via `.env` and `projects.json` (which stores environment variable names only, never raw secrets).
* **Self-Service Onboarding (Local / Private Mode):** Built-in **Connect Project** modal (`ConnectProjectModal.jsx`) writes new secrets directly to `.env`, references them in `projects.json`, exposes existing variable *names* (never values) through `GET /api/env-keys`, and loads new credentials into `os.environ` without restarting Uvicorn. Automatically locked (`403 Forbidden`) when `ALLOWED_WEB_PROJECTS` is set.

---

## Security & Read-Only Guardrails

Every MCP layer and API endpoint enforces defense-in-depth before data reaches Gemini or the browser:

| Layer | Guardrails Enforced |
| :--- | :--- |
| **SQL Validation (`db_server.py`)** | Strips comments (`--`, `#`, `/* ... */`), rejects MySQL conditional comments (`/*!...*/`), neutralizes quoted and dollar-quoted literals, blocks multi-statement `;` chains, restricts starts to `SELECT`, `WITH`, `EXPLAIN`, `SHOW`, `DESC`, `DESCRIBE`, blocks mutating keywords, locking reads (`FOR UPDATE`/`FOR SHARE`), `REPLACE` statement syntax, and credential catalogs (`pg_shadow`, `pg_authid`, `mysql.user`). |
| **DB Read-Only & Timeouts** | **SQLite:** `?mode=ro` URI + `PRAGMA query_only = ON` + `set_progress_handler` 5s deadline. **PostgreSQL:** Pooler-safe `SET TRANSACTION READ ONLY`, `SET LOCAL statement_timeout`, `ROLLBACK`, `prepare_threshold=None`, and automatic `sslmode=require` for remote hosts. **MySQL:** `START TRANSACTION READ ONLY` in autocommit scope + `ROLLBACK`. Per-call `NullPool` isolation across projects. |
| **Output & PII Redaction** | `fetchmany(51)` cap (50 rows displayed), 200-char cell cap, 5,000-char total output cap, Markdown pipe/newline escaping, sensitive column redaction (`[REDACTED_COL]`), and email/phone/Luhn-valid card masking (`DB_REDACT_MODE=partial` or `full`). |
| **Secret Scrubbing (`logs_server.py` & `db_server.py`)** | Masks PEM private keys, Bearer tokens, JWTs (`eyJ...`), Google keys (`AIza...`), GitHub PATs (`github_pat_...`, `ghp_...`), Render API keys (`rnd_...`), `sk-...` API keys, and DB URI passwords in outputs and error messages. |
| **Safe Report Exports** | Normalizes filenames (stripping `_md.md` duplicates), blocks path traversal in both `export_markdown_report` and `GET /api/reports/{filename}`, enforces a 50,000-char limit, and scrubs secrets before writing to `reports/`. |
| **Public API Lockdown (`api.py`)** | `ALLOWED