import re
import os
from pathlib import Path
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("Logs-Inspector")

ROOT_DIR = Path(__file__).resolve().parent.parent
_raw_log = os.getenv("ACTIVE_LOG_TARGET", "data/prod.log")
LOG_FILE = Path(_raw_log) if Path(_raw_log).is_absolute() else (ROOT_DIR / _raw_log).resolve()
MAX_CHARS = 4000
TIMESTAMP_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\b")


def _parse_log_entries() -> list[str]:
    """Groups timestamped log lines together with any following traceback lines."""
    if not LOG_FILE.exists():
        return []

    entries: list[str] = []
    current: list[str] = []

    for line in LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        if TIMESTAMP_PATTERN.match(line):
            if current:
                entries.append("\n".join(current))
            current = [line]
        elif current:
            current.append(line)

    if current:
        entries.append("\n".join(current))
    return entries


def _truncate(text: str) -> str:
    if len(text) <= MAX_CHARS:
        return text
    return text[:MAX_CHARS] + "\n... [output truncated to protect context window]"


@mcp.tool()
def get_log_stats() -> str:
    """Returns counts of INFO, WARNING, and ERROR entries in the production log."""
    entries = _parse_log_entries()
    if not entries:
        return f"Log file is empty or missing at {LOG_FILE}."

    counts = {"INFO": 0, "WARNING": 0, "ERROR": 0, "CRITICAL": 0}
    for entry in entries:
        first_line = entry.splitlines()[0]
        for level in counts:
            if f" {level} " in first_line:
                counts[level] += 1
                break

    return (
        f"Log file: {LOG_FILE.name} ({len(entries)} total entries)\n"
        f"INFO: {counts['INFO']} | WARNING: {counts['WARNING']} | "
        f"ERROR: {counts['ERROR']} | CRITICAL: {counts['CRITICAL']}"
    )


@mcp.tool()
def get_recent_errors(limit: int = 5) -> str:
    """Returns the most recent ERROR or CRITICAL log entries with full tracebacks."""
    entries = _parse_log_entries()
    errors = [
        e for e in entries
        if " ERROR " in e.splitlines()[0] or " CRITICAL " in e.splitlines()[0]
    ]
    if not errors:
        return "No ERROR or CRITICAL entries found in the logs."

    recent = errors[-min(max(limit, 1), 20):]
    return _truncate("\n---\n".join(recent))


@mcp.tool()
def search_logs(keyword: str, max_matches: int = 10) -> str:
    """Searches all log entries (including tracebacks) for a keyword (case-insensitive)."""
    if not keyword.strip():
        return "Error: Please provide a non-empty search keyword."

    entries = _parse_log_entries()
    needle = keyword.lower()
    matches = [e for e in entries if needle in e.lower()]

    if not matches:
        return f"No log entries matched '{keyword}'."

    limited = matches[-min(max(max_matches, 1), 20):]
    return _truncate(
        f"Found {len(matches)} match(es) (showing latest {len(limited)}):\n---\n"
        + "\n---\n".join(limited)
    )


if __name__ == "__main__":
    mcp.run()