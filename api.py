import asyncio
import json
import os
import re
import uuid
import ipaddress
import math
import time
from collections import OrderedDict, deque
from fastapi import FastAPI, HTTPException, Request
from contextlib import asynccontextmanager
from pathlib import Path
from dotenv import dotenv_values, set_key
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from google.genai import types
from pydantic import BaseModel, Field
from agent import (
    PROJECTS_FILE,
    REPORTS_DIR,
    ROOT_DIR,
    InvestigatorSession,
    load_registry,
    resolve_project,
)

ENV_FILE = ROOT_DIR / ".env"
PROJECT_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")
ENV_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")

def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _parse_valid_ip(raw: str) -> str | None:
    candidate = raw.strip()
    if not candidate or len(candidate) > 64:
        return None
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def _get_client_ip(request: Request) -> str:
    trust_proxy = _env_bool("TRUST_PROXY_HEADERS", False) or _env_bool("RENDER", False)
    if trust_proxy:
        for header in ("true-client-ip", "cf-connecting-ip"):
            parsed = _parse_valid_ip(request.headers.get(header, ""))
            if parsed:
                return parsed
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            parsed = _parse_valid_ip(forwarded.split(",", 1)[0])
            if parsed:
                return parsed
    return request.client.host if request.client and request.client.host else "unknown"


class SlidingWindowRateLimiter:
    """Bounded in-memory sliding-window rate limiter keyed by client IP."""

    def __init__(self, max_keys: int = 2000) -> None:
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._max_keys = max_keys
        self._clock = time.monotonic

    def reset(self) -> None:
        self._buckets.clear()

    def _sweep_expired(self, now: float, window: int) -> None:
        cutoff = now - window
        for key, bucket in list(self._buckets.items()):
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                del self._buckets[key]

    def check(self, key: str) -> tuple[bool, int, int, int]:
        """Returns (allowed, retry_after_sec, remaining, limit)."""
        limit = _env_int("RATE_LIMIT_MAX_REQUESTS", 5)
        window = _env_int("RATE_LIMIT_WINDOW_SECONDS", 300)
        if not _env_bool("RATE_LIMIT_ENABLED", True):
            return True, 0, limit, limit

        now = self._clock()
        cutoff = now - window

        bucket = self._buckets.get(key)
        if bucket is None:
            if len(self._buckets) >= self._max_keys:
                self._sweep_expired(now, window)
            while len(self._buckets) >= self._max_keys:
                self._buckets.popitem(last=False)
            bucket = deque()
            self._buckets[key] = bucket
        else:
            self._buckets.move_to_end(key)

        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= limit:
            retry_after = max(1, math.ceil(window - (now - bucket[0])))
            return False, retry_after, 0, limit

        bucket.append(now)
        return True, 0, max(0, limit - len(bucket)), limit


investigate_limiter = SlidingWindowRateLimiter()


def _allowed_projects() -> set[str] | None:
    raw = os.getenv("ALLOWED_WEB_PROJECTS", "").strip()
    if not raw:
        return None
    return {p.strip() for p in raw.split(",") if p.strip()}


def _filter_projects(registry: dict) -> dict[str, dict]:
    projects = registry.get("projects", {})
    allowed = _allowed_projects()
    if allowed is None:
        return projects
    return {k: v for k, v in projects.items() if k in allowed}


def _require_project_mutations_allowed() -> None:
    if _allowed_projects() is not None:
        raise HTTPException(
            status_code=403,
            detail="Adding or removing projects is disabled when ALLOWED_WEB_PROJECTS is enforced.",
        )


def _write_env_secret(var_name: str, secret_value: str) -> None:
    clean_var = var_name.strip().upper()
    if not ENV_VAR_RE.match(clean_var):
        raise HTTPException(status_code=400, detail=f"Invalid env variable name '{var_name}'.")
    ENV_FILE.touch(exist_ok=True)
    set_key(str(ENV_FILE), clean_var, secret_value.strip(), quote_mode="auto")
    os.environ[clean_var] = secret_value.strip()


def _save_registry(registry: dict) -> None:
    PROJECTS_FILE.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")


