import asyncio
import json
import os
import sys

import typer
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from leadflow.core.pipeline import STAGES, Pipeline
from leadflow.llm.client import Ollama
from leadflow.models import Summary
from leadflow.server import WORKFLOW


async def drive(request: str, upload: bool = False) -> None:
    pipeline = Pipeline()
    model = Ollama(pipeline.cfg)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "leadflow.server"],
        env={
            k: v
            for k, v in os.environ.items()
            if k.startswith("LEADFLOW_") or k == "HUBSPOT_SERVICE_KEY"
        },
    )
    async with Client(params) as client:
        catalog = {tool.name: tool for tool in (await client.list_tools()).tools}
        history: list[Summary] = [
            {"role": "system", "content": WORKFLOW},
            {"role": "user", "content": request},
        ]
        run_id = ""
        for name in STAGES:
            tool = catalog[name]
            spec = {
                "type": "function",
                "function": {
                    "name": name,
                    "description": tool.description,
                    "parameters": tool.input_schema,
                },
            }
            response = model.chat(messages=history, tools=[spec])
            msg = response["message"]
            calls = msg.get("tool_calls", [])
            if not calls or calls[0]["function"]["name"] != name:
                if not run_id:
                    raise ValueError(
                        "Model could not determine input. Include the event name and spreadsheet path."
                    )
                args = {"run_id": run_id}
            else:
                args = calls[0]["function"]["arguments"] if not run_id else {"run_id": run_id}
                history.append(msg)
            result = await client.call_tool(name, args)
            if result.is_error or not result.structured_content:
                raise ValueError(str(result.content))
            summary = result.structured_content
            run_id = summary["run_id"]
            typer.echo(f"{name} {json.dumps(summary)}")
            history.append({"role": "tool", "tool_name": name, "content": json.dumps(summary)})
        if upload and not summary["offline"]:
            fingerprint = summary["plan_hash"]
            typer.echo(str(pipeline.root / "runs" / run_id / "plan.json"))
            if typer.confirm("Have you reviewed this plan and want to write to HubSpot?"):
                pipeline.approve(run_id, fingerprint)
                uploaded = await client.call_tool(
                    "upload_to_hubspot",
                    {"run_id": run_id, "plan_hash": fingerprint, "confirm": True},
                )
                typer.echo(uploaded.content)


def agent(request: str, upload: bool = False) -> None:
    """Process a natural-language event request through MCP. --upload enables a final human prompt."""
    asyncio.run(drive(request, upload))


def main() -> None:
    typer.run(agent)
