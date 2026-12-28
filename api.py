import asyncio
import inspect
import ipaddress
import json
import math
import os
import re
import time
import uuid
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import dotenv_values, set_key
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from google.genai import types
from pydantic import BaseModel, Field

import vault
from agent import (
    PROJECTS_FILE,
    REPORTS_DIR,
    ROOT_DIR,
    InvestigatorSession,
    load_registry,
    resolve_project,
)
from auth import AuthUser, get_optional_user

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
    """Bounded in-memory sliding-window rate limiter keyed by user ID or client IP."""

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


def _is_public_mode() -> bool:
    return _allowed_projects() is not None


def _cloud_vault_active() -> bool:
    return _is_public_mode() and vault.vault_configured()


def _filter_projects(registry: dict) -> dict[str, dict]:
    projects = registry.get("projects", {})
    allowed = _allowed_projects()
    if allowed is None:
        return projects
    return {k: v for k, v in projects.items() if k in allowed}


def _default_visible_project(registry: dict, allowed_map: dict[str, dict]) -> str:
    candidate = registry.get("default_project")
    if candidate and candidate in allowed_map:
        return candidate
    return next(iter(allowed_map.keys()), "")


def _require_project_mutations_allowed() -> None:
    if _is_public_mode():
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


def _session_accepts_runtime_env() -> bool:
    return "runtime_env" in inspect.signature(InvestigatorSession.__init__).parameters


def _resolve_access(
    project_name: str | None,
    user: AuthUser | None,
) -> tuple[str, str, dict | None, dict[str, str] | None]:
    """Resolves (owner_scope, project_name, project_cfg, runtime_env)."""
    registry = load_registry()
    allowed_map = _filter_projects(registry)
    requested = (project_name or "").strip()

    if not requested:
        default_name = _default_visible_project(registry, allowed_map)
        if not default_name:
            raise HTTPException(status_code=404, detail="No project available.")
        return "public", default_name, None, None

    if requested in allowed_map:
        return "public", requested, None, None

    if _cloud_vault_active() and user is not None:
        proj_env = vault.get_decrypted_project_env(user.id, requested.lower())
        if proj_env is not None:
            cfg = {
                "description": (
                    f"{proj_env['github_repo']} "
                    f"({proj_env['log_provider']} + {proj_env['db_type']})"
                ),
                "github_repo": proj_env["github_repo"],
                "github_token_env": "ACTIVE_GITHUB_TOKEN",
                "log_provider": proj_env["log_provider"],
                "log_target": proj_env["log_target"],
                "log_api_key_env": "ACTIVE_LOG_API_KEY",
                "db_type": proj_env["db_type"],
                "db_url_env": "ACTIVE_DB_URL",
            }
            return user.id, proj_env["project_name"], cfg, proj_env["runtime_env"]

    raise HTTPException(status_code=404, detail=f"Project '{requested}' not found.")


