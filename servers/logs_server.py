import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
import httpx
from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

mcp = MCPServer("Logs-Inspector")

RENDER_API = "https://api.render.com/v1"
MAX_CHARS = 5000
TIMESTAMP_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\b")

SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\b(eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,})\b"), "[REDACTED_JWT]"),
    (re.compile(r"\b(AIza[0-9A-Za-z\-_]{20,})\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\b(github_pat_[A-Za-z0-9_]+|ghp_[A-Za-z0-9]+)\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\b(rnd_[A-Za-z0-9]+)\b"), "[REDACTED_RENDER_KEY]"),
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{20,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(://[^:\s/]+:)([^@\s/]+)(@)"), r"\1[REDACTED]\3"),
]

_cached_owner_id: str | None = None


def _get_provider() -> str:
    return os.getenv("ACTIVE_LOG_PROVIDER", "file").strip().lower()


def _get_log_file() -> Path:
    raw = os.getenv("ACTIVE_LOG_TARGET", "data/prod.log").strip()
    path = Path(raw)
    return path if path.is_absolute() else (ROOT_DIR / path).resolve()


def _get_render_config() -> tuple[str | None, str | None, str | None]:
    service_id = os.getenv("ACTIVE_LOG_TARGET", "").strip()
    api_key = (
        os.getenv("ACTIVE_LOG_API_KEY", "").strip()
        or os.getenv("RENDER_API_KEY", "").strip()
    )
    if not api_key:
        return None, None, "Error: Missing Render API key. Set RENDER_API_KEY in .env."
    if not service_id or service_id.startswith("srv-xxxx"):
        return None, None, "Error: Invalid Render service ID in projects.json (expected 'srv-...')."
    return service_id, api_key, None


def _render_headers(api_key: str) -> dict[str, str]:
    return {
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
    }


def _scrub_secrets(text: str) -> str:
    cleaned = text
    for pattern, replacement in SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def _truncate(text: str) -> str:
    safe = _scrub_secrets(text)
    if len(safe) <= MAX_CHARS:
        return safe
    return safe[:MAX_CHARS] + "\n... [output truncated to protect context window]"


# --- Local File Helpers ---

def _parse_local_entries() -> list[str]:
    """Groups timestamped log lines together with any following traceback lines."""
    log_file = _get_log_file()
    if not log_file.exists():
        return []

    entries: list[str] = []
    current: list[str] = []

    for line in log_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if TIMESTAMP_PATTERN.match(line):
            if current:
                entries.append("\n".join(current))
            current = [line]
        elif current:
            current.append(line)

    if current:
        entries.append("\n".join(current))
    return entries


# --- Render API Helpers ---

async def _resolve_render_owner_id(
    client: httpx.AsyncClient, service_id: str
) -> tuple[str | None, str | None]:
    global _cached_owner_id
    if _cached_owner_id:
        return _cached_owner_id, None

    env_owner = (
        os.getenv("ACTIVE_LOG_OWNER_ID", "").strip()
        or os.getenv("RENDER_OWNER_ID", "").strip()
    )
    if env_owner:
        _cached_owner_id = env_owner
        return _cached_owner_id, None

    resp = await client.get(f"{RENDER_API}/services/{service_id}")
    if resp.status_code != 200:
        return None, f"Render API Error ({resp.status_code}) retrieving service {service_id}: {resp.text[:300]}"

    owner_id = resp.json().get("ownerId", "").strip()
    if not owner_id:
        return None, f"Render API returned no ownerId for service {service_id}. Set RENDER_OWNER_ID in .env."

    _cached_owner_id = owner_id
    return owner_id, None


async def _fetch_render_logs(
    limit: int = 50,
    hours_back: int = 24,
    levels: list[str] | None = None,
    text_query: str | None = None,
) -> tuple[list[dict] | None, str | None]:
    service_id, api_key, err = _get_render_config()
    if err or not service_id or not api_key:
        return None, err

    clamped_limit = min(max(limit, 1), 100)
    clamped_hours = min(max(hours_back, 1), 168)
    start_time = (
        datetime.now(timezone.utc) - timedelta(hours=clamped_hours)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        async with httpx.AsyncClient(
            headers=_render_headers(api_key),
            timeout=20.0,
            follow_redirects=True,
        ) as client:
            owner_id, owner_err = await _resolve_render_owner_id(client, service_id)
            if owner_err or not owner_id:
                return None, owner_err

            params: list[tuple[str, str]] = [
                ("ownerId", owner_id),
                ("resource", service_id),
                ("direction", "backward"),
                ("limit", str(clamped_limit)),
                ("startTime", start_time),
            ]
            if levels:
                for lvl in levels:
                    params.append(("level", lvl))
            if text_query:
                params.append(("text", text_query))

            resp = await client.get(f"{RENDER_API}/logs", params=params)
            if resp.status_code == 401:
                return None, "Render API Error (401): Invalid or expired RENDER_API_KEY."
            if resp.status_code == 403:
                return None, f"Render API Error (403): Token lacks read scope for logs/services. {resp.text[:250]}"
            if resp.status_code != 200:
                return None, f"Render API Error ({resp.status_code}): {resp.text[:300]}"

            logs = resp.json().get("logs", [])
            # Reverse so entries read chronologically (oldest -> newest)
            logs.reverse()
            return logs, None
    except httpx.HTTPError as e:
        return None, f"Network error contacting Render API ({type(e).__name__}): {e}"


def _extract_label(item: dict, name: str, default: str = "") -> str:
    for lbl in item.get("labels", []):
        if lbl.get("name") == name:
            return str(lbl.get("value", default))
    return default


def _format_render_logs(logs: list[dict]) -> str:
    lines = []
    for item in logs:
        ts = item.get("timestamp", "")
        level = _extract_label(item, "level", "info").upper()
        log_type = _extract_label(item, "type", "app")
        msg = str(item.get("message", "")).rstrip()
        lines.append(f"{ts} [{level}][{log_type}] {msg}")
    return "\n".join(lines)


# --- MCP Tools ---

@mcp.tool()
async def get_log_stats(hours_back: int = 24) -> str:
    """Returns log level counts for the active project (local file or Render service)."""
    if _get_provider() == "render":
        logs, err = await _fetch_render_logs(limit=100, hours_back=hours_back)
        if err:
            return err
        if not logs:
            return f"No Render logs found in the last {hours_back} hour(s) for {os.getenv('ACTIVE_LOG_TARGET')}."

        counts = {"INFO": 0, "WARNING": 0, "ERROR": 0, "CRITICAL": 0, "OTHER": 0}
        for item in logs:
            lvl = _extract_label(item, "level", "info").upper()
            if lvl in counts:
                counts[lvl] += 1
            elif lvl in {"ALERT", "EMERGENCY"}:
                counts["CRITICAL"] += 1
            else:
                counts["OTHER"] += 1

        return (
            f"Render Service: {os.getenv('ACTIVE_LOG_TARGET')} "
            f"(latest {len(logs)} entries in last {hours_back}h)\n"
            f"INFO: {counts['INFO']} | WARNING: {counts['WARNING']} | "
            f"ERROR: {counts['ERROR']} | CRITICAL: {counts['CRITICAL']} | OTHER: {counts['OTHER']}"
        )

    entries = _parse_local_entries()
    log_file = _get_log_file()
    if not entries:
        return f"Log file is empty or missing at {log_file}."

    counts = {"INFO": 0, "WARNING": 0, "ERROR": 0, "CRITICAL": 0}
    for entry in entries:
        first_line = entry.splitlines()[0]
        for level in counts:
            if f" {level} " in first_line:
                counts[level] += 1
                break

    return (
        f"Log file: {log_file.name} ({len(entries)} total entries)\n"
        f"INFO: {counts['INFO']} | WARNING: {counts['WARNING']} | "
        f"ERROR: {counts['ERROR']} | CRITICAL: {counts['CRITICAL']}"
    )


@mcp.tool()
async def get_recent_logs(limit: int = 30, hours_back: int = 24) -> str:
    """Returns the most recent log entries regardless of severity level."""
    clamped = min(max(limit, 1), 100)

    if _get_provider() == "render":
        logs, err = await _fetch_render_logs(limit=clamped, hours_back=hours_back)
        if err:
            return err
        if not logs:
            return f"No Render logs found in the last {hours_back} hour(s)."
        return _truncate(_format_render_logs(logs))

    entries = _parse_local_entries()
    if not entries:
        return f"Log file is empty or missing at {_get_log_file()}."
    return _truncate("\n---\n".join(entries[-clamped:]))


@mcp.tool()
async def get_recent_errors(limit: int = 15, hours_back: int = 24) -> str:
    """Returns recent ERROR/CRITICAL entries (and tracebacks) from logs."""
    clamped = min(max(limit, 1), 50)

    if _get_provider() == "render":
        logs, err = await _fetch_render_logs(
            limit=clamped,
            hours_back=hours_back,
            levels=["error", "critical", "alert", "emergency"],
        )
        if err:
            return err
        if logs:
            return _truncate(_format_render_logs(logs))

        # Fallback: scan latest 100 logs for unstructured tracebacks / 500s
        recent_all, err2 = await _fetch_render_logs(limit=100, hours_back=hours_back)
        if err2:
            return err2
        if not recent_all:
            return f"No Render logs found in the last {hours_back} hour(s)."

        err_regex = re.compile(r"(error|exception|traceback|critical|status=5\d\d|\b50[0-4]\b)", re.IGNORECASE)
        matched = [item for item in recent_all if err_regex.search(str(item.get("message", "")))]
        if not matched:
            return f"No error-level logs or tracebacks found in the last {hours_back} hour(s)."
        return _truncate(_format_render_logs(matched[-clamped:]))

    entries = _parse_local_entries()
    errors = [
        e for e in entries
        if " ERROR " in e.splitlines()[0] or " CRITICAL " in e.splitlines()[0]
    ]
    if not errors:
        return "No ERROR or CRITICAL entries found in the logs."

    return _truncate("\n---\n".join(errors[-clamped:]))


@mcp.tool()
async def search_logs(keyword: str, max_matches: int = 20, hours_back: int = 24) -> str:
    """Searches logs for a keyword or pattern (case-insensitive for local files, wildcard/regex on Render)."""
    if not keyword.strip():
        return "Error: Please provide a non-empty search keyword."

    clamped = min(max(max_matches, 1), 50)

    if _get_provider() == "render":
        logs, err = await _fetch_render_logs(
            limit=clamped,
            hours_back=hours_back,
            text_query=keyword.strip(),
        )
        if err:
            return err
        if not logs:
            return f"No Render logs matched '{keyword}' in the last {hours_back} hour(s)."
        return _truncate(
            f"Found {len(logs)} Render log match(es) for '{keyword}':\n"
            + _format_render_logs(logs)
        )

    entries = _parse_local_entries()
    needle = keyword.lower()
    matches = [e for e in entries if needle in e.lower()]

    if not matches:
        return f"No log entries matched '{keyword}'."

    limited = matches[-clamped:]
    return _truncate(
        f"Found {len(matches)} match(es) (showing latest {len(limited)}):\n---\n"
        + "\n---\n".join(limited)
    )


if __name__ == "__main__":
    mcp.run()