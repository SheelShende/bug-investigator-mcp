import argparse
import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai import types
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT_DIR = Path(__file__).resolve().parent
PROJECTS_FILE = ROOT_DIR / "projects.json"
load_dotenv(ROOT_DIR / ".env")

MODEL_NAME = "gemini-3.5-flash-lite"

SERVERS: dict[str, Path] = {
    "logs": ROOT_DIR / "servers" / "logs_server.py",
    "github": ROOT_DIR / "servers" / "github_server.py",
    "db": ROOT_DIR / "servers" / "db_server.py",
}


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


def build_server_env(project_name: str, cfg: dict) -> dict[str, str]:
    """Builds the subprocess environment by extending os.environ with active project config."""
    env = os.environ.copy()

    # Non-secret project routing values
    env["ACTIVE_PROJECT"] = project_name
    env["ACTIVE_GITHUB_REPO"] = str(cfg.get("github_repo", ""))
    env["ACTIVE_LOG_PROVIDER"] = str(cfg.get("log_provider", "file"))
    env["ACTIVE_LOG_TARGET"] = str(cfg.get("log_target", "data/prod.log"))
    env["ACTIVE_DB_TYPE"] = str(cfg.get("db_type", "sqlite"))
    env["ACTIVE_DB_TARGET"] = str(cfg.get("db_target", "data/sample.db"))

    # Resolve secret indirections from .env (projects.json stores env var names, not raw keys)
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


