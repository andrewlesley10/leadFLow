# M7 · HubSpot integration

> **Time:** 4–5 days · **Branch:** `feat/m7-hubspot` · **Brief:** 6.9, 9

## Why this milestone exists

Everything so far happened on your machine and could be thrown away. This milestone writes to a system other people rely on. The engineering here is mostly about **not doing damage**: knowing exactly what you'll change before you change it, refusing to act without confirmation, protecting fields you don't own, surviving rate limits and partial failures, and being able to run it twice safely.

## Learn first

- **Read, diff, plan, confirm, write.** The safe pattern for writing to any system you don't own. Each step is separate and inspectable. You'll use it again in every integration job.
- **Batch APIs and partial failure.** One request can carry up to 100 records. Some can succeed while others fail; the response tells you which. Your code must record each failure and carry on, not treat the batch as all-or-nothing.
- **HTTP 429 and `Retry-After`.** 429 means "too many requests". The `Retry-After` header says how long to wait. Waiting exactly that long, then backing off exponentially with random jitter, avoids hammering the API and avoids many clients retrying in lockstep.
- **Retry only what can succeed on retry.** 429 and 5xx errors are temporary. 4xx validation errors (bad email format, unknown property) will fail again identically, so retrying just wastes time.
- **Plan hash.** A SHA-256 of the plan's exact contents in a canonical form. Same plan, same hash; any change, different hash. Confirming with the hash proves you're uploading what was reviewed.
- **Contract tests.** Tests that pin the *shape* of requests you send and responses you handle, using a mock server (`respx`). They catch "we changed the payload format by accident" without touching the real API.

Before writing any code, read HubSpot's current docs (links in the brief, section 13) for: Service Key authentication, the contacts batch read/create/update endpoints, batch size limits, and rate limits for your account type. APIs change; this guide gives the shape, the docs give the facts.

## Steps

### 1. Setup and HubSpot preparation

```bash
git switch main && git pull && git switch -c feat/m7-hubspot
```

In the HubSpot UI (not through the API, so your key keeps only two scopes), create these custom contact properties:

| Internal name | Type | Purpose |
|---|---|---|
| `leadflow_run_id` | single-line text | trace which run created or changed the record |
| `leadflow_event` | single-line text | which event the lead came from |
| `leadflow_industry` | dropdown, values from your `Industry` enum | enriched industry |
| `leadflow_company_size` | dropdown, values from `SizeBucket` | enriched size |
| `leadflow_seniority` | dropdown, values from `Seniority` | AI title standardisation |

Why custom properties for enriched fields instead of HubSpot's built-in ones: your values come from a fixed taxonomy and a model, and they shouldn't collide with values sales or other tools set. Record that as a decision.

Settings to add:

```python
hubspot_batch_size: int = 100
hubspot_max_retries: int = 5
hubspot_write_allowlist: list[str] = [
    "email",
    "firstname",
    "lastname",
    "phone",
    "company",
    "jobtitle",
    "leadflow_industry",
    "leadflow_company_size",
    "leadflow_seniority",
    "leadflow_event",
    "leadflow_run_id",
]
hubspot_update_policy: Literal["fill_empty_only", "overwrite"] = "fill_empty_only"
```

### 2. The HTTP client with retries (`integrations/hubspot.py`)