class ProjectPool:
    """Caches warm InvestigatorSession instances per project and closes them on shutdown."""

    def __init__(self) -> None:
        self._sessions: dict[str, InvestigatorSession] = {}
        self._boot_lock = asyncio.Lock()

    async def get(self, project_name: str | None) -> InvestigatorSession:
        registry = load_registry()
        allowed = _filter_projects(registry)
        name, cfg = resolve_project(
            {"default_project": registry.get("default_project"), "projects": allowed},
            project_name,
        )

        if name in self._sessions:
            return self._sessions[name]

        async with self._boot_lock:
            if name not in self._sessions:
                session = InvestigatorSession(name, cfg)
                await session.start()
                self._sessions[name] = session
            return self._sessions[name]

    async def remove(self, project_name: str) -> None:
        async with self._boot_lock:
            session = self._sessions.pop(project_name, None)
            if session is not None:
                await session.stop()

    def loaded_names(self) -> list[str]:
        return list(self._sessions.keys())

    async def shutdown_all(self) -> None:
        for session in list(self._sessions.values()):
            await session.stop()
        self._sessions.clear()


pool = ProjectPool()
chat_histories: dict[str, list[types.Content]] = {}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await pool.shutdown_all()


app = FastAPI(title="Production Bug Investigator API", lifespan=lifespan)

default_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
extra_origins = [
    o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=default_origins + extra_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After", "X-RateLimit-Limit", "X-RateLimit-Remaining"],
)


class InvestigateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=4000)
    project: str | None = None
    session_id: str | None = None


class CreateProjectRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=40)
    description: str = Field("", max_length=200)
    github_repo: str = Field(..., min_length=3, max_length=120)
    github_token_env: str | None = None
    github_token_value: str | None = None
    log_provider: str = Field("file")  # "file" | "render"
    log_target: str = Field(..., min_length=1, max_length=200)
    log_api_key_env: str | None = None
    log_api_key_value: str | None = None
    db_type: str = Field("sqlite")  # "sqlite" | "postgres" | "mysql"
    db_target: str | None = None
    db_url_env: str | None = None
    db_url_value: str | None = None
    set_as_default: bool = False


def _sse_frame(event_name: str, payload: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload)}\n\n"


@app.get("/api/health")
async def health():
    return {"status": "ok", "loaded_projects": pool.loaded_names()}


@app.get("/api/env-keys")
async def list_env_keys():
    """Returns only the NAMES of configured .env variables (never secret values)."""
    file_vars = dotenv_values(ENV_FILE) if ENV_FILE.exists() else {}
    names = sorted(
        k for k, v in file_vars.items()
        if k and v and k != "GEMINI_API_KEY"
    )
    return {
        "keys": names,
        "mutations_allowed": _allowed_projects() is None,
    }


@app.get("/api/projects")
async def list_projects():
    registry = load_registry()
    projects = _filter_projects(registry)
    default_name = registry.get("default_project")
    loaded = set(pool.loaded_names())

    items = []
    for name, cfg in projects.items():
        items.append(
            {
                "name": name,
                "is_default": name == default_name,
                "is_loaded": name in loaded,
                "description": cfg.get("description", ""),
                "github_repo": cfg.get("github_repo", ""),
                "log_provider": cfg.get("log_provider", "file"),
                "db_type": cfg.get("db_type", "sqlite"),
            }
        )
    return {
        "default_project": default_name,
        "projects": items,
        "mutations_allowed": _allowed_projects() is None,
    }


