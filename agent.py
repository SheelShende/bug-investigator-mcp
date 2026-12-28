import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT_DIR = Path(__file__).resolve().parent
PROJECTS_FILE = ROOT_DIR / "projects.json"
REPORTS_DIR = ROOT_DIR / "reports"
REPORTS_DIR.mkdir(exist_ok=True)

load_dotenv(ROOT_DIR / ".env")

MODEL_NAME = "gemini-3.5-flash-lite"

SERVERS: dict[str, Path] = {
    "logs": ROOT_DIR / "servers" / "logs_server.py",
    "github": ROOT_DIR / "servers" / "github_server.py",
    "db": ROOT_DIR / "servers" / "db_server.py",
}

# Host secrets excluded from all child MCP subprocesses
HOST_SECRET_ENV_KEYS = (
    "GEMINI_API_KEY",
    "VAULT_DATABASE_URL",
    "VAULT_ENCRYPTION_KEYS",
    "SUPABASE_URL",
    "SUPABASE_PUBLISHABLE_KEY",
)

# Minimal OS environment forwarded to isolated cloud-vault subprocesses
SAFE_BASE_ENV_KEYS = (
    "PATH",
    "HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "PYTHONIOENCODING",
    "PYTHONPATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "SYSTEMDRIVE",
    "PROGRAMDATA",
)


def load_registry() -> dict:
    if not PROJECTS_FILE.exists():
        raise FileNotFoundError(f"Missing project registry at {PROJECTS_FILE}")
    return json.loads(PROJECTS_FILE.read_text(encoding="utf-8"))


def resolve_project(registry: dict, requested: str | None) -> tuple[str, dict]:
    projects = registry.get("projects", {})
    name = requested or registry.get("default_project")
    if not name or name not in projects:
        available = ", ".join(projects.keys()) or "(none)"
        raise ValueError(f"Unknown project '{name}'. Available projects: {available}")
    return name, projects[name]


