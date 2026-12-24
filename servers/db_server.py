import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

ROOT_DIR = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT_DIR / "reports"
REPORTS_DIR.mkdir(exist_ok=True)
load_dotenv(ROOT_DIR / ".env")

mcp = MCPServer("Database-Inspector")

# --- Limits & Defaults ---
MAX_QUERY_CHARS = 8_000
MAX_ROWS = 50
MAX_CELL_CHARS = 200
MAX_CHARS = 5_000
MAX_SCHEMA_TABLES = 60
MAX_SCHEMA_COLS = 40
MAX_REPORT_CHARS = 50_000
QUERY_TIMEOUT_SEC = 5.0
QUERY_TIMEOUT_MS = int(QUERY_TIMEOUT_SEC * 1000)

ALLOWED_START_KEYWORDS = {"SELECT", "WITH", "EXPLAIN", "SHOW", "DESC", "DESCRIBE"}

FORBIDDEN_KEYWORDS = {
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE", "CREATE",
    "MERGE", "GRANT", "REVOKE", "ATTACH", "DETACH", "VACUUM", "REINDEX",
    "COPY", "CALL", "EXEC", "EXECUTE", "DO", "SET", "RESET", "LOCK", "UNLOCK",
    "INTO", "PRAGMA", "COMMENT", "RENAME", "ANALYZE", "CLUSTER", "LISTEN",
    "NOTIFY", "UNLISTEN", "PREPARE", "DEALLOCATE", "LOAD", "LOAD_FILE",
    "LOAD_EXTENSION", "SQLITE_LOAD_EXTENSION", "PG_SLEEP", "SLEEP", "BENCHMARK",
    "DBLINK", "DBLINK_EXEC", "PG_READ_FILE", "PG_READ_BINARY_FILE", "PG_LS_DIR",
    "PG_TERMINATE_BACKEND", "PG_CANCEL_BACKEND", "LO_IMPORT", "LO_EXPORT", "LO_UNLINK",
}

BLOCKED_TABLES_RE = re.compile(
    r'\b(?:"?pg_shadow"?|"?pg_authid"?|"?mysql"?\s*\.\s*"?user"?|`?mysql`?\s*\.\s*`?user`?)\b',
    re.IGNORECASE,
)
LOCKING_READ_RE = re.compile(r"\bFOR\s+(?:NO\s+KEY\s+)?(?:UPDATE|SHARE)\b", re.IGNORECASE)
REPLACE_STMT_RE = re.compile(r"\bREPLACE\b(?!\s*\()", re.IGNORECASE)
DOLLAR_TAG_RE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")

# --- Secret & PII Scrubbing ---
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

SENSITIVE_COL_RE = re.compile(
    r"(?:^|_)(?:password|passwd|pwd|secret|token|api_?key|access_?key|private_?key|"
    r"refresh_?token|session_?token|auth_?token|client_?secret|ssn|credit_?card|"
    r"card_?number|cvv|cvc|hash|salt|otp|pin_?code)(?:$|_)"
)

EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+\-]+)@([A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b")
PHONE_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s.\-]?\(?\d{2,5}\)?[\s.\-]?\d{3,5}[\s.\-]?\d{3,5}|"
    r"\(\d{3}\)[\s.\-]?\d{3}[\s.\-]?\d{4}|"
    r"\d{3}[\s.\-]\d{3}[\s.\-]\d{4})(?!\w)"
)
CARD_CANDIDATE_RE = re.compile(r"\b(?:\d{4}[\s\-]?){3}\d{1,7}\b")


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _scrub_secrets(text: str) -> str:
    cleaned = text
    for pattern, replacement in SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def _mask_pii(text: str) -> str:
    mode = os.getenv("DB_REDACT_MODE", "partial").strip().lower()

    def _mask_email(match: re.Match) -> str:
        if mode == "full":
            return "[REDACTED_EMAIL]"
        local, domain = match.group(1), match.group(2)
        keep = 2 if len(local) > 3 else 1
        return f"{local[:keep]}***@{domain}"

    def _mask_phone(match: re.Match) -> str:
        raw = match.group(0)
        if mode == "full":
            return "[REDACTED_PHONE]"
        digits = re.sub(r"\D", "", raw)
        if len(digits) < 10:
            return raw
        return f"***-{digits[-4:]}"

    def _mask_card(match: re.Match) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if not _luhn_valid(digits):
            return raw
        return "[REDACTED_CARD]" if mode == "full" else f"****-****-****-{digits[-4:]}"

    out = CARD_CANDIDATE_RE.sub(_mask_card, text)
    out = EMAIL_RE.sub(_mask_email, out)
    out = PHONE_RE.sub(_mask_phone, out)
    return out


