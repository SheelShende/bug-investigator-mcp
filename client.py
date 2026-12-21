import argparse
import asyncio
from google.genai import types
from agent import InvestigatorSession, load_registry, resolve_project


async def run_cli(project_name: str, cfg: dict) -> None:
    print(f"Booting Production Bug Investigator for '{project_name}'...")

    async with InvestigatorSession(project_name, cfg) as session:
        status = session.get_status()
        print(f"Active Project : {status['project']} ({status['description']})")
        print(f"GitHub Repo    : {status['github_repo']}")
        print(f"Logs Source    : {status['log_provider']} -> {status['log_target']}")
        print(f"Database       : {status['db_type']} -> {status['db_target']}")

        for srv, tools in status["servers"].items():
            print(f"  Connected [{srv}] -> {tools}")

        if status["schema_warning"]:
            print(f"  [Warning] Could not preload DB schema: {status['schema_warning']}")

        print(f"\nReady! {status['total_tools']} tools loaded across {len(status['servers'])} MCP servers.")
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

            async for event in session.investigate(user_input, history):
                etype = event["type"]
                if etype == "status":
                    print(f"  [Status] {event['message']}")
                elif etype == "tool_call":
                    print(f"  [{event['server']} -> {event['tool']}]({event['args']})")
                elif etype == "tool_result":
                    print(f"    -> {event['preview']}")
                elif etype == "answer":
                    print(f"\nInvestigator:\n{event['text']}\n")
                elif etype == "error":
                    print(f"\n[Error] {event['message']}\n")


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
    asyncio.run(run_cli(project_name, cfg))


if __name__ == "__main__":
    main()