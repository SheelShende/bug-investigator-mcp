import re
import os
import sqlite3
from pathlib import Path
from mcp.server.mcpserver import MCPServer

# Initialize the MCP server
mcp = MCPServer("DB-Inspector")

ROOT_DIR = Path(__file__).resolve().parent.parent
_raw_db = os.getenv("ACTIVE_DB_TARGET", "data/sample.db")
DB_PATH = Path(_raw_db) if Path(_raw_db).is_absolute() else (ROOT_DIR / _raw_db).resolve()
REPORTS_DIR = ROOT_DIR / "reports"
REPORTS_DIR.mkdir(exist_ok=True)

FORBIDDEN_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|PRAGMA)\b",
    re.IGNORECASE,
)


def get_read_only_connection() -> sqlite3.Connection:
    """Opens SQLite in strict read-only mode."""
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


@mcp.resource("schema://overview")
def get_schema_overview() -> str:
    """Returns the full database schema (tables and DDL)."""
    with get_read_only_connection() as conn:
        rows = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
        ).fetchall()
    return "\n\n".join(f"-- Table: {r['name']}\n{r['sql']}" for r in rows)


@mcp.tool()
def describe_table(table_name: str) -> str:
    """Returns columns and 3 sample rows for a specific table."""
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", table_name):
        return "Error: Invalid table name."

    try:
        with get_read_only_connection() as conn:
            cols = conn.execute(f"PRAGMA table_info({table_name});").fetchall()
            if not cols:
                return f"Error: Table '{table_name}' does not exist."
            samples = conn.execute(f"SELECT * FROM {table_name} LIMIT 3;").fetchall()

        col_info = ", ".join(f"{c['name']} ({c['type']})" for c in cols)
        sample_rows = [dict(r) for r in samples]
        return f"Columns: {col_info}\nSample rows: {sample_rows}"
    except sqlite3.Error as e:
        return f"Database error: {e}"


@mcp.tool()
def run_read_only_query(sql: str, max_rows: int = 100) -> str:
    """Executes a read-only SELECT query and returns up to max_rows results."""
    cleaned = sql.strip().rstrip(";")

    if ";" in cleaned:
        return "Error: Multiple SQL statements are not allowed."
    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        return "Error: Only SELECT or WITH queries are permitted."
    if FORBIDDEN_KEYWORDS.search(cleaned):
        return "Error: Query contains forbidden write or schema-modifying keywords."

    try:
        with get_read_only_connection() as conn:
            cursor = conn.execute(cleaned)
            rows = cursor.fetchmany(min(max_rows, 100))
            results = [dict(r) for r in rows]

        if not results:
            return "Query executed successfully. Returned 0 rows."
        return f"Returned {len(results)} row(s):\n{results}"
    except sqlite3.Error as e:
        # Returning the exact SQL error lets the LLM fix its own query
        return f"SQL Error: {e}. Please check column/table names and try again."


@mcp.tool()
def export_markdown_report(filename: str, content: str) -> str:
    """Saves a Markdown analysis report to the local reports/ directory."""
    safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", filename) + ".md"
    out_path = REPORTS_DIR / safe_name
    out_path.write_text(content, encoding="utf-8")
    return f"Report saved to {out_path}"


if __name__ == "__main__":
    mcp.run()