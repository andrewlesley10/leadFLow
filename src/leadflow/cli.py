import json
from pathlib import Path

import httpx
import typer

from leadflow import store
from leadflow.core.pipeline import STAGES, Pipeline
from leadflow.models import Summary

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)


def show(data: object) -> None:
    typer.echo(json.dumps(data, indent=2, ensure_ascii=False))


def begin(path: Path, event: str, region: str | None, mapping: Path | None) -> Summary:
    return Pipeline().start(
        path, event, region, json.loads(mapping.read_text()) if mapping else None
    )


@app.command()
def start_run(
    path: Path, event: str, region: str | None = None, mapping: Path | None = None
) -> None:
    """Inspect columns. Use --mapping with a JSON object mapping headers to fields."""
    show(begin(path, event, region, mapping))


@app.command()
def run(path: Path, event: str, region: str | None = None, mapping: Path | None = None) -> None:
    """Process a file through the dry-run plan."""
    run_id = begin(path, event, region, mapping)["run_id"]
    typer.echo(f"Run {run_id}", err=True)
    show(Pipeline().resume(run_id))


@app.command()
def resume(run_id: str) -> None:
    """Resume through planning, skipping completed stages."""
    show(Pipeline().resume(run_id))


def register(stage: str) -> None:
    @app.command(name=stage.replace("_", "-"), help=f"Run the {stage} stage.")
    def execute(run_id: str) -> None:
        show(Pipeline().stage(run_id, stage))


for stage in STAGES[1:]:
    register(stage)


@app.command()
def report(run_id: str) -> None:
    show(Pipeline().report(run_id))


@app.command()
def explain(lead_id: str, run_id: str | None = None) -> None:
    """Print raw values, decisions and final state. Includes contact data."""
    show(store.explain(Pipeline().root, lead_id, run_id))


@app.command()
def review_import(run_id: str, path: Path) -> None:
    """Apply human edits, validate again and invalidate any previous plan."""
    show(Pipeline().review(run_id, path))


@app.command()
def approve(run_id: str, plan_hash: str) -> None:
    """Allow MCP to execute this exact live plan."""
    pipeline = Pipeline()
    show(pipeline.report(run_id)["stages"].get("plan_upload"))
    typer.confirm("Authorize MCP to upload this reviewed plan?", abort=True)
    pipeline.approve(run_id, plan_hash)


@app.command()
def upload(run_id: str, plan_hash: str, confirm: bool = False) -> None:
    """Write the exact reviewed plan to HubSpot with --confirm."""
    show(Pipeline().upload(run_id, plan_hash, confirm))


def main() -> None:
    try:
        app()
    except (ValueError, OSError, httpx.HTTPError) as exc:
        typer.echo(f"LeadFlow error: {exc}", err=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
