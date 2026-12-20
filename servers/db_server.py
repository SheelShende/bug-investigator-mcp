import os
import re
import sqlite3
from pathlib import Path
from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

mcp = MCPServer("DB-Inspector")

REPORTS_DIR = ROOT_DIR / "reports"
REPORTS_DIR.mkdir(exist_ok=True)

MAX_ROWS = 100
MAX_CHARS = 5000
MAX_OVERVIEW_TABLES = 40

ALLOWED_START = {"SELECT", "WITH", "EXPLAIN", "SHOW", "DESCRIBE", "DESC"}
FORBIDDEN_PATTERN = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|MERGE|"
    r"GRANT|REVOKE|ATTACH|DETACH|PRAGMA|VACUUM|COPY|CALL|EXEC|EXECUTE|INTO\s+OUTFILE"
    r")\b",
    re.IGNORECASE,
)

_engine: Engine | None = None


def _normalize_url(url: str) -> str:
    """Maps generic DB URLs to modern Python drivers automatically."""
    url = url.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    if url.startswith("mysql://"):
        return "mysql+pymysql://" + url[len("mysql://"):]
    if url.startswith("mariadb://"):
        return "mariadb+pymysql://" + url[len("mariadb://"):]
    return url


def _get_engine() -> Engine:
    """Lazily creates and caches a SQLAlchemy Engine for any supported SQL database."""
    global _engine
    if _engine is not None:
        return _engine

    raw_url = os.getenv("ACTIVE_DB_URL", "").strip() or os.getenv("DATABASE_URL", "").strip()
    db_type = os.getenv("ACTIVE_DB_TYPE", "sqlite").strip().lower()

    if raw_url:
        normalized = _normalize_url(raw_url)
        _engine = create_engine(normalized, pool_pre_ping=True)
        return _engine

    if db_type == "sqlite":
        raw_target = os.getenv("ACTIVE_DB_TARGET", "data/sample.db").strip()
        db_path = Path(raw_target)
        if not db_path.is_absolute():
            db_path = (ROOT_DIR / db_path).resolve()
        if not db_path.exists():
            raise FileNotFoundError(f"SQLite database file not found at {db_path}")

        # Open SQLite strictly read-only at the OS/driver level (Windows-safe URI)
        ro_uri = f"{db_path.as_uri()}?mode=ro"
        _engine = create_engine(
            "sqlite://",
            creator=lambda: sqlite3.connect(ro_uri, uri=True),
        )
        return _engine

    raise ValueError(
        f"ACTIVE_DB_TYPE is '{db_type}', but no ACTIVE_DB_URL was provided. "
        "Set db_url_env in projects.json and add the connection string to .env."
    )