@app.post("/api/projects", status_code=201)
async def create_project(req: CreateProjectRequest):
    _require_project_mutations_allowed()

    slug = req.name.strip().lower()
    if not PROJECT_SLUG_RE.match(slug):
        raise HTTPException(
            status_code=400,
            detail="Project ID must be 2–40 lowercase characters (letters, numbers, hyphens, underscores).",
        )

    repo = req.github_repo.strip().removeprefix("https://github.com/").strip("/")
    if "/" not in repo or len(repo.split("/")) != 2:
        raise HTTPException(status_code=400, detail="GitHub repo must follow 'owner/repo' format.")

    log_provider = req.log_provider.strip().lower()
    if log_provider not in {"file", "render"}:
        raise HTTPException(status_code=400, detail="log_provider must be 'file' or 'render'.")

    db_type = req.db_type.strip().lower()
    if db_type not in {"sqlite", "postgres", "mysql"}:
        raise HTTPException(status_code=400, detail="db_type must be 'sqlite', 'postgres', or 'mysql'.")

    registry = load_registry()
    projects = registry.setdefault("projects", {})
    if slug in projects:
        raise HTTPException(status_code=409, detail=f"Project '{slug}' already exists.")

    env_prefix = re.sub(r"[^A-Z0-9]+", "_", slug.upper()).strip("_")

    # 1. GitHub token resolution
    gh_env_var = (req.github_token_env or "").strip().upper()
    if req.github_token_value and req.github_token_value.strip():
        gh_env_var = gh_env_var or f"{env_prefix}_GITHUB_TOKEN"
        _write_env_secret(gh_env_var, req.github_token_value)
    elif not gh_env_var:
        gh_env_var = "GITHUB_TOKEN"

    cfg: dict[str, str] = {
        "description": req.description.strip() or f"{repo} ({log_provider} + {db_type})",
        "github_repo": repo,
        "github_token_env": gh_env_var,
        "log_provider": log_provider,
        "log_target": req.log_target.strip(),
    }

    # 2. Render API key resolution (only when log_provider == render)
    if log_provider == "render":
        if not cfg["log_target"].startswith("srv-"):
            raise HTTPException(
                status_code=400,
                detail="Render log target must be a service ID starting with 'srv-'.",
            )
        log_env_var = (req.log_api_key_env or "").strip().upper()
        if req.log_api_key_value and req.log_api_key_value.strip():
            log_env_var = log_env_var or f"{env_prefix}_RENDER_API_KEY"
            _write_env_secret(log_env_var, req.log_api_key_value)
        elif not log_env_var:
            log_env_var = "RENDER_API_KEY"
        cfg["log_api_key_env"] = log_env_var

    # 3. Database config resolution
    cfg["db_type"] = db_type
    if db_type == "sqlite":
        target = (req.db_target or "").strip()
        if not target:
            raise HTTPException(status_code=400, detail="SQLite projects require a database file path.")
        cfg["db_target"] = target
    else:
        db_env_var = (req.db_url_env or "").strip().upper()
        if req.db_url_value and req.db_url_value.strip():
            db_env_var = db_env_var or f"{env_prefix}_DATABASE_URL"
            _write_env_secret(db_env_var, req.db_url_value)
        elif not db_env_var:
            raise HTTPException(
                status_code=400,
                detail="Provide a database connection URL or select an existing .env variable.",
            )
        cfg["db_url_env"] = db_env_var

    projects[slug] = cfg
    if req.set_as_default or not registry.get("default_project"):
        registry["default_project"] = slug

    _save_registry(registry)
    return {"project": slug, "config": cfg}


@app.delete("/api/projects/{project_name}")
async def delete_project(project_name: str):
    _require_project_mutations_allowed()

    registry = load_registry()
    projects = registry.get("projects", {})
    if project_name not in projects:
        raise HTTPException(status_code=404, detail=f"Project '{project_name}' not found.")
    if len(projects) <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the last remaining project.")

    await pool.remove(project_name)
    del projects[project_name]

    if registry.get("default_project") == project_name:
        registry["default_project"] = next(iter(projects.keys()))

    for key in [k for k in chat_histories if k.startswith(f"{project_name}:")]:
        chat_histories.pop(key, None)

    _save_registry(registry)
    return {"deleted": project_name, "default_project": registry["default_project"]}


@app.get("/api/projects/{project_name}/status")
async def project_status(project_name: str):
    try:
        session = await pool.get(project_name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to boot project servers: {e}")

    return session.get_status()


@app.post("/api/investigate")
async def investigate(req: InvestigateRequest, request: Request):
    client_ip = _get_client_ip(request)
    allowed, retry_after, remaining, limit = investigate_limiter.check(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Rate limit exceeded. Please wait {retry_after}s "
                "before running another investigation."
            ),
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
            },
        )

    try:
        session = await pool.get(req.project)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to boot project servers: {e}")

    session_id = (req.session_id or "").strip() or uuid.uuid4().hex
    history_key = f"{session.project_name}:{session_id}"
    history = chat_histories.setdefault(history_key, [])

    async def event_stream():
        yield _sse_frame(
            "session",
            {
                "type": "session",
                "session_id": session_id,
                "project": session.project_name,
            },
        )
        try:
            async for event in session.investigate(req.prompt, history):
                yield _sse_frame(event["type"], event)
        except Exception as e:
            yield _sse_frame("error", {"type": "error", "message": str(e)})
        finally:
            yield _sse_frame("done", {"type": "done", "session_id": session_id})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": str(remaining),
        },
    )


@app.delete("/api/sessions/{project_name}/{session_id}")
async def clear_session(project_name: str, session_id: str):
    chat_histories.pop(f"{project_name}:{session_id}", None)
    return {"cleared": True}


@app.get("/api/reports")
async def list_reports():
    files = sorted(
        REPORTS_DIR.glob("*.md"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return {
        "reports": [
            {
                "filename": f.name,
                "size_bytes": f.stat().st_size,
                "modified_at": f.stat().st_mtime,
            }
            for f in files
        ]
    }


@app.get("/api/reports/{filename}")
async def get_report(filename: str):
    clean = Path(filename).name
    target = (REPORTS_DIR / clean).resolve()
    if REPORTS_DIR.resolve() not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="Report not found.")
    return PlainTextResponse(target.read_text(encoding="utf-8"), media_type="text/markdown")