```python
class HubSpotError(Exception): ...


class HubSpotClient:
    def __init__(
        self,
        key: SecretStr,
        base_url: str,
        max_retries: int,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url,
            timeout=30,
            headers={
                "Authorization": f"Bearer {key.get_secret_value()}",
                "Content-Type": "application/json",
            },
        )
        self._max_retries = max_retries
        self._sleep = sleep  # injected so tests don't actually wait

    def _post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        for attempt in range(self._max_retries + 1):
            try:
                r = self._http.post(path, json=body)
            except httpx.TransportError as err:
                if attempt == self._max_retries:
                    raise HubSpotError(f"network error: {err}") from err
                self._sleep(self._backoff(attempt, None))
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == self._max_retries:
                    raise HubSpotError(f"{r.status_code} after {attempt + 1} attempts")
                self._sleep(self._backoff(attempt, r.headers.get("Retry-After")))
                continue
            if r.status_code in (401, 403):
                raise HubSpotError(f"{r.status_code}: check the Service Key and its scopes")
            return r  # 2xx, 207, and 4xx validation errors go to the caller
        raise AssertionError("unreachable")

    @staticmethod
    def _backoff(attempt: int, retry_after: str | None) -> float:
        base = float(retry_after) if retry_after and retry_after.isdigit() else 0.0
        return base + min(30.0, 2**attempt) * random.uniform(0.5, 1.0)  # noqa: S311
```

Never log the request headers. `SecretStr` protects the setting, but a `print(r.request.headers)` would still leak the key.

### 3. Batch read by email

```python
def read_by_emails(self, emails: list[str], properties: list[str]) -> dict[str, Contact]:
    found: dict[str, Contact] = {}
    for chunk in batched(sorted(set(emails)), 100):  # itertools.batched, Python 3.12
        r = self._post(
            "/crm/v3/objects/contacts/batch/read",
            {
                "idProperty": "email",
                "inputs": [{"id": e} for e in chunk],
                "properties": properties,
            },
        )
        data = r.json()
        for item in data.get("results", []):
            c = Contact(id=item["id"], properties=item.get("properties", {}))
            if email := (c.properties.get("email") or "").lower():
                found[email] = c
        # emails that don't exist come back in data["errors"]; that's expected, not a failure
    return found
```

Check the docs for the response status when some emails aren't found (a multi-status `207` with an `errors` list is typical) and make sure you treat "not found" as "doesn't exist", while still raising for other error categories.

Read **every** email of each merged lead (`email` plus `alt_emails` from M4), so a lead whose surviving email differs from the one HubSpot has is still matched. If two of a lead's emails match two different HubSpot contacts, don't pick one: flag `hubspot_multiple_matches` and send it to review.

### 4. The diff (`core/plan.py`)

```python
HUBSPOT_FIELD = {
    "email": "email",
    "first_name": "firstname",
    "last_name": "lastname",
    "phone_e164": "phone",
    "company": "company",
    "job_title": "jobtitle",
    "industry": "leadflow_industry",
    "company_size": "leadflow_company_size",
    "seniority": "leadflow_seniority",
}


class Operation(BaseModel):
    action: Literal["create", "update", "skip"]
    lead_id: str
    hubspot_id: str | None = None
    properties: dict[str, str] = {}
    skipped_fields: dict[str, str] = {}  # field -> why it wasn't written


def diff(lead: Lead, existing: Contact | None, s: Settings, run: Run) -> Operation:
    desired = {HUBSPOT_FIELD[f]: v for f, v in lead_values(lead).items() if v}  # no blanks, ever
    desired = {k: v for k, v in desired.items() if k in s.hubspot_write_allowlist}
    if existing is None:
        return Operation(action="create", lead_id=lead.lead_id, properties=desired | tags(run))
    props, skipped = {}, {}
    for field, value in desired.items():
        current = existing.properties.get(field)
        if not current:
            props[field] = value
        elif current == value:
            continue
        elif s.hubspot_update_policy == "overwrite":
            props[field] = value
        else:
            skipped[field] = f"HubSpot already has {current!r}; policy is fill_empty_only"
    if not props:
        return Operation(
            action="skip", lead_id=lead.lead_id, hubspot_id=existing.id, skipped_fields=skipped
        )
    return Operation(
        action="update",
        lead_id=lead.lead_id,
        hubspot_id=existing.id,
        properties=props | tags(run),
        skipped_fields=skipped,
    )
```

Three rules are enforced right here in code, not in prompts:
1. **No blank overwrites:** empty values never make it into `desired`.
2. **Allowlist:** fields not on the list are dropped, so sales-owned fields like `hs_lead_status` and `hubspot_owner_id` are never touched.
3. **Fill empty only (default):** a filled HubSpot value is never replaced; the conflict is reported in `skipped_fields` so a person can see it.

