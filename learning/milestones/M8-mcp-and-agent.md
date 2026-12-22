# M8 · The MCP server and the agent

> **Time:** 3–4 days · **Branch:** `feat/m8-mcp-agent` · **Brief:** 6.10, 6.11, 6.12

## Why this milestone exists

So far a person drives LeadFlow from the command line. Now an AI agent can drive it from one plain-English request. Because the core already exists and is tested, the MCP server is a thin layer: most of this milestone is about designing tools that a model uses *well* and *safely*, which is a skill in its own right.

## Learn first

- **MCP roles.** The **host** is the AI application (Claude Code, your agent). The **server** is your program. They talk over a **transport**; for local use that's **stdio**: the host starts your server as a subprocess and exchanges JSON-RPC messages over its stdin and stdout.
- **Tools, resources, prompts.** Tools are actions the model can call (with a name, description and input schema). Resources are data the host can read by URI (the run report). Prompts are reusable templates the user can pick ("Clean event leads").
- **The description is the interface.** The model never sees your code. It decides which tool to call, when, and with what arguments, purely from names, descriptions and schemas. Write them like documentation for a new colleague.
- **Context is a budget.** Every tool result goes into the model's context window. A 1,000-row result is slow, expensive, and pushes out the instructions. Return summaries plus a few examples.
- **Annotations.** Hints such as `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint` (talks to outside systems). Hosts use them to decide when to ask the user. They're hints to the host, not security: the server still enforces safety itself.
- **SDK version.** The brief targets the MCP Python SDK v2, where the high-level server class is `MCPServer` (v1 called it `FastMCP`). Read the SDK's "What's new in v2" and migration pages first (links in the brief). Code below follows the brief; **check every import and decorator against the current docs**, especially annotations, resources and the in-memory test client.

## Steps

### 1. Setup

```bash
git switch main && git pull && git switch -c feat/m8-mcp-agent
uv add "mcp>=2"
```

Check what got installed (`uv pip show mcp`) and skim its docs for the version you have.

Add a setting `input_dir: Path = Path("sample_data")`: the only directory `start_run` may read from.

### 2. Server skeleton (`server.py`)

```python
from mcp.server import MCPServer  # v2 name; verify against current docs

from leadflow.config import get_settings
from leadflow.core import pipeline
from leadflow.logging import configure_logging

mcp = MCPServer("LeadFlow")


def main() -> None:
    configure_logging(json=True)  # logs MUST go to stderr, never stdout
    mcp.run()  # stdio by default


if __name__ == "__main__":
    main()
```

The most common MCP bug: anything printed to **stdout** corrupts the JSON-RPC stream and the host disconnects with a confusing error. Make sure structlog writes to `sys.stderr` (`structlog.PrintLoggerFactory(file=sys.stderr)`), and never use `print` in server code.

Add a script entry in `pyproject.toml`: `leadflow-mcp = "leadflow.server:main"`.

### 3. The tools

Each tool is a few lines: validate input, call the core, return a summary model. Example of a well-described tool:

```python
@mcp.tool()
def find_duplicates(run_id: str) -> DedupeSummary:
    """Find leads in a run that refer to the same person.

    Use after clean_leads and before merge_duplicates. Compares likely pairs with
    rules, asks the local AI model only about borderline pairs, and groups matches.
    Nothing is merged yet and nothing is sent to HubSpot.

    Returns counts of pairs compared, duplicates found by rules and by the AI,
    clusters, pairs sent to human review, and up to 5 example clusters.
    Safe to run again; it replaces the previous result for this run.
    """
    return pipeline.find_duplicates(run_id, store(), get_settings())
```

What makes this description good: it says what the tool does, **when** to use it (and in what order), what it does **not** do, what it returns, and whether repeating it is safe.

Write all nine from the brief's table (`start_run`, `clean_leads`, `find_duplicates`, `merge_duplicates`, `enrich_leads`, `validate_leads`, `plan_upload`, `upload_to_hubspot`, `get_run_report`).

**`start_run` path safety.** The agent chooses the path, so the tool could be used to read any file on the machine. Resolve it and require it to be inside `input_dir`:

```python
def _safe_input_path(path: str) -> Path:
    base = get_settings().input_dir.resolve()
    p = (base / path).resolve() if not Path(path).is_absolute() else Path(path).resolve()
    if not p.is_relative_to(base):
        raise ValueError(f"Files must be inside {base}. Move the file there and try again.")
    if p.suffix.lower() not in {".csv", ".xlsx", ".xlsm"}:
        raise ValueError("Only .csv and .xlsx files are supported.")
    return p
```

**Summaries, not data.** Every summary model has small example lists (`examples: list[...] = Field(max_length=5)`) instead of full datasets. Where the user needs everything, return the *file path* of the CSV (`review_queue.csv`), not its rows.

### 4. Annotations, and the upload tool

