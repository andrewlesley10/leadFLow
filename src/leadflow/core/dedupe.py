from collections import Counter, defaultdict
from itertools import combinations

import jellyfish
from rapidfuzz import fuzz
from rapidfuzz.distance import JaroWinkler

from leadflow.config import Settings
from leadflow.core.clean import company_key
from leadflow.llm.client import Tasks
from leadflow.llm.tasks import judge
from leadflow.models import Lead, Run, Source, Summary


def full(lead: Lead) -> str:
    return " ".join(filter(None, (lead.first_name, lead.last_name))).casefold()


def blocks(lead: Lead) -> list[str]:
    keys = []
    if lead.email:
        keys.append("email:" + lead.email)
    if lead.phone_e164:
        keys.append("phone:" + lead.phone_e164)
    if lead.last_name:
        for key in (company_key(lead.company), lead.company_domain):
            if key:
                keys.append(f"business:{key}:{lead.last_name[0].casefold()}")
    code = jellyfish.metaphone(" ".join(sorted(full(lead).split())))
    if code:
        keys.append("phonetic:" + code)
    return keys


def candidates(leads: list[Lead]) -> list[tuple[int, int]]:
    buckets: dict[str, list[int]] = defaultdict(list)
    for i, lead in enumerate(leads):
        for key in set(blocks(lead)):
            buckets[key].append(i)
    return sorted({pair for bucket in buckets.values() for pair in combinations(bucket, 2)})


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0
    return max(JaroWinkler.normalized_similarity(a, b), fuzz.token_sort_ratio(a, b) / 100)


def features(a: Lead, b: Lead) -> dict[str, float]:
    return {
        "name": similarity(full(a), full(b)),
        "local": similarity((a.email or "").split("@")[0], (b.email or "").split("@")[0]),
        "company": similarity(company_key(a.company), company_key(b.company)),
        "phone": float(bool(a.phone_e164 and a.phone_e164 == b.phone_e164)),
        "domain": float(bool(a.company_domain and a.company_domain == b.company_domain)),
    }


def score(a: Lead, b: Lead, cfg: Settings) -> float:
    values = features(a, b)
    if a.email and a.email == b.email:
        return 1
    if values["phone"] and values["name"] >= 0.94:
        return 0.98
    return round(sum(v * cfg.weights[k] for k, v in values.items()), 6)


def conflict(a: Lead, b: Lead) -> bool:
    if a.email and a.email == b.email:
        return "role_email" in a.flags + b.flags or bool(
            full(a) and full(b) and similarity(full(a), full(b)) < 0.68
        )
    return bool(
        a.email
        and b.email
        and not (a.is_personal_email or b.is_personal_email)
        and a.email != b.email
    )


def find(run: Run, cfg: Settings, tasks: Tasks) -> Summary:
    leads = [lead for lead in run.leads if lead.status != "rejected"]
    parent = list(range(len(leads)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    results: Counter[str] = Counter()
    pairs = candidates(leads)
    for i, j in pairs:
        a, b = leads[i], leads[j]
        points = score(a, b, cfg)
        same = bool(a.email and a.email == b.email)
        decision = "same" if points >= cfg.high else "different" if points <= cfg.low else "unsure"
        source = Source.RULE
        reason = f"Weighted score {points:.3f}"
        meta: Summary = {}
        if decision != "different" and (
            conflict(a, b) or "suspected_injection" in a.flags + b.flags
        ):
            if not same and decision == "unsure" and similarity(full(a), full(b)) < 0.88:
                decision = "different"
            else:
                decision = "unsure"
            reason = "Conflicting identities or unsafe input"
        elif decision == "unsure" and cfg.ai_enabled:
            reply = judge(tasks, a, b)
            if reply:
                source = Source.LLM
                meta = {
                    "model": cfg.ollama_model,
                    "prompt_version": "v1",
                    "confidence": reply.confidence,
                }
                reason = reply.reason
                if reply.confidence >= cfg.min_confidence:
                    decision = reply.decision
        results[f"{source.value}_{decision}"] += 1
        if decision == "different" and source == Source.RULE:
            continue
        for left, right in ((a, b), (b, a)):
            run.change(
                left.lead_id,
                "dedupe",
                right.lead_id,
                None,
                decision,
                "judge" if meta else "score",
                reason,
                source,
                **meta,
            )
            if decision == "unsure":
                left.flag("dedupe_unsure")
                left.peers.append(right.lead_id)
        if decision == "same":
            parent[root(j)] = root(i)
    groups: dict[int, list[Lead]] = defaultdict(list)
    for idx, lead in enumerate(leads):
        groups[root(idx)].append(lead)
    run.groups = []
    for group in groups.values():
        if len(group) < 2:
            continue
        issue = (
            "cluster_too_large"
            if len(group) > cfg.max_cluster
            else "cluster_conflict"
            if any(conflict(a, b) or b.lead_id in a.peers for a, b in combinations(group, 2))
            else ""
        )
        if issue:
            for member in group:
                member.flag(issue)
                member.peers.extend(other.lead_id for other in group if other != member)
                run.change(
                    member.lead_id,
                    "dedupe",
                    "flags",
                    None,
                    issue,
                    "cluster.guard",
                    "Manual review required",
                )
        else:
            run.groups.append([member.lead_id for member in group])
    return {"pairs": len(pairs), "clusters": len(run.groups), "decisions": dict(results)}