def build_server_env(
    project_name: str,
    cfg: dict,
    runtime_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Builds an isolated subprocess environment for one project's MCP servers."""
    if runtime_env is not None:
        # Start from a minimal OS allowlist so host secrets cannot leak into user projects
        env = {k: os.environ[k] for k in SAFE_BASE_ENV_KEYS if k in os.environ}
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env["ACTIVE_PROJECT"] = project_name
        env["ACTIVE_GITHUB_REPO"] = str(cfg.get("github_repo", ""))
        env["ACTIVE_LOG_PROVIDER"] = str(cfg.get("log_provider", "render"))
        env["ACTIVE_LOG_TARGET"] = str(cfg.get("log_target", ""))
        env["ACTIVE_DB_TYPE"] = str(cfg.get("db_type", "postgres"))
        env["ACTIVE_DB_TARGET"] = ""
        env.setdefault("DB_REDACT_MODE", os.getenv("DB_REDACT_MODE", "full"))

        for key, value in runtime_env.items():
            if value is not None and key not in HOST_SECRET_ENV_KEYS:
                env[key] = str(value)
        return env

    env = os.environ.copy()
    for secret_key in HOST_SECRET_ENV_KEYS:
        env.pop(secret_key, None)

    db_type = str(cfg.get("db_type", "sqlite"))
    env["ACTIVE_PROJECT"] = project_name
    env["ACTIVE_GITHUB_REPO"] = str(cfg.get("github_repo", ""))
    env["ACTIVE_LOG_PROVIDER"] = str(cfg.get("log_provider", "file"))
    env["ACTIVE_LOG_TARGET"] = str(cfg.get("log_target", "data/prod.log"))
    env["ACTIVE_DB_TYPE"] = db_type
    env["ACTIVE_DB_TARGET"] = (
        str(cfg.get("db_target", "data/sample.db")) if db_type == "sqlite" else ""
    )

    gh_token_var = cfg.get("github_token_env")
    if gh_token_var and os.getenv(gh_token_var):
        env["GITHUB_TOKEN"] = os.getenv(gh_token_var, "")

    log_key_var = cfg.get("log_api_key_env")
    if log_key_var and os.getenv(log_key_var):
        env["ACTIVE_LOG_API_KEY"] = os.getenv(log_key_var, "")

    db_url_var = cfg.get("db_url_env")
    if db_url_var and os.getenv(db_url_var):
        env["ACTIVE_DB_URL"] = os.getenv(db_url_var, "")

    return env


def extract_tool_text(result) -> str:
    """Extracts plain text from an MCP v2 CallToolResult."""
    parts = []
    for item in result.content:
        if hasattr(item, "text"):
            parts.append(item.text)
        else:
            parts.append(str(item))
    return "\n".join(parts) if parts else "Tool returned no output."


class InvestigatorSession:
    """Manages persistent MCP server subprocesses and runs streaming Gemini investigations."""

    def __init__(
        self,
        project_name: str,
        cfg: dict,
        api_key: str | None = None,
        runtime_env: dict[str, str] | None = None,
    ):
        self.project_name = project_name
        self.cfg = cfg
        self._is_isolated = runtime_env is not None
        self.api_key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY not found in .env")

        self.server_env = build_server_env(project_name, cfg, runtime_env=runtime_env)
        self.gemini = genai.Client(api_key=self.api_key)

        self.clients: dict[str, Client] = {}
        self.tool_router: dict[str, tuple[str, Client]] = {}
        self.server_tools: dict[str, list[str]] = {}
        self.gemini_tools: list[types.Tool] = []
        self.system_instruction: str = ""
        self.schema_warning: str | None = None

        self._ready_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._lifecycle_task: asyncio.Task | None = None
        self._boot_error: Exception | None = None
        self._query_lock = asyncio.Lock()

    async def _lifecycle_runner(self) -> None:
        """Owns AsyncExitStack in one dedicated task so enter/exit share a task scope."""
        try:
            async with AsyncExitStack() as stack:
                declarations: list[types.FunctionDeclaration] = []

                for server_name, script_path in SERVERS.items():
                    if not script_path.exists():
                        raise FileNotFoundError(f"Missing server file at {script_path}")

                    params = StdioServerParameters(
                        command=sys.executable,
                        args=[str(script_path)],
                        env=self.server_env,
                    )
                    mcp_client = await stack.enter_async_context(Client(stdio_client(params)))
                    self.clients[server_name] = mcp_client

                    tool_list = await mcp_client.list_tools()
                    names: list[str] = []
                    for tool in tool_list.tools:
                        if tool.name in self.tool_router:
                            continue
                        # Prevent private cloud sessions from writing to the shared disk reports/ dir
                        if self._is_isolated and tool.name == "export_markdown_report":
                            continue
                        self.tool_router[tool.name] = (server_name, mcp_client)
                        names.append(tool.name)
                        declarations.append(
                            types.FunctionDeclaration(
                                name=tool.name,
                                description=f"[{server_name}] {tool.description or ''}",
                                parameters_json_schema=tool.input_schema,
                            )
                        )
                    self.server_tools[server_name] = names

                schema_text = ""
                try:
                    schema_res = await self.clients["db"].read_resource("schema://overview")
                    schema_text = "\n".join(
                        c.text for c in schema_res.contents if hasattr(c, "text")
                    )
                except Exception as e:
                    self.schema_warning = str(e)

                db_line = (
                    "3. Production Database (db) — inspect table schemas and run strictly read-only SQL. "
                    "(Server-side Markdown export is disabled for private cloud sessions; users can download via the UI 'Export .md' button.)\n\n"
                    if self._is_isolated
                    else "3. Production Database (db) — inspect table schemas, run strictly read-only SQL, and export Markdown reports.\n\n"
                )

                self.gemini_tools = [types.Tool(function_declarations=declarations)]
                self.system_instruction = (
                    f"You are a Production Bug Investigator AI agent investigating project '{self.project_name}'.\n"
                    "You are connected to three live systems via MCP:\n"
                    "1. Production Logs (logs) — inspect error counts, tracebacks, and log searches.\n"
                    "2. GitHub Repository (github) — inspect recent commits, code diffs, and source files.\n"
                    f"{db_line}"
                    "Investigation workflow:\n"
                    "- Always verify facts across tools before drawing conclusions—never guess.\n"
                    "- Correlate log tracebacks with recent GitHub commits/diffs and confirm against the live DB schema.\n"
                    "- Present exact error, offending commit SHA & file, database evidence, and a concrete fix.\n"
                    f"- Active GitHub repository: {self.server_env['ACTIVE_GITHUB_REPO']}\n\n"
                    f"Database Schema Overview:\n{schema_text}"
                )

                self._ready_event.set()
                await self._stop_event.wait()
        except Exception as exc:
            self._boot_error = exc
            self._ready_event.set()

    async def start(self) -> None:
        if self._lifecycle_task is not None:
            return
        self._lifecycle_task = asyncio.create_task(self._lifecycle_runner())
        await self._ready_event.wait()
        if self._boot_error is not None:
            await self.stop()
            raise self._boot_error

    async def stop(self) -> None:
        self._stop_event.set()
        if self._lifecycle_task is not None:
            try:
                await self._lifecycle_task
            except asyncio.CancelledError:
                pass
            finally:
                self._lifecycle_task = None

    async def __aenter__(self) -> "InvestigatorSession":
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.stop()

    def get_status(self) -> dict:
        db_type = self.server_env["ACTIVE_DB_TYPE"]
        db_display = (
            self.cfg.get("db_url_env", "ACTIVE_DB_URL")
            if db_type != "sqlite"
            else self.server_env["ACTIVE_DB_TARGET"]
        )
        return {
            "project": self.project_name,
            "description": self.cfg.get("description", ""),
            "github_repo": self.server_env["ACTIVE_GITHUB_REPO"],
            "log_provider": self.server_env["ACTIVE_LOG_PROVIDER"],
            "log_target": self.server_env["ACTIVE_LOG_TARGET"],
            "db_type": db_type,
            "db_target": db_display,
            "servers": self.server_tools,
            "total_tools": sum(len(v) for v in self.server_tools.values()),
            "schema_warning": self.schema_warning,
        }

    async def investigate(
        self,
        prompt: str,
        history: list[types.Content],
        max_hops: int = 12,
    ) -> AsyncIterator[dict]:
        """Runs one user turn and yields structured trace events as they happen."""
        async with self._query_lock:
            history.append(
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=prompt)],
                )
            )

            for hop in range(1, max_hops + 1):
                response = None
                for attempt in range(1, 4):
                    try:
                        response = await self.gemini.aio.models.generate_content(
                            model=MODEL_NAME,
                            contents=history,
                            config=types.GenerateContentConfig(
                                system_instruction=self.system_instruction,
                                tools=self.gemini_tools,
                                temperature=0.1,
                            ),
                        )
                        break
                    except genai.errors.APIError as e:
                        if e.code in {429, 503} and attempt < 3:
                            wait = attempt * 2
                            yield {
                                "type": "status",
                                "message": f"Gemini API busy ({e.code}), retrying in {wait}s...",
                            }
                            await asyncio.sleep(wait)
                        else:
                            if history and history[-1].role == "user":
                                history.pop()
                            yield {
                                "type": "error",
                                "message": f"API Error {e.code}: {e.message}",
                            }
                            return

                if response is None:
                    if history and history[-1].role == "user":
                        history.pop()
                    yield {"type": "error", "message": "No response returned by model."}
                    return

                if not response.candidates or not response.candidates[0].content:
                    yield {"type": "answer", "text": "(No response returned by model)"}
                    return

                candidate_content = response.candidates[0].content
                history.append(candidate_content)

                if not response.function_calls:
                    yield {"type": "answer", "text": response.text or ""}
                    return

                tool_response_parts = []
                for call in response.function_calls:
                    args = dict(call.args) if call.args else {}
                    route = self.tool_router.get(call.name)

                    if not route:
                        server_name = "router"
                        if self._is_isolated and call.name == "export_markdown_report":
                            output_text = (
                                "Error: Server-side report export is disabled for private cloud "
                                "sessions. Ask the user to click 'Export .md' on your reply instead."
                            )
                        else:
                            output_text = f"Error: Unknown tool '{call.name}'."
                        yield {
                            "type": "tool_call",
                            "hop": hop,
                            "server": server_name,
                            "tool": call.name,
                            "args": args,
                        }
                    else:
                        server_name, target_client = route
                        yield {
                            "type": "tool_call",
                            "hop": hop,
                            "server": server_name,
                            "tool": call.name,
                            "args": args,
                        }
                        try:
                            mcp_result = await target_client.call_tool(call.name, args)
                            output_text = extract_tool_text(mcp_result)
                        except Exception as e:
                            output_text = f"Tool execution error: {e}"

                    yield {
                        "type": "tool_result",
                        "hop": hop,
                        "server": server_name,
                        "tool": call.name,
                        "preview": output_text.replace("\n", " ")[:140],
                        "output": output_text,
                    }

                    tool_response_parts.append(
                        types.Part.from_function_response(
                            name=call.name,
                            response={"result": output_text},
                        )
                    )

                history.append(types.Content(role="user", parts=tool_response_parts))

            yield {
                "type": "error",
                "message": f"Investigation reached the {max_hops}-hop limit before concluding.",
            }