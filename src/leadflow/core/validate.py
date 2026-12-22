import csv
from collections import Counter
from pathlib import Path

from leadflow.config import Settings
from leadflow.core.clean import EDITABLE, clean_row
from leadflow.core.merge import combine
from leadflow.models import Lead, Run, Source, Summary

FIXES = {
    "email_invalid": "Supply a valid email.",
    "name_missing": "Supply a first or last name.",
    "phone_invalid": "Correct the phone or approve without it.",
    "role_email": "Replace the shared address with a personal work address.",
    "dedupe_unsure": "Check the related IDs. Merge or approve separately.",
    "cluster_conflict": "Resolve conflicting identities.",
    "cluster_too_large": "Check the large group before merging.",
    "suspected_injection": "Inspect original text and remove instructions.",
    "duplicate_email": "Merge or use distinct emails.",
    "junk": "Unusable or test row.",
    "internal_domain": "Internal address.",
    "human_reject": "Rejected by reviewer.",
}


def reasons(lead: Lead, cfg: Settings) -> list[str]:
    flags = [
        f for f in lead.flags if f in FIXES and not (f == "role_email" and cfg.allow_role_emails)
    ]
    if not lead.email:
        flags.append("email_invalid")
    if not (lead.first_name or lead.last_name):
        flags.append("name_missing")
    return list(dict.fromkeys(flags))


def safe_cell(value: str) -> str:
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@", "'")) else value


def validate(run: Run, cfg: Settings, directory: Path) -> Summary:
    counts = Counter(lead.email for lead in run.leads if lead.status != "rejected" and lead.email)
    reviews: Counter[str] = Counter()
    output: dict[str, list[Summary]] = {"ready": [], "review": [], "rejected": []}
    for lead in run.leads:
        old = lead.status
        lead.flags = [f for f in lead.flags if f != "duplicate_email"]
        if lead.email and counts[lead.email] > 1:
            lead.flag("duplicate_email")
        issues = reasons(lead, cfg)
        if old != "rejected":
            lead.status = "review" if issues else "ready"
        if old != lead.status:
            run.change(
                lead.lead_id,
                "validate",
                "status",
                old,
                lead.status,
                "readiness",
                ", ".join(issues) or "Required fields passed",
            )
        if lead.status == "review":
            reviews.update(issues)
        row = {
            k: safe_cell(str(getattr(lead, k) or ""))
            for k in (
                "lead_id",
                *EDITABLE,
                "company_domain",
                "industry",
                "company_size",
                "function",
                "seniority",
            )
        }
        row.update(
            reason=", ".join(issues),
            suggested_fix=" ".join(FIXES[f] for f in issues),
            related_ids=" ".join(lead.peers),
            decision="",
            merge_with="",
        )
        output[lead.status].append(row)
    for status, rows in output.items():
        path = directory / ("review_queue.csv" if status == "review" else f"{status}.csv")
        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=[
                    "lead_id",
                    *EDITABLE,
                    "company_domain",
                    "industry",
                    "company_size",
                    "function",
                    "seniority",
                    "reason",
                    "suggested_fix",
                    "related_ids",
                    "decision",
                    "merge_with",
                ],
            )
            writer.writeheader()
            writer.writerows(rows)
    return {**{k: len(v) for k, v in output.items()}, "reasons": dict(reviews)}


def review(run: Run, cfg: Settings, path: Path) -> None:
    pool = {lead.lead_id: lead for lead in run.leads}
    pending = {k for k, v in pool.items() if v.status == "review"}
    joins: dict[str, str] = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"lead_id", "decision", *EDITABLE} <= set(reader.fieldnames or []):
            raise ValueError("Use the exported review queue with all editable columns")
        for row in reader:
            key = row["lead_id"]
            if key not in pending:
                raise ValueError("Unknown or repeated review ID")
            pending.remove(key)
            original = pool[key]
            decision = row["decision"].strip().lower()
            target = row.get("merge_with", "").strip()
            if not decision and not target:
                continue
            if decision not in ("approve", "reject", "") or (target and decision == "reject"):
                raise ValueError("Use approve, reject, merge_with or leave blank")
            run.change(
                key,
                "review",
                "decision",
                None,
                decision or "merge",
                "review.decision",
                target or "Manual review",
                Source.HUMAN,
            )
            if decision == "reject":
                original.flag("human_reject")
                original.status = "rejected"
                continue
            data = {}
            for field in EDITABLE:
                value = row[field] or ""
                if value.startswith("'") and safe_cell(value[1:]) == value:
                    value = value[1:]
                data[field] = value
                before = getattr(original, field)
                if (before or "") != value:
                    run.change(
                        key,
                        "review",
                        field,
                        before,
                        value or None,
                        "review.edit",
                        "Manual correction",
                        Source.HUMAN,
                    )
            edited = clean_row(run, key, data, cfg)
            edited.merged_from = original.merged_from
            if (
                original.company_domain == edited.company_domain
                and original.company == edited.company
            ):
                edited.industry, edited.company_size = original.industry, original.company_size
            if original.job_title == edited.job_title:
                edited.seniority, edited.function = original.seniority, original.function
            pool[key] = edited
            if target:
                joins[key] = target
    for key, target in joins.items():
        if (
            target not in pool
            or target in joins
            or "rejected" in (pool[target].status, pool[key].status)
        ):
            raise ValueError("Choose an existing, non-rejected target without chained merges")
        pool[target] = combine(run, [pool[target], pool.pop(key)], human=True)
        if not pool[target].peers:
            pool[target].flags = [f for f in pool[target].flags if f != "dedupe_unsure"]
    run.leads = list(pool.values())