async def run_investigator(project_name: str, cfg: dict) -> None:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("Error: GEMINI_API_KEY not found in .env")
        return

    gemini = genai.Client(api_key=api_key)
    server_env = build_server_env(project_name, cfg)

    print(f"Active Project : {project_name} ({cfg.get('description', '')})")
    print(f"GitHub Repo    : {server_env['ACTIVE_GITHUB_REPO']}")
    print(f"Logs Source    : {server_env['ACTIVE_LOG_PROVIDER']} -> {server_env['ACTIVE_LOG_TARGET']}")
    print(f"Database       : {server_env['ACTIVE_DB_TYPE']} -> {server_env['ACTIVE_DB_TARGET']}")
    print("Booting MCP servers...")

    async with AsyncExitStack() as stack:
        clients: dict[str, Client] = {}
        tool_router: dict[str, tuple[str, Client]] = {}
        declarations: list[types.FunctionDeclaration] = []

        # 1. Start all 3 MCP servers with the injected project environment
        for server_name, script_path in SERVERS.items():
            if not script_path.exists():
                print(f"Error: Missing server file at {script_path}")
                return

            params = StdioServerParameters(
                command=sys.executable,
                args=[str(script_path)],
                env=server_env,
            )
            mcp_client = await stack.enter_async_context(Client(stdio_client(params)))
            clients[server_name] = mcp_client

            tool_list = await mcp_client.list_tools()
            tool_names = []
            for tool in tool_list.tools:
                if tool.name in tool_router:
                    continue
                tool_router[tool.name] = (server_name, mcp_client)
                tool_names.append(tool.name)
                declarations.append(
                    types.FunctionDeclaration(
                        name=tool.name,
                        description=f"[{server_name}] {tool.description or ''}",
                        parameters_json_schema=tool.input_schema,
                    )
                )

            print(f"  Connected [{server_name}] -> {tool_names}")

        # 2. Preload the active project's database schema
        schema_text = ""
        try:
            schema_res = await clients["db"].read_resource("schema://overview")
            schema_text = "\n".join(
                c.text for c in schema_res.contents if hasattr(c, "text")
            )
        except Exception as e:
            print(f"  [Warning] Could not preload DB schema: {e}")

        gemini_tools = [types.Tool(function_declarations=declarations)]

        system_instruction = (
            f"You are a Production Bug Investigator AI agent investigating project '{project_name}'.\n"
            "You are connected to three live systems via MCP:\n"
            "1. Production Logs (logs) — inspect error counts, tracebacks, and log searches.\n"
            "2. GitHub Repository (github) — inspect recent commits, code diffs, and source files.\n"
            "3. Production Database (db) — inspect table schemas, run strictly read-only SQL, and export Markdown reports.\n\n"
            "Investigation workflow:\n"
            "- Always verify facts across tools before drawing conclusions—never guess.\n"
            "- Correlate log tracebacks with recent GitHub commits/diffs and confirm against the live DB schema.\n"
            "- Present exact error, offending commit SHA & file, database evidence, and a concrete fix.\n"
            f"- Active GitHub repository: {server_env['ACTIVE_GITHUB_REPO']}\n\n"
            f"Database Schema Overview:\n{schema_text}"
        )

        print(f"\nReady! {len(declarations)} tools loaded across {len(clients)} MCP servers.")
        print("Describe an incident to investigate (type 'exit' to quit).\n")

        history: list[types.Content] = []

        while True:
            try:
                user_input = input(f"[{project_name}] You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nShutting down MCP servers...")
                break

            if not user_input:
                continue
            if user_input.lower() in {"exit", "quit"}:
                print("Shutting down MCP servers...")
                break

            history.append(
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=user_input)],
                )
            )

            for _ in range(12):
                response = None
                for attempt in range(1, 4):
                    try:
                        response = await gemini.aio.models.generate_content(
                            model=MODEL_NAME,
                            contents=history,
                            config=types.GenerateContentConfig(
                                system_instruction=system_instruction,
                                tools=gemini_tools,
                                temperature=0.1,
                            ),
                        )
                        break
                    except genai.errors.APIError as e:
                        if e.code in {429, 503} and attempt < 3:
                            wait = attempt * 2
                            print(f"  [API busy ({e.code}), retrying in {wait}s...]")
                            await asyncio.sleep(wait)
                        else:
                            print(f"\n[API Error {e.code}]: {e.message}\n")
                            response = None
                            break

                if response is None:
                    if history and history[-1].role == "user":
                        history.pop()
                    break

                if not response.candidates or not response.candidates[0].content:
                    print("\nInvestigator: (No response returned by model)\n")
                    break

                candidate_content = response.candidates[0].content
                history.append(candidate_content)

                if not response.function_calls:
                    print(f"\nInvestigator:\n{response.text}\n")
                    break

                tool_response_parts = []
                for call in response.function_calls:
                    args = dict(call.args) if call.args else {}
                    route = tool_router.get(call.name)

                    if not route:
                        output_text = f"Error: Unknown tool '{call.name}'."
                        print(f"  [Router Error] {output_text}")
                    else:
                        server_name, target_client = route
                        print(f"  [{server_name} -> {call.name}]({args})")
                        try:
                            mcp_result = await target_client.call_tool(call.name, args)
                            output_text = extract_tool_text(mcp_result)
                        except Exception as e:
                            output_text = f"Tool execution error: {e}"

                        preview = output_text.replace("\n", " ")[:120]
                        print(f"    -> {preview}")

                    tool_response_parts.append(
                        types.Part.from_function_response(
                            name=call.name,
                            response={"result": output_text},
                        )
                    )

                history.append(
                    types.Content(role="user", parts=tool_response_parts)
                )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Production Bug Investigator — Multi-Project MCP Agent"
    )
    parser.add_argument(
        "-p", "--project",
        help="Project profile name from projects.json (defaults to default_project).",
    )
    parser.add_argument(
        "-l", "--list",
        action="store_true",
        help="List all configured project profiles and exit.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    registry = load_registry()

    if args.list:
        default_name = registry.get("default_project")
        print("Configured projects in projects.json:")
        for name, cfg in registry.get("projects", {}).items():
            marker = " (default)" if name == default_name else ""
            print(f"  - {name}{marker}: {cfg.get('description', '')} [{cfg.get('github_repo', '')}]")
        return

    project_name, cfg = resolve_project(registry, args.project)
    asyncio.run(run_investigator(project_name, cfg))


if __name__ == "__main__":
    main()