def _strip_sql_comments(sql: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    no_line = re.sub(r"--[^\n]*", " ", no_block)
    return no_line.strip()


def _validate_read_only_sql(sql: str) -> tuple[str | None, str | None]:
    cleaned = _strip_sql_comments(sql)
    if not cleaned:
        return None, "Error: Empty SQL query."

    # Allow one optional trailing semicolon, block stacked statements
    without_trailing = cleaned.rstrip(";").strip()
    if ";" in without_trailing:
        return None, "Error: Multiple SQL statements are not permitted."

    first_token = without_trailing.split(None, 1)[0].upper()
    if first_token not in ALLOWED_START:
        return (
            None,
            f"Error: Only read-only queries ({', '.join(sorted(ALLOWED_START))}) are permitted.",
        )

    match = FORBIDDEN_PATTERN.search(without_trailing)
    if match:
        return None, f"Error: Forbidden SQL keyword '{match.group(0).upper()}' detected."

    return without_trailing, None


def _truncate(text_out: str) -> str:
    if len(text_out) <= MAX_CHARS:
        return text_out
    return text_out[:MAX_CHARS] + "\n... [output truncated to protect context window]"


def _format_table(columns: list[str], rows: list[tuple]) -> str:
    if not rows:
        return "Query succeeded (0 rows returned)."

    str_rows = [[str(v) if v is not None else "NULL" for v in row] for row in rows]
    widths = [
        min(40, max(len(col), *(len(r[i]) for r in str_rows)))
        for i, col in enumerate(columns)
    ]

    def fmt_row(vals: list[str]) -> str:
        clipped = [
            (v[: w - 1] + "…" if len(v) > w else v).ljust(w)
            for v, w in zip(vals, widths)
        ]
        return "| " + " | ".join(clipped) + " |"

    header = fmt_row(columns)
    sep = "|-" + "-|-".join("-" * w for w in widths) + "-|"
    body = [fmt_row(r) for r in str_rows]
    return "\n".join([header, sep, *body])


@mcp.resource("schema://overview")
def get_schema_overview() -> str:
    """Returns a dialect-aware overview of tables and columns in the active database."""
    try:
        engine = _get_engine()
        inspector = inspect(engine)
        dialect = engine.dialect.name
        tables = inspector.get_table_names()

        if not tables:
            return f"Connected to {dialect} database, but no tables were found in the default schema."

        lines = [f"Database Dialect: {dialect}", f"Tables ({len(tables)} total):"]
        for table in tables[:MAX_OVERVIEW_TABLES]:
            cols = inspector.get_columns(table)
            col_summary = ", ".join(f"{c['name']} ({c['type']})" for c in cols)
            lines.append(f"- {table}: {col_summary}")

        if len(tables) > MAX_OVERVIEW_TABLES:
            lines.append(f"... and {len(tables) - MAX_OVERVIEW_TABLES} more tables (use list_tables).")

        return _truncate("\n".join(lines))
    except Exception as e:
        return f"Schema overview error: {e}"


@mcp.tool()
def list_tables(schema: str = "") -> str:
    """Lists all tables (and views) in the active database or a specific schema."""
    try:
        engine = _get_engine()
        inspector = inspect(engine)
        target_schema = schema.strip() or None
        tables = inspector.get_table_names(schema=target_schema)
        views = inspector.get_view_names(schema=target_schema)

        parts = [f"Dialect: {engine.dialect.name} | Schema: {target_schema or '(default)'}"]
        parts.append("Tables: " + (", ".join(tables) if tables else "(none)"))
        if views:
            parts.append("Views: " + ", ".join(views))
        return "\n".join(parts)
    except Exception as e:
        return f"Error listing tables: {e}"


@mcp.tool()
def describe_table(table_name: str, schema: str = "") -> str:
    """Returns columns, types, nullability, primary keys, and foreign keys for a table."""
    clean_table = table_name.strip()
    if not clean_table:
        return "Error: Please provide a table name."

    try:
        engine = _get_engine()
        inspector = inspect(engine)
        target_schema = schema.strip() or None

        available = inspector.get_table_names(schema=target_schema)
        if clean_table not in available:
            return (
                f"Error: Table '{clean_table}' not found in schema '{target_schema or 'default'}'. "
                f"Available tables: {', '.join(available[:30])}"
            )

        columns = inspector.get_columns(clean_table, schema=target_schema)
        pk_cols = set(inspector.get_pk_constraint(clean_table, schema=target_schema).get("constrained_columns", []))
        fks = inspector.get_foreign_keys(clean_table, schema=target_schema)

        lines = [f"Table: {clean_table} (dialect: {engine.dialect.name})"]
        lines.append("Columns:")
        for col in columns:
            pk_flag = " [PK]" if col["name"] in pk_cols else ""
            null_flag = "NULL" if col.get("nullable", True) else "NOT NULL"
            default = f" DEFAULT {col['default']}" if col.get("default") is not None else ""
            lines.append(f"  - {col['name']}: {col['type']} {null_flag}{default}{pk_flag}")

        if fks:
            lines.append("Foreign Keys:")
            for fk in fks:
                src = ", ".join(fk.get("constrained_columns", []))
                ref_tbl = fk.get("referred_table", "")
                ref_cols = ", ".join(fk.get("referred_columns", []))
                lines.append(f"  - ({src}) -> {ref_tbl}({ref_cols})")

        return "\n".join(lines)
    except Exception as e:
        return f"Error describing table '{clean_table}': {e}"


@mcp.tool()
def run_read_only_query(sql: str) -> str:
    """Executes a strictly read-only SQL query against the active database (max 100 rows)."""
    clean_sql, err = _validate_read_only_sql(sql)
    if err or not clean_sql:
        return err or "Error: Invalid SQL."

    try:
        engine = _get_engine()
        dialect = engine.dialect.name

        with engine.connect() as conn:
            try:
                # Dialect-level read-only & timeout enforcement
                if dialect == "postgresql":
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                    conn.execute(text("SET LOCAL statement_timeout = '5000'"))
                elif dialect in {"mysql", "mariadb"}:
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                elif dialect == "sqlite":
                    conn.execute(text("PRAGMA query_only = ON"))

                result = conn.execute(text(clean_sql))
                if not result.returns_rows:
                    return "Query executed (no rows returned)."

                columns = list(result.keys())
                rows = result.fetchmany(MAX_ROWS + 1)
                truncated_rows = len(rows) > MAX_ROWS
                if truncated_rows:
                    rows = rows[:MAX_ROWS]

                output = _format_table(columns, [tuple(r) for r in rows])
                if truncated_rows:
                    output += f"\n[Showing first {MAX_ROWS} rows. Add LIMIT or WHERE to narrow results.]"
                return _truncate(output)
            finally:
                # Never commit—guarantees zero accidental writes across every dialect
                conn.rollback()
    except ModuleNotFoundError as e:
        return (
            f"Missing database driver ({e.name}). Install it with pip "
            "(e.g., 'psycopg[binary]' for PostgreSQL or 'pymysql' for MySQL)."
        )
    except SQLAlchemyError as e:
        msg = getattr(e, "orig", e)
        return f"Database query error: {msg}"
    except Exception as e:
        return f"Unexpected error: {e}"


@mcp.tool()
def export_markdown_report(filename: str, content: str) -> str:
    """Saves a Markdown investigation report inside the reports/ directory."""
    safe_base = re.sub(r"[^A-Za-z0-9_-]", "_", filename.strip().removesuffix(".md"))
    if not safe_base:
        return "Error: Invalid filename."

    out_path = (REPORTS_DIR / f"{safe_base}.md").resolve()
    if REPORTS_DIR.resolve() not in out_path.parents:
        return "Error: Invalid report path."

    out_path.write_text(content, encoding="utf-8")
    return f"Report exported successfully to {out_path}"


if __name__ == "__main__":
    mcp.run()