class ProjectPool:
    """LRU-bounded cache of InvestigatorSession instances isolated by (owner_scope, project)."""

    def __init__(self) -> None:
        self._sessions: OrderedDict[tuple[str, str], InvestigatorSession] = OrderedDict()
        self._in_flight: dict[tuple[str, str], int] = {}
        self._boot_lock = asyncio.Lock()

    async def get(
        self,
        project_name: str | None,
        *,
        owner_scope: str = "public",
        runtime_env: dict[str, str] | None = None,
        project_cfg: dict | None = None,
        track_in_flight: bool = True,
    ) -> InvestigatorSession:
        if owner_scope == "public":
            registry = load_registry()
            allowed = _filter_projects(registry)
            name, cfg = resolve_project(
                {"default_project": registry.get("default_project"), "projects": allowed},
                project_name,
            )
        else:
            if not project_name or project_cfg is None:
                raise ValueError("Missing configuration for private project session.")
            name = project_name
            cfg = project_cfg

        key = (owner_scope, name)

        async with self._boot_lock:
            existing = self._sessions.get(key)
            if existing is not None:
                self._sessions.move_to_end(key)
                if track_in_flight:
                    self._in_flight[key] = self._in_flight.get(key, 0) + 1
                return existing

            max_pools = _env_int("MAX_ACTIVE_POOLS", 3)
            evicted: list[InvestigatorSession] = []
            while len(self._sessions) >= max_pools:
                evict_key = next(
                    (k for k in self._sessions if self._in_flight.get(k, 0) == 0),
                    None,
                )
                if evict_key is None:
                    raise HTTPException(
                        status_code=503,
                        detail="Server busy with active investigations. Please retry shortly.",
                    )
                evicted.append(self._sessions.pop(evict_key))
                self._in_flight.pop(evict_key, None)

            for old_session in evicted:
                try:
                    await old_session.stop()
                except Exception:
                    pass

            if runtime_env is not None:
                if not _session_accepts_runtime_env():
                    raise RuntimeError(
                        "agent.InvestigatorSession must accept runtime_env for cloud vault isolation."
                    )
                session = InvestigatorSession(name, cfg, runtime_env=runtime_env)
            else:
                session = InvestigatorSession(name, cfg)

            await session.start()
            self._sessions[key] = session
            if track_in_flight:
                self._in_flight[key] = 1
            return session

    async def release(self, project_name: str, *, owner_scope: str = "public") -> None:
        key = (owner_scope, project_name)
        async with self._boot_lock:
            if key in self._in_flight:
                self._in_flight[key] = max(0, self._in_flight[key] - 1)

    async def remove(self, project_name: str, *, owner_scope: str = "public") -> None:
        key = (owner_scope, project_name)
        async with self._boot_lock:
            session = self._sessions.pop(key, None)
            self._in_flight.pop(key, None)
            if session is not None:
                await session.stop()

    def loaded_names(self, owner_scope: str = "public") -> list[str]:
        return [name for scope, name in self._sessions if scope == owner_scope]

    async def shutdown_all(self) -> None:
        async with self._boot_lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
            self._in_flight.clear()
        for session in sessions:
            try:
                await session.stop()
            except Exception:
                pass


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
    # Expose only public loaded project slugs on the unauthenticated health route
    return {"status": "ok", "loaded_projects": pool.loaded_names(owner_scope="public")}


@app.get("/api/env-keys")
async def list_env_keys():
    """Returns only local .env variable NAMES (never values); blank in public mode."""
    if _is_public_mode():
        return {"keys": [], "mutations_allowed": False}

    file_vars = dotenv_values(ENV_FILE) if ENV_FILE.exists() else {}
    names = sorted(
        k for k, v in file_vars.items()
        if k and v and k != "GEMINI_API_KEY"
    )
    return {
        "keys": names,
        "mutations_allowed": True,
    }


@app.get("/api/projects")
async def list_projects(user: AuthUser | None = Depends(get_optional_user)):
    registry = load_registry()
    public_projects = _filter_projects(registry)
    public_mode = _is_public_mode()
    cloud_vault = _cloud_vault_active()
    default_name = _default_visible_project(registry, public_projects)
    loaded_public = set(pool.loaded_names(owner_scope="public"))

    items = []
    for name, cfg in public_projects.items():
        items.append(
            {
                "name": name,
                "is_default": name == default_name,
                "is_loaded": name in loaded_public,
                "is_public": public_mode,
                "readonly": public_mode,
                "description": cfg.get("description", ""),
                "github_repo": cfg.get("github_repo", ""),
                "log_provider": cfg.get("log_provider", "file"),
                "db_type": cfg.get("db_type", "sqlite"),
            }
        )

    vault_error = ""
    if cloud_vault and user is not None:
        loaded_private = set(pool.loaded_names(owner_scope=user.id))
        try:
            for p in vault.list_user_projects(user.id):
                p["is_loaded"] = p["name"] in loaded_private
                items.append(p)
        except Exception:
            vault_error = "Unable to load saved cloud projects right now."

    mutations_allowed = (not public_mode) or (cloud_vault and user is not None)
    return {
        "default_project": default_name,
        "projects": items,
        "mutations_allowed": mutations_allowed,
        "public_mode": public_mode,
        "cloud_vault_enabled": cloud_vault,
        "authenticated": user is not None,
        "user_email": user.email if user else None,
        "vault_error": vault_error,
    }


