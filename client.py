import asyncio
import os
import sys
from dotenv import load_dotenv
from google import genai
from google.genai import types
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()

MODEL_NAME = "gemini-3.5-flash-lite"


def extract_tool_text(result) -> str:
    """Extracts plain text from an MCP v2 CallToolResult."""
    parts = []
    for item in result.content:
        if hasattr(item, "text"):
            parts.append(item.text)
        else:
            parts.append(str(item))
    return "\n".join(parts) if parts else "Tool returned no output."


async def run_agent() -> None:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("Error: GEMINI_API_KEY not found in .env")
        return

    gemini = genai.Client(api_key=api_key)

    # Launch server.py using the same Python interpreter (your active venv)
    server_params = StdioServerParameters(
        command=sys.executable,
        args=["server.py"],
    )

    print("Connecting to SQL-Analyst MCP server...")
    async with Client(stdio_client(server_params)) as mcp_client:
        # 1. Read the database schema resource upfront
        schema_res = await mcp_client.read_resource("schema://overview")
        schema_text = "\n".join(
            c.text for c in schema_res.contents if hasattr(c, "text")
        )

        # 2. Discover MCP tools and convert them to Gemini FunctionDeclarations
        tool_list = await mcp_client.list_tools()
        declarations = [
            types.FunctionDeclaration(
                name=tool.name,
                description=tool.description or "",
                parameters_json_schema=tool.input_schema,
            )
            for tool in tool_list.tools
        ]
        gemini_tools = [types.Tool(function_declarations=declarations)]

        system_instruction = (
            "You are a helpful SQL Data Analyst connected to a live SQLite database via MCP tools. "
            "Always use the provided tools to query real data—never guess numbers. "
            "If a SQL query returns an error, inspect the error, fix the SQL, and retry.\n\n"
            f"Database Schema:\n{schema_text}"
        )

        print(f"Connected! Loaded {len(declarations)} tools: {[t.name for t in tool_list.tools]}")
        print("Ask a question about sample.db (type 'exit' to quit).\n")

        # Keep conversation history across turns
        history: list[types.Content] = []

        while True:
            user_input = input("You: ").strip()
            if not user_input:
                continue
            if user_input.lower() in {"exit", "quit"}:
                break

            history.append(
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=user_input)],
                )
            )

            # Agentic tool-calling loop (max 8 tool hops per turn)
            # Agentic tool-calling loop (max 8 tool hops per turn)
            for _ in range(8):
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
                    break

                candidate_content = response.candidates[0].content
                history.append(candidate_content)

                # If Gemini didn't request any tool calls, we have our final answer
                if not response.function_calls:
                    print(f"\nAnalyst: {response.text}\n")
                    break

                # Execute each requested MCP tool call and send results back to Gemini
                tool_response_parts = []
                for call in response.function_calls:
                    args = dict(call.args) if call.args else {}
                    print(f"  [Tool Call] {call.name}({args})")

                    mcp_result = await mcp_client.call_tool(call.name, args)
                    output_text = extract_tool_text(mcp_result)
                    print(f"  [Tool Result] {output_text[:120]}")

                    tool_response_parts.append(
                        types.Part.from_function_response(
                            name=call.name,
                            response={"result": output_text},
                        )
                    )

                history.append(
                    types.Content(role="user", parts=tool_response_parts)
                )


if __name__ == "__main__":
    asyncio.run(run_agent())