Note the choice that tags alone don't cause an update: if an existing contact has nothing new, it's skipped rather than touched just to add `leadflow_event`. That's a judgement call; write down which way you went.

Only leads with status **ready** are planned. Review and rejected leads never reach the diff.

### 5. The plan and its hash

```python
class UploadPlan(BaseModel):
    run_id: str
    created_at: str
    operations: list[Operation]
    summary: dict[str, int]  # {"create": 412, "update": 57, "skip": 23}
    plan_hash: str


def compute_hash(run_id: str, ops: list[Operation]) -> str:
    canonical = json.dumps(
        {
            "run_id": run_id,
            "ops": sorted(
                (o.model_dump(mode="json") for o in ops), key=lambda o: (o["action"], o["lead_id"])
            ),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
```

`created_at` is deliberately **not** in the hash: replanning identical data should give an identical hash.

`plan_upload(run_id)` reads HubSpot, diffs, stores the plan in a `plans` table, writes `upload_plan.csv` for humans, and returns the summary, the hash, five example operations, and the count of skipped conflicting fields. It writes nothing to HubSpot.

### 6. Confirmed upload

```python
def upload(run_id: str, plan_hash: str, confirm: bool, ...) -> UploadResult:
    if not confirm:
        raise UploadRefused("confirm must be true. Review the plan from plan_upload first.")
    plan = store.latest_plan(run_id)
    if plan is None:
        raise UploadRefused(f"Run {run_id} has no plan. Call plan_upload first.")
    if compute_hash(run_id, plan.operations) != plan.plan_hash:
        raise UploadRefused("Stored plan is corrupted; plan again.")
    if plan_hash != plan.plan_hash:
        raise UploadRefused("Plan hash does not match the latest plan. "
                            "The data changed since it was reviewed; review the new plan.")
    if store.upload_done(run_id, plan.plan_hash):
        return store.upload_result(run_id, plan.plan_hash)   # same plan twice: no second upload
    ...
```

Then batch create (`/crm/v3/objects/contacts/batch/create`, `inputs: [{"properties": {...}}]`) and batch update (`/crm/v3/objects/contacts/batch/update`, `inputs: [{"id": ..., "properties": {...}}]`), 100 at a time. For each record, store the outcome: created ID, updated, or the error HubSpot returned. Map created records back to leads by email, since a batch response isn't guaranteed to be in request order.

Handle these explicitly:
- A create that fails because the email now exists (someone added it after you planned): record it as `conflict_needs_replan`, don't retry it as an update automatically.
- Validation errors for single records: record, continue with the rest.
- Any batch-level failure after retries: stop, record what was done, and report. A rerun is safe (next step).

Write a `Change` per uploaded record with `stage="upload"`, including the HubSpot ID.

### 7. Why a rerun is safe

