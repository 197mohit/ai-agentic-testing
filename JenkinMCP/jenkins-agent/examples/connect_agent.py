"""
JenkinsMCP server se connect karo aur tools call karo.

Prerequisites:
    pip install mcp

Server pehle start hona chahiye:
    SERVER_TRANSPORT=sse python server.py
    ya
    docker-compose up   (from JenkinMCP/ directory)
"""

import asyncio
import json

from mcp import ClientSession
from mcp.client.sse import sse_client

# ── Config ─────────────────────────────────────────────────────────
SERVER_URL = "http://localhost:8000/sse"
AUTH_TOKEN = ""  # MCP_AUTH_TOKEN se match karna chahiye; empty = no auth


async def demo():
    headers = {"Authorization": f"Bearer {AUTH_TOKEN}"} if AUTH_TOKEN else {}

    async with sse_client(SERVER_URL, headers=headers) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("Connected to Jenkins MCP Server\n")

            # ── 1. Available tools list karo ───────────────────────
            tools = await session.list_tools()
            print(f"Available tools ({len(tools.tools)}):")
            for t in tools.tools:
                print(f"  - {t.name}")
            print()

            # ── 2. Service lookup ──────────────────────────────────
            result = await session.call_tool(
                "lookup_service_tool",
                {"service_name": "theia"},
            )
            print("Theia service info:")
            print(" ", result.content[0].text)
            print()

            # ── 3. Find which branch is on qa12 ───────────────────
            result = await session.call_tool(
                "find_builds_by_param",
                {
                    "job_name": "Preprod-BnR/Deploy-theia-service-e2e",
                    "param_name": "Profile",
                    "param_value": "qa12",
                },
            )
            print("Recent qa12 deploys for theia:")
            data = json.loads(result.content[0].text)
            for build in data[:3]:
                print(f"  Build #{build.get('number')} — branch: {build.get('branch', 'unknown')}")
            print()

            # ── 4. Regression run karo (commented out by default) ─
            # result = await session.call_tool(
            #     "run_regression",
            #     {"profile": "qa12", "branch": "RU_2_Feb_2026"},
            # )
            # run_id = json.loads(result.content[0].text)["run_id"]
            # print("Regression started:", run_id)


if __name__ == "__main__":
    asyncio.run(demo())