```python
from mcp.types import ToolAnnotations  # verify location in v2


@mcp.tool(
    annotations=ToolAnnotations(
        title="Upload to HubSpot",
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=True,
    )
)
def upload_to_hubspot(run_id: str, plan_hash: str, confirm: bool = False) -> UploadResult:
    """Write the reviewed upload plan to HubSpot. THIS CHANGES THE CRM.

    Only call this after showing the user the plan from plan_upload and receiving
    their explicit approval in this conversation. Requires the plan_hash returned by
    plan_upload and confirm=true. Refuses if the plan changed after it was reviewed.
    """
    return pipeline.upload(run_id, plan_hash, confirm, store(), get_settings())
```

The other tools get `readOnlyHint=True` where they don't change anything (`get_run_report`, and `plan_upload` with respect to HubSpot), and `idempotentHint=True` where rerunning is safe.

The safety lives in `pipeline.upload` from M7: no confirm, no plan, or wrong hash means refusal, whatever the model says. The annotation just makes well-behaved hosts ask the user first. That's **defence in depth**: the prompt asks, the host asks, and the server refuses.

### 5. Errors the agent can act on

Turn expected failures into short, instructive messages. A helper:

```python
class LeadFlowError(Exception):
    """An expected problem with a message written for the agent."""
```

raised from the core with messages like:
- `"Run 3f9a has no clean stage yet. Call clean_leads first."`
- `"Plan hash does not match the latest plan for run 3f9a. Call plan_upload and show the user the new plan."`
- `"Ollama is not reachable at http://localhost:11434. Borderline pairs were sent to review instead."` (a warning in the summary, not an error)

Check how your SDK version turns an exception raised in a tool into an error result (it should be an `isError` tool result with your message, not a crash). Unexpected exceptions should be logged in full to stderr and returned as a short generic message, never a stack trace.

### 6. The run report: tool and resource

`get_run_report(run_id)` returns: counts at each stage, duplicates found by rules vs the AI, review reasons, rejected reasons, AI calls / cache hits / fallbacks / tokens / time per task, time per stage, and the latest plan summary and hash.

Expose the same thing as a resource so hosts can attach it as context:

```python
@mcp.resource("leadflow://runs/{run_id}/report")
def run_report_resource(run_id: str) -> str:
    """The run report for a LeadFlow run, as Markdown."""
    return render_report_markdown(pipeline.report(run_id, store()))
```

### 7. A prompt template

```python
@mcp.prompt()
def clean_event_leads(file_path: str, event_name: str, region: str = "LK") -> str:
    """Clean an event lead file and prepare a HubSpot upload plan for review."""
    return (
        f"Clean the event leads in {file_path} for the event '{event_name}' "
        f"(phone region {region}). Run the LeadFlow stages in order: start_run, "
        "clean_leads, find_duplicates, merge_duplicates, enrich_leads, validate_leads, "
        "plan_upload. After each stage give me a one-line summary. Then show me the "
        "upload plan summary, the review queue reasons and the plan hash. "
        "Do not call upload_to_hubspot until I explicitly approve."
    )
```

### 8. Test with the MCP Inspector

```bash
npx @modelcontextprotocol/inspector uv run leadflow-mcp
```

In the Inspector: list the tools and read each description and schema as if you were the model. Call `start_run` with a sample file, then each stage. Call `upload_to_hubspot` with a wrong hash and with `confirm=false` and confirm both refuse. Try `start_run` with `../../.env` and confirm it refuses.

### 9. Automated tests with an in-memory client

The SDK provides a way to connect a client to your server object in memory, without subprocesses. Find it in the v2 docs (search for "testing" or "in-memory"); the shape of a test is:

```python
async def test_tools_listed_with_schemas() -> None:
    async with connect_in_memory(mcp) as client:  # SDK-specific helper
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {
            "start_run",
            "clean_leads",
            "find_duplicates",
            "merge_duplicates",
            "enrich_leads",
            "validate_leads",
            "plan_upload",
            "upload_to_hubspot",
            "get_run_report",
        }
        assert tools["upload_to_hubspot"].annotations.destructiveHint is True
        assert "plan_hash" in tools["upload_to_hubspot"].inputSchema["required"]


async def test_upload_refuses_wrong_hash(prepared_run: str, respx_mock) -> None:
    async with connect_in_memory(mcp) as client:
        result = await client.call_tool(
            "upload_to_hubspot", {"run_id": prepared_run, "plan_hash": "wrong", "confirm": True}
        )
        assert result.isError
        assert not any(
            c.request.method == "POST" and "/batch/create" in str(c.request.url)
            for c in respx_mock.calls
        )
```

Use `pytest-asyncio` or `anyio`'s pytest plugin for async tests, a temporary `data_dir`, the fake LLM client, and respx for HubSpot.

### 10. Connect Claude Code

From the repo root:

```bash
claude mcp add leadflow -- uv run --directory "$PWD" leadflow-mcp
```

or commit a project-level `.mcp.json`:

```json
{
  "mcpServers": {
    "leadflow": { "command": "uv", "args": ["run", "leadflow-mcp"] }
  }
}
```

Then ask: *"Clean the leads in sample_data/gen/summit_badges.csv for the Colombo AI Summit and show me the upload plan."* Watch which tools it calls, in what order, and whether it stops before uploading. If it does something odd, the fix is usually a better tool description, not more code.