After a partial or complete upload, run `plan_upload` again: the contacts already created are now found by the batch read, so they become `skip` (or `update` if something's still missing). Nothing is created twice. This is idempotency by **read-before-write**, and it's the reason the brief prefers it to HubSpot's upsert. Make a test prove it.

### 8. CLI

```bash
uv run leadflow plan <run_id>                       # dry run: prints summary + hash
uv run leadflow upload <run_id> --plan-hash 9f3c... --confirm
```

`upload` without `--confirm` prints the plan summary and exits without writing. There's no flag that skips the hash.

Optionally, `leadflow find-uploaded <run_id>` uses HubSpot's search endpoint to list contacts with `leadflow_run_id = <run_id>`, which is the first step of undoing an upload.

### 9. A real integration test

`tests/integration/test_hubspot_live.py`, marked `@pytest.mark.integration` and skipped unless `HUBSPOT_SERVICE_KEY` is set:

1. Plan and upload three synthetic leads with unique emails (for example `leadflow-it-<uuid>@example.com`).
2. Plan again: all three are `skip`.
3. Clean up by archiving those contacts, or leave them in your test portal and note it.

Run it by hand: `uv run pytest -m integration`. It never runs in CI.

## Tests to write (with respx)

- **Request shape:** batch read sends `idProperty=email`, at most 100 inputs, and the listed properties; batch create and update bodies match the documented shapes; the `Authorization` header is a Bearer token.
- **Batching:** 250 emails make exactly 3 requests (100, 100, 50).
- **429:** first response 429 with `Retry-After: 2`, then 200; the injected `sleep` was called with ≥ 2; the result is correct.
- **5xx:** two 503s then success; and permanent 503 raises after `max_retries`.
- **4xx:** a 400 is not retried.
- **401/403:** a clear error mentioning the key and scopes.
- **Partial failure:** a create batch response where 2 of 5 records fail records 3 successes and 2 errors, and continues.
- **Diff rules:** blank lead values never appear; non-allowlisted fields never appear; a filled HubSpot field isn't overwritten under `fill_empty_only`, and the conflict is reported; identical values give `skip`.
- **Plan hash:** same operations in a different order give the same hash; changing one property changes it.
- **Refusals:** no confirm, no plan, wrong hash, and a plan changed after review are all refused without any HTTP call (assert respx saw zero write requests).
- **Idempotency end to end:** upload to the mock, make the mock's read return the created contacts, plan again, and get all `skip`.

## Done when

- [ ] Service Key client with retries, backoff with jitter, `Retry-After`, no retries on 4xx
- [ ] Batch read of every email per lead; multiple matches flagged
- [ ] Diff with allowlist, no blank overwrites and fill-empty-only policy
- [ ] Plan stored with summary, CSV and hash; `plan` writes nothing
- [ ] Upload refuses without `confirm` and the matching hash; per-record outcomes stored
- [ ] Contract tests for every case above
- [ ] A confirmed upload lands in your test portal, and running again creates no duplicates

## DECISIONS.md entries

- **D27: Read, diff, then create or update by ID instead of upsert by email.**
- **D28: Plan hash plus explicit confirmation, enforced in code.**
- **D29: Field allowlist, no blank overwrites, fill-empty-only by default.**
- **D30: Custom `leadflow_` properties for traceability and enriched values.**
- **D31: Retry policy: 429 and 5xx with backoff; never 4xx.**

## Traps

- Hashing a plan that includes timestamps or unsorted lists: the hash changes on every replan and confirmation never works.
- Matching batch results to inputs by position. Match by email or ID.
- Retrying a whole batch after a partial failure, which re-sends records that already succeeded.
- Creating custom properties via the API "to save time", which needs broader scopes for the key.
- Forgetting that HubSpot treats emails case-insensitively while your dictionary might not: lowercase everywhere.

## Check your understanding

<details><summary>A person reviews a plan, then someone reruns enrichment before they confirm. What happens?</summary>

Rerunning enrichment and planning again produces different operations and a different hash. The person's confirmation carries the old hash, so the upload is refused with a message to review the new plan. If nobody replans, the stored plan is unchanged and the reviewed plan is what gets uploaded.
</details>

<details><summary>Why "fill empty only" by default instead of "newest value wins"?</summary>

The CRM's existing value may have been entered or verified by sales, and an event form is a weaker source than a sales conversation. Not overwriting is the conservative default; the conflicts are still visible in the plan, and a client can switch policy in config.
</details>

<details><summary>The upload crashed after 3 of 5 batches. What do you do?</summary>

Plan again. The batch read finds the contacts from the first 3 batches, so they become skip or update, and only the remaining leads become creates. Then confirm the new plan's hash. Read-before-write makes recovery a normal rerun, with no special repair code.
</details>

<details><summary>Why are refusals checked before any HTTP call, and why test that respx saw no writes?</summary>

Safety checks are only meaningful if nothing irreversible can happen before them. Asserting zero write requests turns "the upload is refused" from a hope into a tested fact.
</details>
