import asyncio
from pathlib import Path

from mcp.client import Client

from leadflow.core.pipeline import STAGES
from leadflow.server import mcp


def test_mcp() -> None:
    Path("sample.csv").write_text("Name,Email\nErin Jones,erin@firm.com\n")

    async def session() -> None:
        async with Client(mcp) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert set(tools) == {*STAGES, "upload_to_hubspot", "get_run_report"}
            annotation = tools["upload_to_hubspot"].annotations
            assert annotation and annotation.destructive_hint
            assert (
                await client.call_tool("start_run", {"path": "../bad.csv", "event_name": "Demo"})
            ).is_error
            result = await client.call_tool(
                "start_run", {"path": "sample.csv", "event_name": "Demo"}
            )
            assert result.structured_content
            args = {"run_id": result.structured_content["run_id"]}
            for stage in STAGES[1:]:
                result = await client.call_tool(stage, args)
                assert not result.is_error, result.content
            assert result.structured_content and result.structured_content["create"] == 1
            assert (
                await client.call_tool(
                    "upload_to_hubspot", {**args, "plan_hash": "bogus", "confirm": True}
                )
            ).is_error
            assert (await client.call_tool("get_run_report", args)).structured_content
            assert (await client.list_prompts()).prompts
            assert (await client.read_resource(f"leadflow://runs/{args['run_id']}/report")).contents

    asyncio.run(session())