@app.post("/api/projects", status_code=201)
async def create_project(
    req: CreateProjectRequest,
    user: AuthUser | None = Depends(get_optional_user),
):
    repo = (
        req.github_repo.strip()
        .removeprefix("https://github.com/")
        .removeprefix("http://github.com/")
        .removesuffix(".git")
        .strip("/")
    )
    if "/" not in repo or len(repo.split("/")) != 2:
        raise HTTPException(status_code=400, detail="GitHub repo must follow 'owner/repo' format.")

    log_provider = req.log_provider.strip().lower()
    db_type = req.db_type.strip().lower()

    # Hosted multi-user mode: store encrypted credentials per user in Supabase
    if _is_public_mode():
        if not vault.vault_configured():
            _require_project_mutations_allowed()
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in required to connect a project.")

        if log_provider != "render":
            raise HTTPException(
                status_code=400,
                detail="Hosted accounts only support Render API log targets.",
            )
        if db_type not in {"postgres", "mysql"}:
            raise HTTPException(
                status_code=400,
                detail="Hosted accounts only support PostgreSQL or MySQL databases.",
            )
        if not (req.github_token_value and req.github_token_value.strip()):
            raise HTTPException(status_code=400, detail="A read-only GitHub PAT is required.")
        if not (req.log_api_key_value and req.log_api_key_value.strip()):
            raise HTTPException(status_code=400, detail="A Render API key is required.")
        if not (req.db_url_value and req.db_url_value.strip()):
            raise HTTPException(status_code=400, detail="A read-only database URI is required.")

        try:
            created = vault.create_user_project(
                user.id,
                slug=req.name,
                description=req.description,
                github_repo=repo,
                github_token=req.github_token_value,
                log_target=req.log_target,
                render_api_key=req.log_api_key_value,
                db_type=db_type,
                db_url=req.db_url_value,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except FileExistsError as e:
            raise HTTPException(status_code=409, detail=str(e))
        except OverflowError as e:
            raise HTTPException(status_code=429, detail=str(e))

        return {"project": created["name"], "config": created}

    # Local self-hosted mode: write to .env + projects.json
    slug = req.name.strip().lower()
    if not PROJECT_SLUG_RE.match(slug):
        raise HTTPException(
            status_code=400,
            detail="Project ID must be 2–40 lowercase characters (letters, numbers, hyphens, underscores).",
        )
    if log_provider not in {"file", "render"}:
        raise HTTPException(status_code=400, detail="log_provider must be 'file' or 'render'.")
    if db_type not in {"sqlite", "postgres", "mysql"}:
        raise HTTPException(status_code=400, detail="db_type must be 'sqlite', 'postgres', or 'mysql'.")

    registry = load_registry()
    projects = registry.setdefault("projects", {})
    if slug in projects:
        raise HTTPException(status_code=409, detail=f"Project '{slug}' already exists.")

    env_prefix = re.sub(r"[^A-Z0-9]+", "_", slug.upper()).strip("_")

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
async def delete_project(
    project_name: str,
    user: AuthUser | None = Depends(get_optional_user),
):
    if _is_public_mode():
        if not vault.vault_configured():
            _require_project_mutations_allowed()
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in required to delete a project.")

        slug = project_name.strip().lower()
        allowed = _allowed_projects() or set()
        if slug == "demo-shop" or slug in allowed:
            raise HTTPException(status_code=403, detail="Public sandbox projects cannot be deleted.")

        deleted = vault.delete_user_project(user.id, slug)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Project '{project_name}' not found.")

        await pool.remove(slug, owner_scope=user.id)
        for key in [k for k in chat_histories if k.startswith(f"{user.id}:{slug}:")]:
            chat_histories.pop(key, None)

        registry = load_registry()
        fallback = _default_visible_project(registry, _filter_projects(registry))
        return {"deleted": slug, "default_project": fallback}

    registry = load_registry()
    projects = registry.get("projects", {})
    if project_name not in projects:
        raise HTTPException(status_code=404, detail=f"Project '{project_name}' not found.")
    if len(projects) <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the last remaining project.")

    await pool.remove(project_name, owner_scope="public")
    del projects[project_name]

    if registry.get("default_project") == project_name:
        registry["default_project"] = next(iter(projects.keys()))

    for key in [
        k
        for k in chat_histories
        if k.startswith(f"{project_name}:") or k.startswith(f"public:{project_name}:")
    ]:
        chat_histories.pop(key, None)

    _save_registry(registry)
    return {"deleted": project_name, "default_project": registry["default_project"]}


@app.get("/api/projects/{project_name}/status")
async def project_status(
    project_name: str,
    user: AuthUser | None = Depends(get_optional_user),
):
    owner_scope, target_name, project_cfg, runtime_env = _resolve_access(project_name, user)
    session = None
    try:
        if owner_scope == "public":
            session = await pool.get(target_name)
        else:
            session = await pool.get(
                target_name,
                owner_scope=owner_scope,
                runtime_env=runtime_env,
                project_cfg=project_cfg,
            )
        return session.get_status()
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to boot project servers: {e}")
    finally:
        if session is not None:
            await pool.release(session.project_name, owner_scope=owner_scope)


@app.post("/api/investigate")
async def investigate(
    req: InvestigateRequest,
    request: Request,
    user: AuthUser | None = Depends(get_optional_user),
):
    rate_key = f"user:{user.id}" if user else f"ip:{_get_client_ip(request)}"
    allowed, retry_after, remaining, limit = investigate_limiter.check(rate_key)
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

    owner_scope, target_name, project_cfg, runtime_env = _resolve_access(req.project, user)

    try:
        if owner_scope == "public":
            session = await pool.get(target_name)
        else:
            session = await pool.get(
                target_name,
                owner_scope=owner_scope,
                runtime_env=runtime_env,
                project_cfg=project_cfg,
            )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to boot project servers: {e}")

    session_id = (req.session_id or "").strip() or uuid.uuid4().hex
    history_owner = user.id if user else "public"
    history_key = f"{history_owner}:{session.project_name}:{session_id}"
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
            await pool.release(session.project_name, owner_scope=owner_scope)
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
async def clear_session(
    project_name: str,
    session_id: str,
    user: AuthUser | None = Depends(get_optional_user),
):
    history_owner = user.id if user else "public"
    chat_histories.pop(f"{history_owner}:{project_name}:{session_id}", None)
    return {"cleared": True}


@app.get("/api/reports")
async def list_reports(user: AuthUser | None = Depends(get_optional_user)):
    items = []
    if _cloud_vault_active() and user is not None:
        try:
            for row in vault.list_user_reports(user.id):
                created_at = row.get("created_at")
                items.append(
                    {
                        "filename": row["filename"],
                        "project_slug": row.get("project_slug"),
                        "size_bytes": row.get("size_bytes", 0),
                        "modified_at": (
                            created_at.timestamp() if hasattr(created_at, "timestamp") else created_at
                        ),
                        "scope": "private",
                    }
                )
        except Exception:
            pass

    files = sorted(
        REPORTS_DIR.glob("*.md"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for f in files:
        items.append(
            {
                "filename": f.name,
                "size_bytes": f.stat().st_size,
                "modified_at": f.stat().st_mtime,
                "scope": "public",
            }
        )
    return {"reports": items}


@app.get("/api/reports/{filename}")
async def get_report(
    filename: str,
    user: AuthUser | None = Depends(get_optional_user),
):
    if "/" in filename or "\\" in filename or ".." in filename or filename in {"", "."}:
        raise HTTPException(status_code=404, detail="Report not found.")
    clean = Path(filename).name
    if clean != filename:
        raise HTTPException(status_code=404, detail="Report not found.")

    if _cloud_vault_active() and user is not None:
        try:
            private_md = vault.get_user_report(user.id, clean)
            if private_md is not None:
                return PlainTextResponse(private_md, media_type="text/markdown")
        except Exception:
            pass

    target = (REPORTS_DIR / clean).resolve()
    if REPORTS_DIR.resolve() not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="Report not found.")
    return PlainTextResponse(target.read_text(encoding="utf-8"), media_type="text/markdown")