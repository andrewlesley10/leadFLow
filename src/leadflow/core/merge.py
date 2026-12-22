from leadflow.models import Lead, Run, Source


def combine(run: Run, members: list[Lead], human: bool = False) -> Lead:
    result = members[0].model_copy(deep=True)
    source = Source.HUMAN if human else Source.RULE
    result.merged_from = list(
        dict.fromkeys(x for m in members for x in (m.merged_from or [m.lead_id]))
    )
    result.peers = sorted({x for m in members for x in m.peers} - set(result.merged_from))
    result.flag(*(f for m in members for f in m.flags))
    address = max(
        members, key=lambda m: (bool(m.email), not m.is_personal_email, "role_email" not in m.flags)
    )
    person = max(
        members,
        key=lambda m: (
            bool(m.first_name and m.last_name),
            len(m.first_name or "") + len(m.last_name or ""),
        ),
    )
    recent = next((m for m in reversed(members) if m.job_title), members[-1])
    for field, winner, reason in [
        (
            "first_name",
            person if person.first_name else next((m for m in members if m.first_name), person),
            "Most complete name",
        ),
        (
            "last_name",
            person if person.last_name else next((m for m in members if m.last_name), person),
            "Most complete name",
        ),
        ("company", max(members, key=lambda m: len(m.company or "")), "Longest company name"),
        ("phone_e164", next((m for m in members if m.phone_e164), result), "First valid phone"),
        *(
            (field, address, "Prefer work address")
            for field in ("email", "company_domain", "is_personal_email")
        ),
        *(
            (field, recent, "Latest populated title")
            for field in ("job_title", "function", "seniority")
        ),
    ]:
        value = getattr(winner, field)
        run.change(
            result.lead_id,
            "merge",
            field,
            getattr(result, field),
            value,
            "merge.select",
            f"{reason} from {winner.lead_id}",
            source,
        )
        setattr(result, field, value)
    if result.phone_e164:
        result.flags = [f for f in result.flags if f != "phone_invalid"]
    if result.email:
        result.flags = [f for f in result.flags if f not in ("email_invalid", "role_email")]
        if "role_email" in address.flags:
            result.flag("role_email")
    run.change(
        result.lead_id,
        "merge",
        "merged_from",
        None,
        result.merged_from,
        "merge.cluster",
        "Combine matched rows",
        source,
    )
    return result


def merge(run: Run) -> None:
    indexed = {lead.lead_id: lead for lead in run.leads}
    for ids in run.groups:
        joined = combine(run, [indexed.pop(k) for k in ids])
        indexed[joined.lead_id] = joined
    run.leads = list(indexed.values())
    owners = {row: lead.lead_id for lead in run.leads for row in lead.merged_from}
    for lead in run.leads:
        lead.peers = sorted({owners.get(peer, peer) for peer in lead.peers} - {lead.lead_id})
