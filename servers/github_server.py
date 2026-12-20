import base64
import os
import re
from pathlib import Path
import httpx
from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

mcp = MCPServer("GitHub-Inspector")

GITHUB_API = "https://api.github.com"
MAX_CHARS = 5000
REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _get_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "bug-investigator-mcp",
    }
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _resolve_repo(repo: str) -> tuple[str | None, str | None]:
    target = (
        repo
        or os.getenv("ACTIVE_GITHUB_REPO", "")
        or os.getenv("DEFAULT_GITHUB_REPO", "")
    ).strip()
    if not target:
        return None, "Error: No repo provided and no active/default GitHub repo configured."
    if not REPO_PATTERN.match(target):
        return None, f"Error: Invalid repo format '{target}'. Expected 'owner/repo'."
    return target, None


def _truncate(text: str, limit: int = MAX_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n... [output truncated to protect context window]"


def _format_http_error(resp: httpx.Response, context: str) -> str:
    if resp.status_code == 401:
        return "GitHub API Error (401): Invalid or expired GITHUB_TOKEN."
    if resp.status_code == 403:
        return "GitHub API Error (403): Rate limit exceeded or token lacks read permission."
    if resp.status_code == 404:
        return f"GitHub API Error (404): Not found while accessing {context}."
    return f"GitHub API Error ({resp.status_code}): {resp.text[:300]}"


@mcp.tool()
async def get_recent_commits(repo: str = "", limit: int = 5) -> str:
    """Fetches the most recent commits for a GitHub repository ('owner/repo')."""
    target, err = _resolve_repo(repo)
    if err:
        return err

    per_page = min(max(limit, 1), 15)
    url = f"{GITHUB_API}/repos/{target}/commits"

    try:
        async with httpx.AsyncClient(
    headers=_get_headers(),
    timeout=15.0,
    follow_redirects=True,
) as client:
            resp = await client.get(url, params={"per_page": per_page})
        if resp.status_code != 200:
            return _format_http_error(resp, f"commits for {target}")

        commits = resp.json()
        if not commits:
            return f"No commits found in {target}."

        lines = [f"Recent commits in {target}:"]
        for c in commits:
            sha = c["sha"][:7]
            full_sha = c["sha"]
            author = c["commit"]["author"]["name"]
            date = c["commit"]["author"]["date"]
            message = c["commit"]["message"].splitlines()[0]
            lines.append(f"- {sha} ({full_sha}) | {date} | {author}: {message}")
        return "\n".join(lines)
    except httpx.HTTPError as e:
        return f"Network error contacting GitHub: {e}"


@mcp.tool()
async def get_commit_diff(sha: str, repo: str = "") -> str:
    """Fetches changed files and code diffs for a specific commit SHA."""
    target, err = _resolve_repo(repo)
    if err:
        return err

    clean_sha = sha.strip()
    if not re.match(r"^[A-Za-z0-9_.-]+$", clean_sha):
        return "Error: Invalid commit SHA."

    url = f"{GITHUB_API}/repos/{target}/commits/{clean_sha}"

    try:
        async with httpx.AsyncClient(headers=_get_headers(), timeout=15.0) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            return _format_http_error(resp, f"commit {clean_sha} in {target}")

        data = resp.json()
        msg = data["commit"]["message"]
        stats = data.get("stats", {})
        parts = [
            f"Commit: {data['sha'][:7]} in {target}",
            f"Message: {msg}",
            f"Stats: +{stats.get('additions', 0)} / -{stats.get('deletions', 0)}",
            "---",
        ]

        for f in data.get("files", []):
            filename = f["filename"]
            status = f["status"]
            patch = f.get("patch", "[binary file or diff too large to display]")
            parts.append(f"File: {filename} ({status})\n{patch}\n---")

        return _truncate("\n".join(parts))
    except httpx.HTTPError as e:
        return f"Network error contacting GitHub: {e}"


@mcp.tool()
async def read_repo_file(file_path: str = "", repo: str = "", ref: str = "") -> str:
    """Reads a text file from a GitHub repo, or lists files if file_path is a directory."""
    target, err = _resolve_repo(repo)
    if err:
        return err

    clean_path = file_path.strip().lstrip("/")
    url = f"{GITHUB_API}/repos/{target}/contents/{clean_path}"
    params = {"ref": ref.strip()} if ref.strip() else None

    try:
        async with httpx.AsyncClient(headers=_get_headers(), timeout=15.0) as client:
            resp = await client.get(url, params=params)
        if resp.status_code != 200:
            return _format_http_error(resp, f"'{clean_path or '/'}' in {target}")

        data = resp.json()

        # Directory listing fallback
        if isinstance(data, list):
            items = [f"- [{item['type']}] {item['path']}" for item in data]
            return f"Directory '{clean_path or '/'}' in {target}:\n" + "\n".join(items)

        if data.get("encoding") == "base64" and "content" in data:
            decoded = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
            return _truncate(f"File: {data['path']} ({target})\n---\n{decoded}")

        return f"Unable to read '{clean_path}': unsupported file type or size."
    except httpx.HTTPError as e:
        return f"Network error contacting GitHub: {e}"


if __name__ == "__main__":
    mcp.run()