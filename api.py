import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from google.genai import types
from pydantic import BaseModel, Field
from agent import (
    REPORTS_DIR,
    InvestigatorSession,
    load_registry,
    resolve_project,
)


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
)


class InvestigateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=4000)
    project: str | None = None
    session_id: str | None = None


def _sse_frame(event_name: str, payload: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload)}\n\n"


@app.get("/api/health")
async def health():
    return {"status": "ok", "loaded_projects": pool.loaded_names()}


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
    return {"default_project": default_name, "projects": items}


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
async def investigate(req: InvestigateRequest):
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