# M4 · Duplicate detection and merging (rules only)

> **Time:** 4–5 days · **Branch:** `feat/m4-dedupe-merge` · **Brief:** 6.5, 7

## Why this milestone exists

Duplicates are the main reason to use LeadFlow at all, and this is the part interviewers ask about most. You build the whole entity-resolution pipeline with rules only, then measure it. That number, the **baseline F1**, is what the AI in M5 has to beat. Without it, you couldn't say whether the AI helps.

## Learn first

Read section 7 of [00-project-explained.md](../00-project-explained.md) (entity resolution, blocking, scoring, thresholds, precision/recall/F1, union-find, survivorship) before starting. Then these extra points:

- **Missing is not different.** If one record has no phone, the phone feature tells you nothing. Scoring it as 0 punishes incomplete records and splits real duplicates. Instead, leave missing features out and re-weight the rest.
- **Pairwise vs cluster metrics.** Pairwise: treat every pair of records in the same cluster as a "duplicate pair" and compare with the true pairs. A cluster of 3 contains 3 pairs. Cluster accuracy: the share of true people whose rows ended up in exactly one cluster with nothing extra. Report both.
- **Blocking recall.** The share of true duplicate pairs that share at least one block key. It's the ceiling on your recall: pairs that are never compared can never be found.
- **Why the grey zone counts as "different" for now.** Until the AI exists, borderline pairs stay apart. That's the conservative choice: a missed duplicate is fixable, a wrong merge loses data.

## Steps

### 1. Setup

```bash
git switch main && git pull && git switch -c feat/m4-dedupe-merge
uv add jellyfish          # phonetic codes (metaphone)
```

Add dedupe settings to `config.py`, all overridable from `.env`:

```python
class DedupeSettings(BaseModel):
    weight_name: float = 0.35
    weight_email: float = 0.25
    weight_company: float = 0.20
    weight_phone: float = 0.20
    high_threshold: float = 0.88
    low_threshold: float = 0.55
    max_block_size: int = 50
    max_cluster_size: int = 4
```

These starting numbers are guesses. The sweep in step 8 decides the real ones.

### 2. Blocking (`core/dedupe.py`)

```python
def block_keys(lead: Lead, company_key: str | None) -> list[str]:
    keys: list[str] = []
    last_initial = (lead.last_name or "")[:1].lower()
    if lead.email and "role_email" not in lead.flags:
        keys.append(f"email:{lead.email}")
    if lead.phone_e164:
        keys.append(f"phone:{lead.phone_e164}")
    if lead.email and not lead.is_personal_email and last_initial:
        keys.append(f"domain:{lead.email.split('@')[1]}:{last_initial}")
    if company_key and last_initial:
        keys.append(f"company:{company_key}:{last_initial}")
    if lead.first_name and lead.last_name:
        keys.append(
            f"sound:{jellyfish.metaphone(lead.first_name)}:{jellyfish.metaphone(lead.last_name)}"
        )
    return keys


def candidate_pairs(
    leads: list[Lead], keys_of: dict[str, list[str]], max_block_size: int
) -> tuple[set[tuple[str, str]], list[str]]:
    blocks: dict[str, list[str]] = defaultdict(list)
    for lead in leads:
        for k in keys_of[lead.lead_id]:
            blocks[k].append(lead.lead_id)
    pairs: set[tuple[str, str]] = set()
    skipped: list[str] = []
    for key, ids in blocks.items():
        if len(ids) > max_block_size:
            skipped.append(key)  # report it: a huge block is usually a data problem
            continue
        for a, b in itertools.combinations(sorted(ids), 2):
            pairs.add((a, b))  # sorted, so (a, b) and (b, a) are the same pair
    return pairs, skipped
```

Notice the extra block key beyond the brief's list: **company key plus last-name initial**. Without it, someone who used a gmail address in one row and a work address in another shares no key with their own duplicate. The worked example in `00-project-explained.md` (Robert and Bob Smith) is exactly this case.

Role emails (`info@`) are left out of the email key on purpose: two different people sharing `office@acme.com` aren't the same person.

**Check:** print the number of rows, number of candidate pairs, and the reduction against `n*(n-1)/2`. Then compute **blocking recall** against the ground truth. If it's below about 0.97, look at the missed pairs and ask which key would have caught them.

### 3. Pair features

