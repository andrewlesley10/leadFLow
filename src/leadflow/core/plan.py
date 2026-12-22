import hashlib
import json
from collections import Counter

from leadflow.config import Settings
from leadflow.core.clean import email
from leadflow.core.dedupe import full, similarity
from leadflow.integrations.hubspot import HubSpot
from leadflow.models import Action, Lead, Run, Summary


def digest(run: Run, actions: list[Action], cfg: Settings) -> str:
    secret = cfg.hubspot_service_key
    target = [
        cfg.hubspot_base_url,
        secret.get_secret_value() if secret and cfg.live_hubspot else None,
    ]
    data = [run.run_id, cfg.live_hubspot, target, [a.model_dump() for a in actions]]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def diff(run: Run, cfg: Settings, crm: HubSpot) -> list[Action]:
    ready = [lead for lead in run.leads if lead.status == "ready" and lead.email]
    by_id = {row.row_id: row for row in run.raw}
    emails: dict[str, set[str]] = {}

    header = next((h for h, f in run.mapping.items() if f == "email"), "")
    for lead in ready:
        ids = lead.merged_from or [lead.lead_id]
        # Search alternate emails of merged rows, but never upload to an ambiguous ID.
        emails[lead.lead_id] = {str(lead.email)}
        if lead.merged_from:
            for key in ids:
                alternate = email(by_id[key].data.get(header) or "", cfg)
                if alternate:
                    emails[lead.lead_id].add(alternate)
    rows = crm.read([address for group in emails.values() for address in group])
    index = {r["properties"]["email"].lower(): r for r in rows}
    if len(index) != len(rows):
        raise ValueError("Ambiguous existing addresses. Resolve CRM duplicates first.")
    actions = []
    for lead in ready:
        matches = [index[e] for e in sorted(emails[lead.lead_id]) if e in index]
        if len(matches) > 1:
            raise ValueError(f"Multiple CRM records for {lead.lead_id}. Resolve before planning.")
        current = matches[0] if matches else {}
        existing = current.get("properties", {})
        record_id = str(current["id"]) if current else None
        if (
            existing.get("firstname")
            and existing.get("lastname")
            and lead.first_name
            and lead.last_name
        ):
            person = Lead(
                lead_id="crm", first_name=existing["firstname"], last_name=existing["lastname"]
            )
            if similarity(full(lead), full(person)) < 0.68:
                raise ValueError(
                    f"CRM identity conflict for {lead.lead_id}. Check the contact first."
                )
        props = {
            remote: str(value)
            for field, remote in cfg.properties.items()
            if (value := getattr(lead, field))
            and str(value).strip()
            and value != existing.get(remote)
        }
        if record_id:
            props.pop("email", None)
        if props:
            props.update(leadflow_event=run.event, leadflow_run_id=run.run_id)
        actions.append(
            Action(
                lead_id=lead.lead_id,
                email=str(lead.email),
                record_id=record_id,
                action="create" if not current else "update" if props else "skip",
                properties=props,
                before={k: existing.get(k) for k in props} if current else {},
            )
        )
    ids = [a.record_id for a in actions if a.record_id]
    if len(ids) != len(set(ids)):
        raise ValueError("Multiple rows target one contact. Resolve before planning.")
    return actions


def summary(run: Run) -> Summary:
    counts = Counter(a.action for a in run.actions)
    return {
        **{key: counts[key] for key in ("create", "update", "skip")},
        "plan_hash": run.plan_hash,
        "offline": run.offline,
    }
