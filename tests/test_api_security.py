import json
import pytest
from fastapi.testclient import TestClient
import agent
import api


@pytest.fixture
def isolated_api(tmp_path, monkeypatch):
    projects_file = tmp_path / "projects.json"
    projects_file.write_text(
        json.dumps(
            {
                "default_project": "demo-shop",
                "projects": {
                    "demo-shop": {
                        "description": "Demo app",
                        "github_repo": "owner/demo-shop",
                        "github_token_env": "GITHUB_TOKEN",
                        "log_provider": "file",
                        "log_target": "data/prod.log",
                        "db_type": "sqlite",
                        "db_target": "data/sample.db",
                    },
                    "prod-api": {
                        "description": "Private prod app",
                        "github_repo": "owner/prod-api",
                        "github_token_env": "GITHUB_TOKEN",
                        "log_provider": "render",
                        "log_target": "srv-12345",
                        "log_api_key_env": "RENDER_API_KEY",
                        "db_type": "postgres",
                        "db_url_env": "PROD_API_DATABASE_URL",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    reports_dir = tmp_path / "reports"
    reports_dir.mkdir()
    (reports_dir / "safe_report.md").write_text("# Post-Mortem\nOK", encoding="utf-8")

    env_file = tmp_path / ".env"
    env_file.write_text(
        "GEMINI_API_KEY=gemini_super_secret\n"
        "GITHUB_TOKEN=gh_super_secret\n"
        "RENDER_API_KEY=rnd_super_secret\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(agent, "PROJECTS_FILE", projects_file)
    monkeypatch.setattr(api, "PROJECTS_FILE", projects_file)
    monkeypatch.setattr(api, "REPORTS_DIR", reports_dir)
    monkeypatch.setattr(api, "ENV_FILE", env_file)

    api.investigate_limiter.reset()
    return TestClient(api.app)


def test_health_endpoint(isolated_api):
    resp = isolated_api.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_allowed_web_projects_locks_reads_and_mutations(isolated_api, monkeypatch):
    monkeypatch.setenv("ALLOWED_WEB_PROJECTS", "demo-shop")

    listing = isolated_api.get("/api/projects")
    assert listing.status_code == 200
    body = listing.json()
    assert body["mutations_allowed"] is False
    assert [p["name"] for p in body["projects"]] == ["demo-shop"]

    env_keys = isolated_api.get("/api/env-keys")
    assert env_keys.status_code == 200
    assert env_keys.json()["mutations_allowed"] is False

    # Hidden project cannot be booted
    assert isolated_api.get("/api/projects/prod-api/status").status_code == 404

    # Create & delete blocked
    create_resp = isolated_api.post(
        "/api/projects",
        json={
            "name": "new-proj",
            "github_repo": "owner/new-proj",
            "log_provider": "file",
            "log_target": "data/prod.log",
            "db_type": "sqlite",
            "db_target": "data/sample.db",
        },
    )
    assert create_resp.status_code == 403
    assert isolated_api.delete("/api/projects/demo-shop").status_code == 403


def test_env_keys_never_exposes_values_or_gemini_key(isolated_api):
    resp = isolated_api.get("/api/env-keys")
    assert resp.status_code == 200
    keys = resp.json()["keys"]
    assert "GITHUB_TOKEN" in keys
    assert "RENDER_API_KEY" in keys
    assert "GEMINI_API_KEY" not in keys

    for secret_val in ("gemini_super_secret", "gh_super_secret", "rnd_super_secret"):
        assert secret_val not in resp.text


@pytest.mark.parametrize(
    "bad_payload,expected_status",
    [
        (
            {
                "name": "Invalid Slug!",
                "github_repo": "owner/repo",
                "log_provider": "file",
                "log_target": "data/app.log",
                "db_type": "sqlite",
                "db_target": "data/app.db",
            },
            400,
        ),
        (
            {
                "name": "missing-slash",
                "github_repo": "just-a-repo",
                "log_provider": "file",
                "log_target": "data/app.log",
                "db_type": "sqlite",
                "db_target": "data/app.db",
            },
            400,
        ),
        (
            {
                "name": "bad-render-id",
                "github_repo": "owner/repo",
                "log_provider": "render",
                "log_target": "not-a-srv-id",
                "db_type": "sqlite",
                "db_target": "data/app.db",
            },
            400,
        ),
        (
            {
                "name": "demo-shop",
                "github_repo": "owner/repo",
                "log_provider": "file",
                "log_target": "data/app.log",
                "db_type": "sqlite",
                "db_target": "data/app.db",
            },
            409,
        ),
    ],
)
def test_create_project_validation(isolated_api, monkeypatch, bad_payload, expected_status):
    monkeypatch.delenv("ALLOWED_WEB_PROJECTS", raising=False)
    resp = isolated_api.post("/api/projects", json=bad_payload)
    assert resp.status_code == expected_status


def test_create_and_delete_local_project(isolated_api, monkeypatch):
    monkeypatch.delenv("ALLOWED_WEB_PROJECTS", raising=False)
    created = isolated_api.post(
        "/api/projects",
        json={
            "name": "sandbox-api",
            "github_repo": "owner/sandbox-api",
            "log_provider": "file",
            "log_target": "data/prod.log",
            "db_type": "sqlite",
            "db_target": "data/sample.db",
        },
    )
    assert created.status_code == 201
    assert created.json()["project"] == "sandbox-api"

    deleted = isolated_api.delete("/api/projects/sandbox-api")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] == "sandbox-api"


def test_reports_blocks_path_traversal(isolated_api):
    ok = isolated_api.get("/api/reports/safe_report.md")
    assert ok.status_code == 200
    assert "# Post-Mortem" in ok.text

    for attempt in ("../.env", "..%2F.env", "..%5C.env", "missing.md"):
        resp = isolated_api.get(f"/api/reports/{attempt}")
        assert resp.status_code == 404
        assert "gemini_super_secret" not in resp.text
class _FakeInvestigatorSession:
    project_name = "demo-shop"

    async def investigate(self, _prompt, _history):
        yield {"type": "status", "message": "stubbed"}


def test_rate_limiter_blocks_and_recovers_after_window(isolated_api, monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_MAX_REQUESTS", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    now = {"t": 1000.0}
    monkeypatch.setattr(api.investigate_limiter, "_clock", lambda: now["t"])

    async def _fake_get(_project):
        return _FakeInvestigatorSession()

    monkeypatch.setattr(api.pool, "get", _fake_get)

    payload = {"prompt": "Check checkout errors", "project": "demo-shop"}

    r1 = isolated_api.post("/api/investigate", json=payload)
    assert r1.status_code == 200
    assert r1.headers["x-ratelimit-limit"] == "2"
    assert r1.headers["x-ratelimit-remaining"] == "1"

    r2 = isolated_api.post("/api/investigate", json=payload)
    assert r2.status_code == 200
    assert r2.headers["x-ratelimit-remaining"] == "0"

    # Spoofed X-Forwarded-For must be ignored when proxy trust is off
    r3 = isolated_api.post(
        "/api/investigate",
        json=payload,
        headers={"X-Forwarded-For": "203.0.113.99"},
    )
    assert r3.status_code == 429
    assert r3.headers["retry-after"] == "60"
    assert "Rate limit exceeded" in r3.json()["detail"]

    # Window slides forward and allows requests again
    now["t"] += 61.0
    r4 = isolated_api.post("/api/investigate", json=payload)
    assert r4.status_code == 200


def test_rate_limiter_isolates_clients_behind_render_proxy(isolated_api, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_MAX_REQUESTS", "1")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    async def _fake_get(_project):
        return _FakeInvestigatorSession()

    monkeypatch.setattr(api.pool, "get", _fake_get)

    payload = {"prompt": "Check errors", "project": "demo-shop"}

    a1 = isolated_api.post("/api/investigate", json=payload, headers={"True-Client-IP": "198.51.100.10"})
    a2 = isolated_api.post("/api/investigate", json=payload, headers={"True-Client-IP": "198.51.100.10"})
    b1 = isolated_api.post("/api/investigate", json=payload, headers={"True-Client-IP": "198.51.100.20"})

    assert a1.status_code == 200
    assert a2.status_code == 429
    assert b1.status_code == 200