```python
NICKNAMES = {...}  # canonical -> set of nicknames, loaded from a CSV in config


def first_name_sim(a: str, b: str) -> float:
    a, b = a.lower(), b.lower()
    if a == b:
        return 1.0
    if same_nickname_group(a, b):
        return 0.9
    return JaroWinkler.normalized_similarity(a, b)


@dataclass(frozen=True)
class Features:
    name: float | None
    email: float | None
    company: float | None
    phone: float | None


def features(a: Lead, b: Lead, ck: dict[str, str | None]) -> Features:
    name = None
    if a.last_name and b.last_name:
        direct = 0.4 * first_name_sim(
            a.first_name or "", b.first_name or ""
        ) + 0.6 * JaroWinkler.normalized_similarity(a.last_name.lower(), b.last_name.lower())
        swapped = fuzz.token_sort_ratio(full(a), full(b)) / 100  # catches swapped names
        name = max(direct, swapped)
    email = None
    if a.email and b.email:
        email = (
            1.0
            if a.email == b.email
            else JaroWinkler.normalized_similarity(a.email.split("@")[0], b.email.split("@")[0])
        )
    company = None
    if ck[a.lead_id] and ck[b.lead_id]:
        company = fuzz.ratio(ck[a.lead_id], ck[b.lead_id]) / 100
    phone = None
    if a.phone_e164 and b.phone_e164:
        phone = 1.0 if a.phone_e164 == b.phone_e164 else 0.0
    return Features(name, email, company, phone)
```

`JaroWinkler` comes from `rapidfuzz.distance`, and `fuzz` from `rapidfuzz`.

### 4. Combining into one score

```python
def score(f: Features, s: DedupeSettings) -> float:
    parts = [
        (f.name, s.weight_name),
        (f.email, s.weight_email),
        (f.company, s.weight_company),
        (f.phone, s.weight_phone),
    ]
    present = [(v, w) for v, w in parts if v is not None]
    if not present:
        return 0.0
    return sum(v * w for v, w in present) / sum(w for _, w in present)
```

Re-weighting over present features is the "missing is not different" idea in code.

Add two hard rules before scoring, and record them as the decision's reason:

- the same non-role email → **same** (an email address identifies one person far better than any score)
- the same phone but very different names (name < 0.5) → **grey**, never auto-same (shared office lines exist)

### 5. Three-way decision and storage

```python
class PairDecision(BaseModel):
    a: str
    b: str
    features: dict[str, float | None]
    score: float
    decision: Literal["same", "different", "grey"]
    source: Source = Source.RULE
    reason: str
```

Save every decision in a `pairs` table in the run store (`run_id, a, b, json`). M5 will fill in decisions for the grey pairs; the eval needs all of them; and a person reviewing a merge wants to see the features.

For the rules-only baseline, grey pairs are **not** merged.

### 6. Clustering with union-find

```python
class UnionFind:
    def __init__(self, items: Iterable[str]) -> None:
        self.parent = {i: i for i in items}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]  # path halving: keeps trees flat
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)  # deterministic root

    def groups(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = defaultdict(list)
        for x in self.parent:
            out[self.find(x)].append(x)
        return out
```

Union every "same" pair, then take the groups. Any group larger than `max_cluster_size` is **not merged**: each of its leads gets the flag `cluster_too_large`, and validation (M6) sends it to review. That's the chaining guard.

Also check each cluster for **conflicts**: two different work emails at different company domains in one cluster is suspicious (maybe a job change, maybe two people). Flag it `cluster_conflict` rather than deciding.

### 7. Merging with survivorship (`core/merge.py`)

One function per field, each returning the winning value and the reason:

| Field | Rule |
|---|---|
| email | a valid work email beats a personal one; among equals, the most frequent; then the most recent row |
| first / last name | the longest after cleaning (`Robert` beats `Bob`, `Jonathan` beats `Jon`); ties go to the most recent |
| phone | a valid E.164 beats none; if two different valid phones, keep the most recent and flag `phone_conflict` |
| company | the most complete display name (longest after removing suffixes), tie to most recent |
| job title | the most recent row |

"Most recent" needs an order. Rows have no timestamp, so define it: the order files were given to `start_run`, then row number. Write that down as an assumption.

Each merged lead gets a new ID (for example `m:` plus a hash of its sorted member IDs, so the ID is stable across reruns), `merged_from` with all member IDs, and a `Change` per field explaining which value won and why. Also keep **all** emails seen in the cluster in a field like `alt_emails`: M7 looks up every one of them in HubSpot, which is how a cluster can match an existing contact through a secondary address.

### 8. Pipeline stages and CLI

Add `find_duplicates(run_id)` (blocking, scoring, deciding, clustering; returns a `DedupeSummary`) and `merge_duplicates(run_id)` (survivorship; returns a `MergeSummary`) to the pipeline, both idempotent, both writing audit records. Add matching CLI commands.

Summaries should include: candidate pairs, decisions by type, clusters found, largest cluster, clusters sent to review, and three example merges.

### 9. Measure the baseline, and sweep the thresholds

`evals/measure_dedupe.py`:

