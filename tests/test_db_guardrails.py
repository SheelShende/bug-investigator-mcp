import sqlite3
import pytest
import servers.db_server as db


@pytest.mark.parametrize(
    "bad_query",
    [
        "",
        "   \n\t  ",
        "DELETE FROM orders",
        "/* bypass */ DROP TABLE users",
        "-- comment bypass\nDELETE FROM users",
        "# mysql comment\nUPDATE users SET plan = 'pro'",
        "SELECT 1; DROP TABLE orders;",
        "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x",
        "SELECT * INTO backup_users FROM users",
        "/*!50000 DROP TABLE users */",
        'SELECT * FROM "pg_shadow"',
        "SELECT * FROM pg_authid",
        "SELECT * FROM mysql.user",
        "SELECT * FROM `mysql`.`user`",
        "PRAGMA writable_schema = ON",
        "EXPLAIN ANALYZE SELECT * FROM orders",
        "SELECT * FROM users FOR UPDATE",
        "SELECT * FROM users FOR NO KEY UPDATE",
        "SELECT * FROM users FOR SHARE",
        "REPLACE INTO users VALUES (1)",
        "SELECT pg_sleep(5)",
        "SELECT 'unterminated",
        "SELECT /* unterminated",
        "SELECT $$unterminated",
        "SELECT " + "a" * (db.MAX_QUERY_CHARS + 1),
    ],
)
def test_blocks_unsafe_sql(bad_query):
    cleaned, err = db._validate_read_only_sql(bad_query)
    assert cleaned is None
    assert err and err.startswith("Error:")


@pytest.mark.parametrize(
    "safe_query",
    [
        "SELECT 1;",
        "SELECT 'DROP TABLE users' AS note",
        "SELECT REPLACE('abc', 'a', 'z') AS cleaned",
        "SELECT $$a; DROP TABLE x;$$ AS dollar_str",
        "WITH recent AS (SELECT 1 AS id) SELECT * FROM recent",
    ],
)
def test_allows_safe_sql_without_false_positives(safe_query):
    cleaned, err = db._validate_read_only_sql(safe_query)
    assert err is None
    assert cleaned is not None
    assert not cleaned.endswith(";")


@pytest.mark.parametrize(
    "col_name,expected",
    [
        ("password", True),
        ("password_hash", True),
        ("apiKey", True),
        ("api_key", True),
        ("accessToken", True),
        ("client_secret", True),
        ("cardNumber", True),
        ("ssn", True),
        ("otp", True),
        ("name", False),
        ("status", False),
        ("plan", False),
        ("error_count", False),
    ],
)
def test_sensitive_column_detection(col_name, expected):
    assert db._is_sensitive_column(col_name) is expected


def test_secret_scrubbing():
    fake_jwt = "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "abc123sig"
    fake_google = "AIza" + "0" * 30
    fake_gh = "github_pat_" + "A" * 24
    fake_render = "rnd_" + "a" * 20
    fake_openai = "sk-" + "x" * 24
    fake_db = "postgresql://admin:superpass@db.example.com:5432/app"
    fake_pem = "-----BEGIN PRIVATE KEY-----\nMIIB\n-----END PRIVATE KEY-----"

    raw = (
        f"Bearer my.secret.token | {fake_jwt} | {fake_google} | "
        f"{fake_gh} | {fake_render} | {fake_openai} | {fake_db} | {fake_pem}"
    )
    cleaned = db._scrub_secrets(raw)

    for leaked in (
        "my.secret.token",
        fake_jwt,
        fake_google,
        fake_gh,
        fake_render,
        fake_openai,
        "superpass",
        "MIIB",
    ):
        assert leaked not in cleaned

    assert "[REDACTED]" in cleaned
    assert "[REDACTED_JWT]" in cleaned
    assert "[REDACTED_GOOGLE_KEY]" in cleaned
    assert "[REDACTED_GITHUB_TOKEN]" in cleaned
    assert "[REDACTED_RENDER_KEY]" in cleaned
    assert "[REDACTED_API_KEY]" in cleaned
    assert "[REDACTED_PRIVATE_KEY]" in cleaned