def _is_sensitive_column(col_name: str) -> bool:
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", col_name).lower()
    return bool(SENSITIVE_COL_RE.search(snake))


def _format_cell(col_name: str, value) -> str:
    if value is None:
        return "NULL"
    if _is_sensitive_column(col_name):
        return "[REDACTED_COL]"
    text = str(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    text = _mask_pii(_scrub_secrets(text))
    if len(text) > MAX_CELL_CHARS:
        return text[:MAX_CELL_CHARS] + "..."
    return text


def _truncate_output(text: str) -> str:
    safe = _scrub_secrets(text)
    if len(safe) <= MAX_CHARS:
        return safe
    return safe[:MAX_CHARS] + "\n... [output truncated to protect context window]"


# --- SQL Safety Scanner ---

def _scan_sql(sql: str) -> tuple[str, str, str | None]:
    """
    Returns (keyword_sql, ident_sql, error):
      - keyword_sql: comments, string literals, and quoted identifiers blanked for keyword/semicolon checks.
      - ident_sql: comments and string literals blanked, keeping identifier text to block credential catalogs.
    """
    kw_out: list[str] = []
    id_out: list[str] = []
    i = 0
    n = len(sql)

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        # Line comment: --
        if ch == "-" and nxt == "-":
            end = sql.find("\n", i + 2)
            kw_out.append(" ")
            id_out.append(" ")
            i = n if end == -1 else end + 1
            continue

        # MySQL line comment: #
        if ch == "#":
            end = sql.find("\n", i + 1)
            kw_out.append(" ")
            id_out.append(" ")
            i = n if end == -1 else end + 1
            continue

        # Block comment: /* ... */ (reject MySQL executable /*! ... */)
        if ch == "/" and nxt == "*":
            if i + 2 < n and sql[i + 2] == "!":
                return "", "", "Error: Conditional SQL comments (/*! ... */) are not permitted."
            end = sql.find("*/", i + 2)
            if end == -1:
                return "", "", "Error: Unterminated SQL block comment."
            kw_out.append(" ")
            id_out.append(" ")
            i = end + 2
            continue

        # Single-quoted string literal
        if ch == "'":
            j = i + 1
            closed = False
            while j < n:
                if sql[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    closed = True
                    j += 1
                    break
                j += 1
            if not closed:
                return "", "", "Error: Unterminated string literal in SQL query."
            kw_out.append(" '' ")
            id_out.append(" '' ")
            i = j
            continue

        # Postgres dollar-quoted string literal: $$...$$ or $tag$...$tag$
        if ch == "$":
            tag_match = DOLLAR_TAG_RE.match(sql, i)
            if tag_match:
                tag = tag_match.group(0)
                end = sql.find(tag, i + len(tag))
                if end == -1:
                    return "", "", "Error: Unterminated dollar-quoted string literal."
                kw_out.append(" '' ")
                id_out.append(" '' ")
                i = end + len(tag)
                continue

        # Double-quoted or backtick-quoted identifier
        if ch in {'"', "`"}:
            quote = ch
            j = i + 1
            closed = False
            while j < n:
                if sql[j] == quote:
                    if j + 1 < n and sql[j + 1] == quote:
                        j += 2
                        continue
                    closed = True
                    j += 1
                    break
                j += 1
            if not closed:
                return "", "", f"Error: Unterminated quoted identifier ({quote}) in SQL query."
            kw_out.append(" IDENT ")
            id_out.append(sql[i:j])
            i = j
            continue

        kw_out.append(ch)
        id_out.append(ch)
        i += 1

    return "".join(kw_out), "".join(id_out), None


def _validate_read_only_sql(raw_query: str) -> tuple[str | None, str | None]:
    sql = raw_query.strip()
    if not sql:
        return None, "Error: Please provide a non-empty SQL query."
    if len(sql) > MAX_QUERY_CHARS:
        return None, f"Error: Query exceeds maximum allowed length ({MAX_QUERY_CHARS} chars)."

    kw_sql, id_sql, scan_err = _scan_sql(sql)
    if scan_err:
        return None, scan_err

    stripped_kw = kw_sql.strip()
    if not stripped_kw:
        return None, "Error: Query contains no executable SQL statement."

    # Allow at most one trailing semicolon
    if stripped_kw.endswith(";"):
        stripped_kw = stripped_kw[:-1].rstrip()
    if ";" in stripped_kw:
        return None, "Error: Multiple SQL statements (semicolons) are not permitted."

    first_match = re.match(r"([A-Za-z]+)", stripped_kw)
    if not first_match or first_match.group(1).upper() not in ALLOWED_START_KEYWORDS:
        allowed_list = ", ".join(sorted(ALLOWED_START_KEYWORDS))
        return None, f"Error: Only read-only queries ({allowed_list}) are permitted."

    tokens = {t.upper() for t in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", stripped_kw)}
    blocked = sorted(tokens & FORBIDDEN_KEYWORDS)
    if blocked:
        return None, f"Error: Forbidden keyword(s) in read-only mode: {', '.join(blocked)}."

    if LOCKING_READ_RE.search(stripped_kw):
        return None, "Error: Locking reads (FOR UPDATE / FOR SHARE) are not permitted."

    if REPLACE_STMT_RE.search(stripped_kw):
        return None, "Error: REPLACE statement syntax is not permitted."

    if BLOCKED_TABLES_RE.search(id_sql):
        return None, "Error: Direct access to authentication/credential system tables is blocked."

    # Strip a single trailing semicolon before sending to DB
    cleaned = sql[:-1].rstrip() if sql.endswith(";") else sql
    return cleaned, None


# --- Engine Setup (Per-Call NullPool for Safe Multi-Project Switching) ---

def _normalize_db_url(raw_url: str) -> tuple[str, str]:
    parsed = urlparse(raw_url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()

    if scheme in {"postgres", "postgresql"}:
        new_scheme = "postgresql+psycopg"
        params = dict(parse_qsl(parsed.query, keep_blank_values=True))
        if "sslmode" not in params and host not in {"localhost", "127.0.0.1", "::1"}:
            params["sslmode"] = "require"
        normalized = urlunparse(parsed._replace(scheme=new_scheme, query=urlencode(params)))
        return "postgresql", normalized

    if scheme.startswith("postgresql+"):
        return "postgresql", raw_url.strip()

    if scheme == "mysql":
        normalized = urlunparse(parsed._replace(scheme="mysql+pymysql"))
        return "mysql", normalized

    if scheme.startswith("mysql+"):
        return "mysql", raw_url.strip()

    if scheme == "sqlite":
        return "sqlite", raw_url.strip()

    return scheme, raw_url.strip()


def _resolve_sqlite_path() -> Path:
    raw = os.getenv("ACTIVE_DB_TARGET", "data/sample.db").strip()
    path = Path(raw)
    return path if path.is_absolute() else (ROOT_DIR / path).resolve()


def _sqlite_read_only_creator(db_path: Path):
    def _connect() -> sqlite3.Connection:
        if not db_path.exists():
            raise FileNotFoundError(f"SQLite database not found: {db_path.name}")
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0, check_same_thread=False)
        conn.execute("PRAGMA query_only = ON;")
        return conn
    return _connect


def _create_read_only_engine():
    db_url = os.getenv("ACTIVE_DB_URL", "").strip()
    db_type = os.getenv("ACTIVE_DB_TYPE", "sqlite").strip().lower()

    if db_url:
        dialect, normalized = _normalize_db_url(db_url)
        if dialect == "postgresql":
            engine = create_engine(
                normalized,
                poolclass=NullPool,
                connect_args={
                    "connect_timeout": 8,
                    "prepare_threshold": None,  # safe behind Supavisor / PgBouncer
                },
            )
            return dialect, engine
        if dialect == "mysql":
            engine = create_engine(
                normalized,
                poolclass=NullPool,
                connect_args={
                    "connect_timeout": 8,
                    "read_timeout": int(QUERY_TIMEOUT_SEC) + 2,
                    "write_timeout": 5,
                },
            )
            return dialect, engine
        if dialect == "sqlite":
            return "sqlite", create_engine(normalized, poolclass=NullPool)
        raise ValueError(f"Unsupported database dialect '{dialect}'.")

    if db_type == "sqlite":
        db_path = _resolve_sqlite_path()
        engine = create_engine(
            "sqlite://",
            creator=_sqlite_read_only_creator(db_path),
            poolclass=NullPool,
        )
        return "sqlite", engine

    raise RuntimeError(
        f"ACTIVE_DB_URL is not set for database type '{db_type}'. Check .env and projects.json."
    )


def _attach_sqlite_deadline(raw_conn: sqlite3.Connection, timeout_sec: float) -> None:
    deadline = time.monotonic() + timeout_sec

    def _abort_if_late() -> int:
        return 1 if time.monotonic() > deadline else 0

    raw_conn.set_progress_handler(_abort_if_late, 10_000)


def _build_schema_overview() -> str:
    engine = None
    try:
        dialect, engine = _create_read_only_engine()
        schema_arg = os.getenv("DB_SCHEMA", "public").strip() if dialect == "postgresql" else None

        with engine.connect() as conn:
            insp = inspect(conn)
            table_names = sorted(insp.get_table_names(schema=schema_arg))
            total_tables = len(table_names)
            shown_tables = table_names[:MAX_SCHEMA_TABLES]

            lines = [
                f"Database Dialect: {dialect}",
                f"Tables ({total_tables} total):",
            ]
            for tbl in shown_tables:
                cols = insp.get_columns(tbl, schema=schema_arg)
                col_desc = ", ".join(
                    f"{c['name']} ({c['type']})" for c in cols[:MAX_SCHEMA_COLS]
                )
                if len(cols) > MAX_SCHEMA_COLS:
                    col_desc += f", ... (+{len(cols) - MAX_SCHEMA_COLS} more)"
                lines.append(f"- {tbl}: {col_desc}")

            if total_tables > MAX_SCHEMA_TABLES:
                lines.append(f"... ({total_tables - MAX_SCHEMA_TABLES} additional tables omitted)")

            return _truncate_output("\n".join(lines))
    except Exception as e:
        return f"Schema overview error: {_scrub_secrets(str(e))}"
    finally:
        if engine is not None:
            engine.dispose()


def _safe_report_path(filename: str) -> Path:
    raw_name = Path(filename.replace("\\", "/")).name.strip()
    stem = re.sub(r"(\.md|_md)+$", "", raw_name, flags=re.IGNORECASE)
    clean_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", stem).strip("._-")
    if not clean_stem:
        raise ValueError("Invalid report filename.")
    clean_stem = clean_stem[:80]
    target = (REPORTS_DIR / f"{clean_stem}.md").resolve()
    if REPORTS_DIR.resolve() not in target.parents:
        raise ValueError("Report path escapes reports directory.")
    return target


# --- MCP Resource & Tools ---

@mcp.resource("schema://overview")
def schema_overview_resource() -> str:
    """Returns a concise overview of tables and columns in the active database."""
    return _build_schema_overview()


@mcp.tool()
def get_schema_overview() -> str:
    """Returns the database dialect, tables, and column definitions for the active project."""
    return _build_schema_overview()


@mcp.tool()
def run_read_only_query(query: str) -> str:
    """Executes a strictly read-only SQL query and returns a masked Markdown table."""
    cleaned_sql, err = _validate_read_only_sql(query)
    if err or not cleaned_sql:
        return err or "Error: Invalid SQL query."

    engine = None
    try:
        dialect, engine = _create_read_only_engine()

        if dialect == "postgresql":
            with engine.connect() as conn:
                try:
                    conn.exec_driver_sql("SET TRANSACTION READ ONLY")
                    conn.exec_driver_sql(f"SET LOCAL statement_timeout = '{QUERY_TIMEOUT_MS}ms'")
                    result = conn.exec_driver_sql(cleaned_sql)
                    columns = list(result.keys()) if result.returns_rows else []
                    rows = result.fetchmany(MAX_ROWS + 1) if result.returns_rows else []
                finally:
                    conn.rollback()

        elif dialect == "mysql":
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.exec_driver_sql("START TRANSACTION READ ONLY")
                try:
                    result = conn.exec_driver_sql(cleaned_sql)
                    columns = list(result.keys()) if result.returns_rows else []
                    rows = result.fetchmany(MAX_ROWS + 1) if result.returns_rows else []
                finally:
                    try:
                        conn.exec_driver_sql("ROLLBACK")
                    except SQLAlchemyError:
                        pass

        else:  # sqlite
            with engine.connect() as conn:
                raw_conn = conn.connection.driver_connection
                if isinstance(raw_conn, sqlite3.Connection):
                    _attach_sqlite_deadline(raw_conn, QUERY_TIMEOUT_SEC)
                try:
                    result = conn.exec_driver_sql(cleaned_sql)
                    columns = list(result.keys()) if result.returns_rows else []
                    rows = result.fetchmany(MAX_ROWS + 1) if result.returns_rows else []
                finally:
                    if isinstance(raw_conn, sqlite3.Connection):
                        raw_conn.set_progress_handler(None, 0)
                    conn.rollback()

        if not columns:
            return "Query executed with no result set."
        if not rows:
            return "Query returned 0 rows."

        truncated = len(rows) > MAX_ROWS
        display_rows = rows[:MAX_ROWS]

        header = "| " + " | ".join(_format_cell("__header__", c) for c in columns) + " |"
        sep = "| " + " | ".join("---" for _ in columns) + " |"
        body = [
            "| " + " | ".join(_format_cell(col, val) for col, val in zip(columns, row)) + " |"
            for row in display_rows
        ]

        footer = (
            f"\nShowing first {MAX_ROWS} rows (truncated). Refine with WHERE or LIMIT."
            if truncated
            else f"\n({len(display_rows)} row{'s' if len(display_rows) != 1 else ''} returned; READ-ONLY)"
        )
        return _truncate_output("\n".join([header, sep, *body]) + "\n" + footer)

    except Exception as e:
        msg = _scrub_secrets(str(e))
        if "interrupted" in msg.lower():
            return f"Error: Query aborted after exceeding the {QUERY_TIMEOUT_SEC:.0f}s safety timeout."
        return f"Query error: {msg}"
    finally:
        if engine is not None:
            engine.dispose()


@mcp.tool()
def export_markdown_report(filename: str, content: str) -> str:
    """Saves a secret-scrubbed Markdown investigation report into the reports/ directory."""
    if not content.strip():
        return "Error: Report content cannot be empty."
    if len(content) > MAX_REPORT_CHARS:
        return f"Error: Report exceeds maximum allowed size ({MAX_REPORT_CHARS} chars)."

    try:
        target = _safe_report_path(filename)
        safe_content = _scrub_secrets(content)
        target.write_text(safe_content, encoding="utf-8")
        return f"Report saved successfully to reports/{target.name} ({len(safe_content)} chars)."
    except Exception as e:
        return f"Error saving report: {_scrub_secrets(str(e))}"


if __name__ == "__main__":
    mcp.run()