```python
def pairs_from_clusters(clusters: list[list[str]]) -> set[tuple[str, str]]:
    return {tuple(sorted(p)) for c in clusters for p in itertools.combinations(c, 2)}


def prf(pred: set, true: set) -> tuple[float, float, float]:
    tp = len(pred & true)
    p = tp / len(pred) if pred else 1.0
    r = tp / len(true) if true else 1.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f
```

True pairs come from `ground_truth.csv` (rows with the same `person_id`, mapped to row IDs). Predicted pairs come from your clusters.

Then sweep: for `high` from 0.70 to 0.98 in steps of 0.02, recompute clusters from the stored pair scores (no need to rescore) and record precision, recall and F1. Save the table as CSV; M9 turns it into a chart.

Pick `high` where precision stays very high (for example ≥ 0.98) with the best recall, rather than simply maximising F1. Set `low` so that few true duplicates score below it: look at the score distribution of true pairs. Write your reasoning down.

**Record the result:** baseline precision, recall and F1, the share of pairs in the grey zone, and blocking recall. Put the F1 in `learning/README.md`'s progress list.

### 10. Matching against existing HubSpot contacts

The real HubSpot read comes in M7. For now, write the matching logic against `hubspot_existing.json`: for each merged lead, look up every email in `email` + `alt_emails`; if one is found, the lead matches that contact. Keep this as a function that takes existing contacts as input, so M7 just supplies real ones.

## Tests to write

- Blocking: two rows sharing only a company key and last initial produce a pair; two rows sharing a role email do not; a block over `max_block_size` is skipped and reported.
- Features: a missing phone gives `None`, not 0; swapped first and last names score high on name; `Bob`/`Robert` scores 0.9 on first name.
- Score: re-weighting over present features is correct (a hand-computed example).
- Hard rules: same non-role email gives `same`; same phone with different names gives `grey`.
- Union-find: A=B and B=C gives one group; groups are deterministic regardless of input order (hypothesis: shuffle the pairs, get the same groups).
- Oversized clusters aren't merged and are flagged.
- Survivorship: a work email beats gmail; `Robert` beats `Bob`; a conflict flag appears when two valid phones differ.
- Merged lead IDs are stable across reruns.
- Metrics: `prf` on tiny hand-made sets, including empty sets.

## Done when

- [ ] Multiple blocking keys, with blocking recall measured
- [ ] Scoring with configurable weights and missing-feature re-weighting
- [ ] Three-way decision; every pair decision stored with its features
- [ ] Union-find clustering with oversized-cluster and conflict guards
- [ ] Survivorship rules, each change audited, `merged_from` and `alt_emails` kept
- [ ] Threshold sweep table saved; thresholds chosen and justified
- [ ] **Baseline P / R / F1 recorded** as the number to beat

## DECISIONS.md entries

- **D12: Blocking keys,** including the extra company-key block and leaving role emails out.
- **D13: Score weights and missing-feature re-weighting.**
- **D14: Thresholds from the sweep,** favouring precision because wrong merges lose data.
- **D15: Survivorship rules and the definition of "most recent".**
- **D16: Oversized and conflicting clusters go to a person.**

## Traps

- Scoring missing values as zero. Real duplicates with partial data get split.
- Comparing `(a, b)` and `(b, a)` as different pairs: always sort.
- Tuning thresholds on the nasty set. Tune on generated data and only *test* on the nasty set, or your nasty-set score means nothing.
- Treating the same phone as proof of the same person. Offices and families share numbers.
- Merging in place and losing the members. Keep `merged_from` and never delete the clean snapshot.

## Check your understanding

<details><summary>Your recall is 0.80. How do you find out whether blocking or scoring is to blame?</summary>

Look at blocking recall. If it's also about 0.80, the missed pairs were never compared, so you need another block key. If blocking recall is 0.99, the pairs were compared but scored too low, so look at their features and the weights or thresholds.
</details>

<details><summary>Why does a cluster of 3 count as 3 pairs, and why does that matter?</summary>

A, B and C give A–B, A–C and B–C. Pairwise metrics weigh big clusters more heavily: one wrong merge that joins two clusters of 3 creates 9 false pairs. That's why you also report cluster-level accuracy.
</details>

<details><summary>Why is "longest name wins" a reasonable survivorship rule, and when is it wrong?</summary>

It prefers formal names over nicknames and full names over initials, which is what a CRM usually wants. It's wrong when the longer one is a typo ("Jonhathan") or includes a title or suffix ("John Smith Jr. PhD"). That's why name cleaning runs first and why the choice is logged, so a person can fix it.
</details>

<details><summary>Why choose thresholds for precision rather than the best F1?</summary>

The costs aren't equal. A missed duplicate can be merged later; a wrong merge combines two people's data and is hard to notice and undo. F1 treats both errors the same, so you deliberately accept lower recall for very high precision, and let the AI recover recall in the grey zone.
</details>
