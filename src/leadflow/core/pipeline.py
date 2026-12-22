import json
import time
from collections import Counter
from pathlib import Path
from uuid import uuid4

import phonenumbers
from pydantic import TypeAdapter

from leadflow import store
from leadflow.audit import log
from leadflow.config import Settings, get_settings
from leadflow.core import clean, dedupe, enrich, ingest, merge, plan, validate
from leadflow.integrations.hubspot import UNKNOWN, HubSpot
from leadflow.llm.client import LLMClient, Tasks
from leadflow.llm.tasks import suggest
from leadflow.models import Action, Run, Source, Summary

STAGES = (
    "start_run",
    "clean_leads",
    "find_duplicates",
    "merge_duplicates",
    "enrich_leads",
    "validate_leads",
    "plan_upload",
)


class Pipeline:
    def __init__(self, cfg: Settings | None = None, client: LLMClient | None = None):
        self.cfg = cfg or get_settings()
        self.root = self.cfg.data_dir
        self.crm = HubSpot(self.cfg)
        self.client = client

    def start(
        self,
        path: Path,
        event_name: str,
        region: str | None = None,
        mapping: dict[str, str] | None = None,
    ) -> Summary:
        region = (region or self.cfg.default_phone_region).upper()
        if region not in phonenumbers.SUPPORTED_REGIONS or not event_name.strip():
            raise ValueError("Supply an event name and a valid two-letter phone region")
        start = time.monotonic()
        headers, rows = ingest.read_file(path)
        mapped, report = ingest.map_columns(headers, self.cfg, mapping)
        run = Run(
            run_id=uuid4().hex, event=event_name.strip(), region=region, raw=rows, mapping=mapped
        )
        ai = Tasks(self.cfg, run, self.client)
        with store.edit(self.root, run):
            for header in headers:
                if header not in mapped and self.cfg.ai_enabled:
                    answer = suggest(ai, header, [row.data[header] for row in rows[:5]])
                    if answer and answer.field != "unknown":
                        report[header]["suggestion"] = answer.model_dump()
                        run.change(
                            "headers",
                            "start_run",
                            header,
                            None,
                            answer.field,
                            "header",
                            "Suggestion only",
                            Source.LLM,
                            model=self.cfg.ollama_model,
                            prompt_version="v1",
                            confidence=answer.confidence,
                        )
                if header in mapped:
                    run.change(
                        "headers",
                        "start_run",
                        header,
                        None,
                        mapped[header],
                        "map",
                        report[header]["method"],
                        Source.HUMAN if header in (mapping or {}) else Source.RULE,
                        confidence=report[header]["confidence"],
                    )
            return self.record(run, "start_run", {"rows": len(rows), "mapping": report}, start)

    def record(self, run: Run, stage: str, result: Summary, start: float) -> Summary:
        result.update(run_id=run.run_id, seconds=round(time.monotonic() - start, 4))
        run.reports[stage] = result
        log(run.run_id, stage, seconds=result["seconds"])
        return result

    def stage(self, run_id: str, stage: str) -> Summary:
        cfg = self.cfg
        with store.edit(self.root, run_id) as run:
            if stage in run.reports and stage != "plan_upload":
                return run.reports[stage]
            prev = STAGES[STAGES.index(stage) - 1]
            if prev not in run.reports:
                raise ValueError(f"Call {prev} first.")
            start = time.monotonic()
            directory = store.folder(self.root, run_id)
            ai = Tasks(cfg, run, self.client)
            result: Summary = {}
            match stage:
                case "clean_leads":
                    if not run.mapping:
                        raise ValueError("No mapped fields. Restart with a manual mapping.")
                    for row in run.raw:
                        data = {f: row.data[h] or "" for h, f in run.mapping.items()}
                        lead = clean.clean_row(run, row.row_id, data, cfg)
                        if (
                            any(clean.INJECTION.search(clean.tidy(v)) for v in row.data.values())
                            and "suspected_injection" not in lead.flags
                        ):
                            lead.flag("suspected_injection")
                            run.change(
                                lead.lead_id,
                                "clean",
                                "flags",
                                None,
                                "suspected_injection",
                                "injection",
                                "Instruction in source cell",
                            )
                        run.leads.append(lead)
                    result = {
                        "junk": sum(lead.status == "rejected" for lead in run.leads),
                        "fields": dict(Counter(c.field for c in run.changes)),
                        "rules": dict(Counter(c.rule_or_task for c in run.changes)),
                    }
                case "find_duplicates":
                    result = dedupe.find(run, cfg, ai)
                case "merge_duplicates":
                    merge.merge(run)
                    result = {"merged": len(run.raw) - len(run.leads), "remaining": len(run.leads)}
                case "enrich_leads":
                    pages: dict[str, str] = {}
                    for lead in run.leads:
                        flags = lead.flags.copy()
                        enrich.enrich(lead, ai, pages)
                        if flags != lead.flags:
                            run.change(
                                lead.lead_id,
                                "enrich",
                                "flags",
                                flags,
                                lead.flags,
                                "enrichment",
                                "Check evidence and confidence",
                            )
                    result = {
                        "domains_checked": len(pages),
                        "classified": sum(bool(lead.industry) for lead in run.leads),
                    }
                case "validate_leads":
                    result = validate.validate(run, cfg, directory)
                case "plan_upload":
                    run.actions = plan.diff(run, cfg, self.crm)
                    run.offline = not cfg.live_hubspot
                    fingerprint = plan.digest(run, run.actions, cfg)
                    if fingerprint != run.plan_hash or run.reports.get("upload", {}).get("failed"):
                        run.approval = ""
                        run.reports.pop("upload", None)
                        for a in run.actions:
                            run.change(
                                a.lead_id, stage, "action", None, a.action, "crm.diff", fingerprint
                            )
                    run.plan_hash = fingerprint
                    (directory / "plan.json").write_bytes(
                        TypeAdapter(list[Action]).dump_json(run.actions, indent=2)
                    )
                    result = plan.summary(run)
                case _:
                    raise ValueError("Unknown stage")
            return self.record(run, stage, result, start)

    def resume(self, run_id: str) -> Summary:
        for stage in STAGES[1:]:
            self.stage(run_id, stage)
        return self.report(run_id)

    def report(self, run_id: str) -> Summary:
        run = store.get(self.root, run_id)
        stats = run.metrics
        stats["hit_rate"] = stats["hits"] / max(1, stats["calls"] + stats["hits"])
        return {
            "run_id": run_id,
            "event": run.event,
            "stages": run.reports,
            "ai": stats,
            "directory": str(store.folder(self.root, run_id)),
        }

    def review(self, run_id: str, path: Path) -> Summary:
        with store.edit(self.root, run_id) as run:
            if "validate_leads" not in run.reports:
                raise ValueError("Call validate_leads first.")
            start = time.monotonic()
            validate.review(run, self.cfg, path)
            run.plan_hash = run.approval = ""
            run.actions = []
            run.reports.pop("plan_upload", None)
            run.reports.pop("upload", None)
            directory = store.folder(self.root, run_id)
            (directory / "plan.json").unlink(missing_ok=True)
            return self.record(
                run, "validate_leads", validate.validate(run, self.cfg, directory), start
            )

    def check(self, run: Run, fingerprint: str) -> None:
        if (
            not run.plan_hash
            or fingerprint != run.plan_hash
            or plan.digest(run, run.actions, self.cfg) != fingerprint
        ):
            raise ValueError("Missing or stale plan. Call plan_upload and review it first.")
        if run.offline or not self.cfg.live_hubspot:
            raise ValueError("Offline plans cannot be uploaded. Enable live HubSpot and re-plan.")

    def approve(self, run_id: str, fingerprint: str) -> None:
        with store.edit(self.root, run_id) as run:
            self.check(run, fingerprint)
            run.approval = fingerprint
            run.change(
                "run",
                "approve",
                "plan",
                None,
                fingerprint,
                "approve",
                "Local approval",
                Source.HUMAN,
            )

    def upload(
        self, run_id: str, fingerprint: str, confirm: bool, *, via_mcp: bool = False
    ) -> Summary:
        if confirm is not True:
            raise ValueError("Explicit confirmation is required.")
        with store.edit(self.root, run_id) as run:
            self.check(run, fingerprint)
            if "upload" in run.reports:
                return run.reports["upload"]
            if via_mcp and run.approval != fingerprint:
                raise ValueError(
                    "A person must run leadflow approve RUN_ID PLAN_HASH locally first."
                )
            fresh = plan.diff(run, self.cfg, self.crm)
            if plan.digest(run, fresh, self.cfg) != fingerprint:
                raise ValueError("CRM changed. Call plan_upload again and review the new plan.")
            start = time.monotonic()
            run.approval = ""
            run.change(
                "run",
                "upload",
                "plan",
                None,
                fingerprint,
                "confirm",
                "Confirmed exact plan",
                Source.HUMAN,
            )
            # write() reports errors per lead instead of raising, so this transaction
            # commits the audit trail even when only some batches landed.
            failures = self.crm.write(fresh)
            for action in fresh:
                run.change(
                    action.lead_id,
                    "upload",
                    "result",
                    None,
                    "failed" if action.lead_id in failures else action.action,
                    "hubspot",
                    failures.get(action.lead_id, fingerprint),
                )
            (store.folder(self.root, run_id) / "failures.json").write_text(
                json.dumps(failures, indent=2)
            )
            return self.record(
                run,
                "upload",
                {
                    "failed": len(failures),
                    "written": sum(a.action != "skip" for a in fresh) - len(failures),
                    "plan_hash": fingerprint,
                    # An interrupted batch may have landed. Check HubSpot, then re-plan.
                    "interrupted": any(v.startswith(UNKNOWN) for v in failures.values()),
                },
                start,
            )