### 11. The free local agent (`agent.py`)

About 100 lines: an MCP client that starts your server, lists its tools, gives them to an Ollama model, and runs a tool-calling loop with a human gate before the upload.

```python
SYSTEM = """You operate LeadFlow, which cleans event leads for HubSpot.
Run stages in order: start_run, clean_leads, find_duplicates, merge_duplicates,
enrich_leads, validate_leads, plan_upload. Summarise each result in one line.
Report review items; never guess their values. Never call upload_to_hubspot
unless the user has approved the plan in this conversation."""

GATED = {"upload_to_hubspot"}


async def run_agent(request: str, model: str) -> None:
    params = StdioServerParameters(command="uv", args=["run", "leadflow-mcp"])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        mcp_tools = (await session.list_tools()).tools
        tools = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description or "",
                    "parameters": t.inputSchema,
                },
            }
            for t in mcp_tools
        ]
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": request}]
        for _step in range(20):  # hard cap on steps
            resp = ollama.chat(
                model=model, messages=messages, tools=tools, options={"temperature": 0}
            )
            messages.append(resp.message)
            if not resp.message.tool_calls:
                print(resp.message.content)
                answer = input("\nYou: ").strip()
                if answer.lower() in {"", "quit", "exit"}:
                    return
                messages.append({"role": "user", "content": answer})
                continue
            for call in resp.message.tool_calls:
                name, args = call.function.name, dict(call.function.arguments)
                if name in GATED and not ask_human(name, args):
                    content = "The user declined. Do not upload. Ask what they want to change."
                else:
                    result = await session.call_tool(name, args)
                    content = "\n".join(c.text for c in result.content if hasattr(c, "text"))
                messages.append({"role": "tool", "content": content, "tool_name": name})


def ask_human(name: str, args: dict[str, object]) -> bool:
    print(f"\nThe agent wants to call {name} with {args}.")
    return input("Type 'upload' to allow it: ").strip() == "upload"
```

Verify the MCP client imports and the Ollama tool-calling fields (`tool_calls`, `function.arguments`, the tool message format) against current docs. Use a model that supports tool calling (Qwen 2.5 does).

Notice the layers again: the system prompt says don't upload; the agent code asks the human before the gated tool; and even if both were bypassed, the server needs the right hash.

Add a CLI command: `uv run leadflow agent "Clean sample_data/gen/summit_badges.csv for the Colombo AI Summit"`.

Small local models are much weaker agents than Claude: they may call tools out of order or loop. The step cap, clear errors ("call clean_leads first"), and good descriptions matter more here. Note what you observe; it's a good README paragraph.

## Done when

- [ ] Nine tools with descriptions written for the model, returning summaries
- [ ] Annotations set; upload marked destructive; server enforces hash and confirm
- [ ] `start_run` only reads allowed files
- [ ] Errors are short and tell the agent what to do next
- [ ] Run report as a tool and a resource; "Clean event leads" prompt
- [ ] In-memory MCP tests pass; manual Inspector check done
- [ ] Claude Code takes a raw file to a reviewed plan from one request, and doesn't upload without approval
- [ ] Local Ollama agent does the same, with a human gate before upload

## DECISIONS.md entries

- **D32: Summary-only tool outputs; files for full data.**
- **D33: Safety enforced in the server, with annotations and prompts as extra layers.**
- **D34: SQLite run store and run IDs instead of passing data through the agent.**
- **D35: Input path allowlist for `start_run`.**

## Traps

- Printing to stdout in a stdio server.
- One giant `run_everything` tool. The agent can't show progress or stop between steps, and the person can't review the plan before upload.
- Tool descriptions that describe the implementation ("calls dedupe.score_pairs") instead of when to use the tool.
- Returning raw exceptions; the model will try to "fix" a stack trace in strange ways.
- Relying on the annotation or the system prompt as the only safety. Both are advisory.

## Check your understanding

<details><summary>Why split the pipeline into nine tools instead of one?</summary>

The agent can report progress after each stage, recover from a failure at one stage, and above all stop before the upload so a person reviews the plan. Separate tools also let the host treat the one destructive tool differently from the eight safe ones.
</details>

<details><summary>If the host already asks the user before destructive tools, why check the hash in the server?</summary>

Annotations are hints that some hosts honour and others don't, and a user can approve without reading. The hash check proves the uploaded plan is the one that was produced and shown, and it holds whatever the host or model does.
</details>

<details><summary>Why restrict start_run to one directory?</summary>

The agent picks the path, and its input can be influenced by prompt injection. Without a restriction, a manipulated agent could load `~/.ssh/config` or `.env` as a "lead file" and expose its contents in summaries. Least privilege applies to tools too.
</details>

<details><summary>Your local agent keeps calling merge_duplicates before find_duplicates. What do you change?</summary>

First the tool descriptions ("Use after find_duplicates") and the error message from merge ("No duplicates found yet. Call find_duplicates first."), which teaches the model at the moment of the mistake. Then the system prompt. Only then consider a bigger model. Treat it as a measurable behaviour, not a one-off fix.
</details>
