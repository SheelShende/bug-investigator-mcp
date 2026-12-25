import asyncio
from datetime import datetime
import servers.logs_server as ls


def test_recent_logs_scrubs_secrets(tmp_path, monkeypatch):
    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fake_gh = "github_pat_" + "B" * 24
    fake_render = "rnd_" + "z" * 20
    fake_jwt = "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxIn0." + "sig999"

    log_file = tmp_path / "test.log"
    log_file.write_text(
        f"{now_ts} ERROR GET /api/checkout auth=Bearer secret.bearer.tok\n"
        f"{now_ts} ERROR gh={fake_gh} render={fake_render}\n"
        f"{now_ts} ERROR db=postgresql://app:dbpass123@host:5432/prod jwt={fake_jwt}\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("ACTIVE_LOG_PROVIDER", "file")
    monkeypatch.setenv("ACTIVE_LOG_TARGET", str(log_file))

    output = asyncio.run(ls.get_recent_logs(15, 24))

    # Ensure the file was actually read before checking redaction
    assert "/api/checkout" in output

    for secret in ("secret.bearer.tok", fake_gh, fake_render, "dbpass123", fake_jwt):
        assert secret not in output