def test_postgres_url_normalization_adds_ssl_for_remote_hosts():
    dialect, remote = db._normalize_db_url("postgres://u:p@db.example.com:5432/app")
    assert dialect == "postgresql"
    assert remote.startswith("postgresql+psycopg://")
    assert "sslmode=require" in remote

    _, local = db._normalize_db_url("postgresql://u:p@localhost:5432/app")
    assert "sslmode=require" not in local


@pytest.fixture
def temp_sqlite_env(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT,
            email TEXT,
            phone TEXT,
            card_num TEXT,
            api_key TEXT,
            password_hash TEXT,
            note TEXT,
            status TEXT
        )
        """
    )
    conn.execute(
        """
        INSERT INTO users (name, email, phone, card_num, api_key, password_hash, note, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "Alice",
            "alice@example.com",
            "+1-555-234-5678",
            "4242 4242 4242 4242",
            "secret_key_val",
            "hashed_pw_val",
            "a|b\nc",
            "active",
        ),
    )
    conn.execute(
        """
        CREATE TABLE events (id INTEGER PRIMARY KEY, msg TEXT)
        """
    )
    conn.executemany(
        "INSERT INTO events (msg) VALUES (?)",
        [(f"event-{i}",) for i in range(db.MAX_ROWS + 5)],
    )
    conn.commit()
    conn.close()

    monkeypatch.delenv("ACTIVE_DB_URL", raising=False)
    monkeypatch.setenv("ACTIVE_DB_TYPE", "sqlite")
    monkeypatch.setenv("ACTIVE_DB_TARGET", str(db_path))
    return db_path


def test_sqlite_query_masks_pii_redacts_cols_and_escapes_markdown(temp_sqlite_env, monkeypatch):
    monkeypatch.setenv("DB_REDACT_MODE", "partial")
    out = db.run_read_only_query(
        "SELECT name, email, phone, card_num, api_key, password_hash, note, status FROM users"
    )

    assert "al***@example.com" in out
    assert "alice@example.com" not in out
    assert "***-5678" in out
    assert "****-****-****-4242" in out
    assert "secret_key_val" not in out
    assert "hashed_pw_val" not in out
    assert "[REDACTED_COL]" in out
    assert "a\\|b c" in out
    assert "active" in out


def test_sqlite_full_redaction_mode(temp_sqlite_env, monkeypatch):
    monkeypatch.setenv("DB_REDACT_MODE", "full")
    out = db.run_read_only_query("SELECT email, phone, card_num FROM users")

    assert "[REDACTED_EMAIL]" in out
    assert "[REDACTED_PHONE]" in out
    assert "[REDACTED_CARD]" in out


def test_sqlite_row_truncation(temp_sqlite_env):
    out = db.run_read_only_query("SELECT id, msg FROM events")
    assert f"Showing first {db.MAX_ROWS} rows (truncated)" in out


def test_sqlite_engine_enforces_kernel_read_only(temp_sqlite_env):
    _, engine = db._create_read_only_engine()
    try:
        with engine.connect() as conn:
            with pytest.raises(Exception):
                conn.exec_driver_sql("DELETE FROM users")
    finally:
        engine.dispose()


def test_report_export_sanitizes_path_and_scrubs_secrets(tmp_path, monkeypatch):
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir()
    monkeypatch.setattr(db, "REPORTS_DIR", reports_dir)

    res = db.export_markdown_report(
        "../../evil_report_md.md",
        "Incident token: Bearer top.secret.value",
    )
    assert "reports/evil_report.md" in res
    saved = reports_dir / "evil_report.md"
    assert saved.exists()
    content = saved.read_text(encoding="utf-8")
    assert "top.secret.value" not in content
    assert "[REDACTED]" in content

    # Invalid / empty / oversized
    with pytest.raises(ValueError):
        db._safe_report_path("...")
    assert db.export_markdown_report("empty", "   ").startswith("Error:")
    assert db.export_markdown_report("huge", "x" * (db.MAX_REPORT_CHARS + 1)).startswith("Error:")