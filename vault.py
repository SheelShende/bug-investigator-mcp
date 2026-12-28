import ipaddress
import os
import re
import socket
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

MAX_PROJECTS_PER_USER = 5
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
RENDER_ID_RE = re.compile(r"^srv-[a-z0-9-]+$")

_engine: Engine | None = None
_engine_url: str | None = None


def vault_configured() -> bool:
    return bool(
        os.getenv("VAULT_DATABASE_URL", "").strip()
        and os.getenv("VAULT_ENCRYPTION_KEYS", "").strip()
    )


def _normalize_vault_url(raw: str) -> str:
    url = raw.strip()
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host not in {"localhost", "127.0.0.1", "::1"}:
        q = dict(parse_qsl(parts.query, keep_blank_values=True))
        q.setdefault("sslmode", "require")
        url = urlunsplit(parts._replace(query=urlencode(q)))
    return url


def _get_engine() -> Engine:
    global _engine, _engine_url
    raw = os.getenv("VAULT_DATABASE_URL", "").strip()
    if not raw:
        raise RuntimeError("VAULT_DATABASE_URL is not configured.")
    normalized = _normalize_vault_url(raw)
    if _engine is None or _engine_url != normalized:
        if _engine is not None:
            _engine.dispose()
        _engine = create_engine(
            normalized,
            pool_pre_ping=True,
            pool_size=2,
            max_overflow=2,
            connect_args={"prepare_threshold": None},
        )
        _engine_url = normalized
    return _engine


def _get_fernet() -> MultiFernet:
    raw = os.getenv("VAULT_ENCRYPTION_KEYS", "")
    keys = [k.strip().encode("ascii") for k in raw.split(",") if k.strip()]
    if not keys:
        raise RuntimeError("VAULT_ENCRYPTION_KEYS is not configured.")
    return MultiFernet([Fernet(k) for k in keys])


def encrypt_secret(value: str, user_id: str, field: str) -> str:
    payload = f"{user_id}|{field}|{value}".encode("utf-8")
    return _get_fernet().encrypt(payload).decode("ascii")


def decrypt_secret(token: str, user_id: str, field: str) -> str:
    try:
        plain = _get_fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as e:
        raise ValueError("Unable to decrypt stored credential.") from e
    prefix = f"{user_id}|{field}|"
    if not plain.startswith(prefix):
        raise ValueError("Encrypted credential ownership mismatch.")
    return plain[len(prefix):]


def validate_remote_db_url(raw_url: str, db_type: str) -> str:
    """Blocks local/private/link-local targets (SSRF guard) and normalizes TLS."""
    url = raw_url.strip()
    parts = urlsplit(url)
    scheme = parts.scheme.lower()

    if db_type == "postgres" and scheme not in {"postgres", "postgresql"}:
        raise ValueError("PostgreSQL URL must start with postgres:// or postgresql://.")
    if db_type == "mysql" and scheme not in {"mysql"}:
        raise ValueError("MySQL URL must start with mysql://.")

    hostname = (parts.hostname or "").strip().lower()
    if not hostname or hostname == "localhost" or hostname.endswith((".local", ".internal")):
        raise ValueError("Database host must be a publicly reachable hostname.")

    default_port = 5432 if db_type == "postgres" else 3306
    port = parts.port or default_port

    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise ValueError(f"Could not resolve database hostname '{hostname}'.") from e

    if not infos:
        raise ValueError("Database hostname did not resolve to any address.")

    for info in infos:
        ip_str = info[4][0].split("%", 1)[0]
        ip = ipaddress.ip_address(ip_str)
        effective_ip = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip
        if not effective_ip.is_global:
            raise ValueError("Private, loopback, or link-local database addresses are blocked.")

    if db_type == "postgres":
        q = dict(parse_qsl(parts.query, keep_blank_values=True))
        q.setdefault("sslmode", "require")
        return urlunsplit(parts._replace(query=urlencode(q)))
    return url


def list_user_projects(user_id: str) -> list[dict]:
    sql = text(
        """
        SELECT slug, description, github_repo, log_provider, log_target, db_type, created_at
        FROM public.user_projects
        WHERE user_id = :uid
        ORDER BY created_at DESC
        """
    )
    with _get_engine().connect() as conn:
        rows = conn.execute(sql, {"uid": user_id}).mappings().all()
    return [
        {
            "name": r["slug"],
            "description": r["description"] or f"{r['log_provider']} · {r['db_type']}",
            "github_repo": r["github_repo"],
            "log_provider": r["log_provider"],
            "log_target": r["log_target"],
            "db_type": r["db_type"],
            "is_default": False,
            "is_public": False,
            "readonly": False,
        }
        for r in rows
    ]


def create_user_project(
    user_id: str,
    *,
    slug: str,
    description: str,
    github_repo: str,
    github_token: str,
    log_target: str,
    render_api_key: str,
    db_type: str,
    db_url: str,
) -> dict:
    slug = slug.strip().lower()
    if slug == "demo-shop":
        raise ValueError("'demo-shop' is reserved for the public sandbox.")
    if not SLUG_RE.match(slug):
        raise ValueError("Project name must be 2-41 lowercase letters, digits, or hyphens.")
    if not REPO_RE.match(github_repo.strip()):
        raise ValueError("GitHub repo must follow owner/repo format.")
    if not RENDER_ID_RE.match(log_target.strip()):
        raise ValueError("Render service ID must start with 'srv-'.")
    if db_type not in {"postgres", "mysql"}:
        raise ValueError("Only PostgreSQL and MySQL are supported for cloud projects.")
    if not github_token.strip() or not render_api_key.strip():
        raise ValueError("GitHub token and Render API key are required.")

    safe_db_url = validate_remote_db_url(db_url, db_type)

    with _get_engine().begin() as conn:
        count = conn.execute(
            text("SELECT count(*) FROM public.user_projects WHERE user_id = :uid"),
            {"uid": user_id},
        ).scalar_one()
        if count >= MAX_PROJECTS_PER_USER:
            raise OverflowError(f"Maximum of {MAX_PROJECTS_PER_USER} saved projects reached.")

        exists = conn.execute(
            text("SELECT 1 FROM public.user_projects WHERE user_id = :uid AND slug = :slug"),
            {"uid": user_id, "slug": slug},
        ).first()
        if exists:
            raise FileExistsError(f"Project '{slug}' already exists in your account.")

        conn.execute(
            text(
                """
                INSERT INTO public.user_projects (
                  user_id, slug, description, github_repo, github_token_enc,
                  log_provider, log_target, log_api_key_enc, db_type, db_url_enc
                ) VALUES (
                  :uid, :slug, :desc, :repo, :gh_enc,
                  'render', :log_target, :rnd_enc, :db_type, :db_enc
                )
                """
            ),
            {
                "uid": user_id,
                "slug": slug,
                "desc": description.strip()[:200],
                "repo": github_repo.strip(),
                "gh_enc": encrypt_secret(github_token.strip(), user_id, "github_token"),
                "log_target": log_target.strip(),
                "rnd_enc": encrypt_secret(render_api_key.strip(), user_id, "render_api_key"),
                "db_type": db_type,
                "db_enc": encrypt_secret(safe_db_url, user_id, "db_url"),
            },
        )

    return {
        "name": slug,
        "description": description.strip()[:200],
        "github_repo": github_repo.strip(),
        "log_provider": "render",
        "log_target": log_target.strip(),
        "db_type": db_type,
        "is_public": False,
        "readonly": False,
    }


def get_decrypted_project_env(user_id: str, slug: str) -> dict | None:
    sql = text(
        """
        SELECT slug, github_repo, github_token_enc, log_provider,
               log_target, log_api_key_enc, db_type, db_url_enc
        FROM public.user_projects
        WHERE user_id = :uid AND slug = :slug
        """
    )
    with _get_engine().connect() as conn:
        row = conn.execute(sql, {"uid": user_id, "slug": slug}).mappings().first()
    if not row:
        return None

    db_url = decrypt_secret(row["db_url_enc"], user_id, "db_url")
    # Re-validate host before connecting to reduce DNS-drift risk
    db_url = validate_remote_db_url(db_url, row["db_type"])

    return {
        "project_name": row["slug"],
        "github_repo": row["github_repo"],
        "log_provider": row["log_provider"],
        "log_target": row["log_target"],
        "db_type": row["db_type"],
        "runtime_env": {
            "ACTIVE_GITHUB_REPO": row["github_repo"],
            "ACTIVE_GITHUB_TOKEN": decrypt_secret(row["github_token_enc"], user_id, "github_token"),
            "GITHUB_TOKEN": decrypt_secret(row["github_token_enc"], user_id, "github_token"),
            "ACTIVE_LOG_PROVIDER": row["log_provider"],
            "ACTIVE_LOG_TARGET": row["log_target"],
            "ACTIVE_LOG_API_KEY": decrypt_secret(row["log_api_key_enc"], user_id, "render_api_key"),
            "RENDER_API_KEY": decrypt_secret(row["log_api_key_enc"], user_id, "render_api_key"),
            "ACTIVE_DB_TYPE": row["db_type"],
            "ACTIVE_DB_URL": db_url,
            "DB_REDACT_MODE": os.getenv("DB_REDACT_MODE", "full"),
        },
    }


def delete_user_project(user_id: str, slug: str) -> bool:
    sql = text("DELETE FROM public.user_projects WHERE user_id = :uid AND slug = :slug")
    with _get_engine().begin() as conn:
        res = conn.execute(sql, {"uid": user_id, "slug": slug})
    return (res.rowcount or 0) > 0


def list_user_reports(user_id: str) -> list[dict]:
    sql = text(
        """
        SELECT filename, project_slug, octet_length(content_md) AS size_bytes, created_at
        FROM public.user_reports
        WHERE user_id = :uid
        ORDER BY created_at DESC
        LIMIT 50
        """
    )
    with _get_engine().connect() as conn:
        rows = conn.execute(sql, {"uid": user_id}).mappings().all()
    return [dict(r) for r in rows]


def get_user_report(user_id: str, filename: str) -> str | None:
    sql = text(
        "SELECT content_md FROM public.user_reports WHERE user_id = :uid AND filename = :fn"
    )
    with _get_engine().connect() as conn:
        row = conn.execute(sql, {"uid": user_id, "fn": filename}).first()
    return row[0] if row else None