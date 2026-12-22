# M3 · Ingestion, column mapping and cleaning rules

> **Time:** 4–5 days · **Branch:** `feat/m3-ingest-clean` · **Brief:** 5, 6.3, 6.4, 6.12

## Why this milestone exists

This is where LeadFlow starts doing real work. By the end, any messy file goes in, and clean, typed leads come out, with every single change recorded. You'll also build the two foundations every later stage uses: the **run store** and the **audit log**.

Most of LeadFlow's value comes from this unglamorous part. If cleaning is wrong, duplicate detection compares wrong values and everything downstream suffers.

## Learn first

- **Pure functions.** A function whose output depends only on its input and that changes nothing else. `clean_email("A@B.COM")` always returns the same thing and touches no database. Pure functions are trivial to test, which is why every cleaning rule is one.
- **Raw data is immutable.** Original cells are stored once and never edited. Clean values are a separate layer on top. You can always trace a value back to its source and rerun with better rules.
- **Encodings.** Files are bytes; text needs an encoding to decode them. Excel on Windows often saves CSVs as `cp1252`, not UTF-8. Decoding with the wrong one gives `JosÃ©` instead of `José`. `charset-normalizer` guesses the encoding from the bytes.
- **Why read everything as text.** pandas guesses types. `0771234567` becomes the number `771234567` and loses its zero; `NA` (Namibia, or a person's initials) becomes a missing value. `dtype=str, keep_default_na=False` turns guessing off.
- **Unicode normalisation (NFKC).** The same visible text can be different bytes: `é` can be one character or `e` plus a combining accent; full-width `Ａ` looks like `A`. NFKC turns them into one standard form, so comparisons work.
- **E.164.** The international phone format: `+`, country code, number, no spaces. One format means exact matching works in dedupe.
- **Property-based testing.** Instead of writing examples, you state a property ("cleaning twice equals cleaning once") and hypothesis generates hundreds of inputs, including nasty ones, trying to break it.

## Steps

### 1. Dependencies and data models

```bash
git switch main && git pull && git switch -c feat/m3-ingest-clean
uv add pandas openpyxl charset-normalizer rapidfuzz phonenumbers email-validator
uv add --dev pandas-stubs
```

Write `src/leadflow/models.py` from section 5 of the brief, with two changes worth making (and recording in DECISIONS.md):

```python
class Change(BaseModel):
    # ... fields from the brief, plus:
    stage_run_id: str  # which execution of the stage produced this change
```

and for `Lead.email`: an invalid email can't be stored in an `EmailStr` field, so the cleaning stage sets it to `None` and adds a flag like `email_invalid`. The original value is still in `RawLead.data`. That's correct behaviour, not a loss of data.

Also add small models for summaries, because MCP tools and the CLI return them:

```python
class MappingReport(BaseModel):
    file: str
    mapped: dict[str, str]  # source header -> field
    match_type: dict[str, str]  # source header -> "exact" | "fuzzy"
    scores: dict[str, float]
    unmapped: list[str]


class CleanSummary(BaseModel):
    run_id: str
    leads_in: int
    leads_out: int
    junk_rows: int
    changes_by_rule: dict[str, int]
    flags: dict[str, int]
```

### 2. The run store (`store.py`)

A thin wrapper over SQLite from the standard library. Keep SQL in this file only.

```sql
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, event_name TEXT, default_region TEXT,
  created_at TEXT, config_json TEXT
);
CREATE TABLE IF NOT EXISTS raw_leads (
  run_id TEXT, row_id TEXT, source_file TEXT, row_number INTEGER, data_json TEXT,
  PRIMARY KEY (run_id, row_id)
);
CREATE TABLE IF NOT EXISTS leads (            -- one snapshot of the leads per stage
  run_id TEXT, stage TEXT, lead_id TEXT, data_json TEXT,
  PRIMARY KEY (run_id, stage, lead_id)
);
CREATE TABLE IF NOT EXISTS stage_runs (
  stage_run_id TEXT PRIMARY KEY, run_id TEXT, stage TEXT, status TEXT,
  started_at TEXT, finished_at TEXT, summary_json TEXT
);
```

Methods you'll need: `create_run`, `add_raw_leads`, `get_raw_leads`, `replace_stage_leads(run_id, stage, leads)` (deletes that stage's rows then inserts, inside one transaction), `get_stage_leads(run_id, stage)`, `start_stage`, `finish_stage`, `latest_stage_run`.

`replace_stage_leads` is what makes a stage **idempotent**: running clean twice replaces the clean snapshot instead of adding to it.

Use `with conn:` for transactions, and parameterised queries (`?`) always, never f-strings in SQL.

### 3. The audit log (`audit.py`)

```python
class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, changes: Iterable[Change]) -> int:
        n = 0
        with self.path.open("a", encoding="utf-8") as f:
            for c in changes:
                f.write(c.model_dump_json() + "\n")
                n += 1
        return n

    def read(self, lead_id: str | None = None) -> Iterator[Change]: ...
```

One file per run: `.leadflow/runs/<run_id>/audit.jsonl`.

The log is append-only, so rerunning a stage appends a second set of changes. That's fine and honest: the history shows both runs. `stage_run_id` lets `explain` (M6) show only the latest run of each stage.

### 4. Reading files (`core/ingest.py`)

```python
def read_table(path: Path) -> pd.DataFrame:
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        return pd.read_excel(path, dtype=str, keep_default_na=False)
    raw = path.read_bytes()
    best = charset_normalizer.from_bytes(raw).best()
    encoding = best.encoding if best else "utf-8"
    text = raw.decode(encoding)
    return pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False, skip_blank_lines=False)
```

Then:
- Strip whitespace from headers and cells, turn empty strings into `None`.
- Give each row a stable ID: `f"{sha256(file_bytes).hexdigest()[:12]}:{row_number}"`. Using the file's hash (not its name) means the same file always gives the same IDs, and a changed file gives new ones.
- Log the detected encoding in the mapping report.

**Check:** read the cp1252 file from M2 and confirm `José Müller` comes out correctly.

### 5. Column mapping, tiers 1 and 2

Put synonyms in config (`config.py` or a `mappings.toml` loaded by config), so a client's odd headers are a config change, not a code change:

```python
DEFAULT_SYNONYMS: dict[str, list[str]] = {
    "email": ["email", "e-mail", "email address", "work email", "e mail", "mail"],
    "first_name": ["first name", "first", "given name", "forename", "fname"],
    "last_name": ["last name", "last", "surname", "family name", "lname"],
    "full_name": ["name", "full name", "contact name", "attendee"],
    "phone": ["phone", "mobile", "phone number", "cell", "telephone", "tel"],
    "company": ["company", "company name", "org", "organisation", "organization", "employer"],
    "job_title": ["title", "job title", "job", "position", "role", "designation"],
}
```

```python
def normalise_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", h.lower()).strip()


def map_columns(
    headers: list[str], synonyms: dict[str, list[str]], fuzzy_cutoff: float = 85
) -> MappingReport:
    lookup = {normalise_header(s): field for field, syns in synonyms.items() for s in syns}
    mapped, match_type, scores, unmapped = {}, {}, {}, []
    for h in headers:
        key = normalise_header(h)
        if key in lookup:
            mapped[h], match_type[h], scores[h] = lookup[key], "exact", 100.0
            continue
        best = rapidfuzz.process.extractOne(
            key, lookup.keys(), scorer=rapidfuzz.fuzz.token_sort_ratio, score_cutoff=fuzzy_cutoff
        )
        if best:
            mapped[h], match_type[h], scores[h] = lookup[best[0]], "fuzzy", best[1]
        else:
            unmapped.append(h)
    ...
```

Also handle two columns mapping to the same field (for example `Email` and `Work email`): keep the first exact match, and report the clash rather than silently overwriting.

Tier 3, the AI suggestion for unmapped headers, comes in M5. Leave a clear `TODO(M5)` and make sure unmapped columns stay in `RawLead.data`.

**Check:** both M2 files map every column correctly, and the report shows which were exact and which fuzzy.

### 6. The cleaning rules (`core/clean.py`)

The pattern for every rule:

```python
@dataclass(frozen=True)
class Fix:
    value: str | None
    rule: str  # "email.fix_domain_typo"
    reason: str  # human-readable


Rule = Callable[[str | None], Fix | None]  # None means "no change"
```

A field's rules run in order; each `Fix` becomes a `Change`. Keeping rules tiny means each has a name you can count, test and explain.

**Names**

```python
PARTICLES = {"van", "der", "de", "da", "von", "di", "le", "la", "bin", "al"}


def fix_name_case(value: str | None) -> Fix | None:
    if not value:
        return None
    # Only fix names typed in ALL CAPS or all lower. Respect mixed case as typed:
    # "DeVito" or "McKenzie" were probably typed correctly by the person themselves.
    if not (value.isupper() or value.islower()):
        return None
    words = []
    for i, w in enumerate(value.lower().split()):
        if i > 0 and w in PARTICLES:
            words.append(w)
            continue
        w = "-".join(part.capitalize() for part in w.split("-"))
        w = re.sub(r"^(Mc)(\w)", lambda m: m[1] + m[2].upper(), w)
        w = re.sub(r"^(O')(\w)", lambda m: m[1] + m[2].upper(), w)
        words.append(w)
    new = " ".join(words)
    return Fix(new, "name.fix_case", "name was all upper or lower case") if new != value else None
```

Also: `name.normalise_unicode` (NFKC plus collapsing repeated spaces), and `name.split_full_name` when only a full name exists ("Smith, John" → John / Smith; otherwise last word is the last name). Note what you *don't* do: "Mac" names (`Macdonald` vs `Mack`) are ambiguous, so don't guess. Write that down as a known limitation.

**Email**

```python
DOMAIN_TYPOS = {
    "gmial.com": "gmail.com",
    "gmai.com": "gmail.com",
    "gmail.co": "gmail.com",
    "yaho.com": "yahoo.com",
    "hotmial.com": "hotmail.com",
    "outlok.com": "outlook.com",
}
PERSONAL = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "proton.me"}
ROLE = {"info", "sales", "admin", "contact", "office", "hello", "support", "marketing"}
```

Rules in order: `email.trim_lower`, `email.fix_domain_typo`, then validation with `email_validator.validate_email(v, check_deliverability=False)`. If validation fails, the new value is `None` with reason "invalid email syntax: <message>", and the lead gets the `email_invalid` flag. Personal and role addresses aren't changes; they're **flags** (`is_personal_email`, `role_email`). Keep plus addressing (`ann+events@`) as typed.

**Phone**

```python
def to_e164(value: str | None, region: str) -> Fix | None:
    if not value:
        return None
    try:
        n = phonenumbers.parse(value, region)
    except phonenumbers.NumberParseException:
        return Fix(None, "phone.invalid", f"could not parse phone {value!r}")
    if not phonenumbers.is_valid_number(n):
        return Fix(None, "phone.invalid", f"not a valid number for region {region}")
    new = phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)
    return Fix(new, "phone.to_e164", "formatted as E.164") if new != value else None
```

The region comes from the run, not a global. That's why the rule takes it as a parameter, and why `functools.partial(to_e164, region=run.default_region)` is how it's plugged in.

**Company.** `company.normalise_case` (only all-caps or all-lower, like names, but keep short all-caps words such as `IBM` or `AI`: a length ≤ 4 heuristic works well enough), and a separate function `company_key(name) -> str` that lowercases, removes punctuation and drops legal suffixes (`inc`, `ltd`, `llc`, `plc`, `corp`, `corporation`, `co`, `company`, `pvt`, `gmbh`, `limited`). The key isn't shown to anyone; it's only used for matching in M4.

**Job title.** `title.expand_abbreviations` with a small, word-boundary-aware map: `\bSr\.?\b` → `Senior`, `\bEng\b` → `Engineering`, `\bMgr\b` → `Manager`, `\bVP\b` → `Vice President`, `\bDir\b` → `Director`. Seniority and function mapping is the AI's job in M5.

**Junk rows.** A row is junk when: it has no usable email and no usable name; any name or email local part is a test value (`test`, `asdf`, `qwerty`, `xxx`, `none`, `n/a`); or the email domain is on the configured internal list. Junk rows don't go to the clean snapshot but get a `Change` with `rule_or_task="junk.<reason>"`, so you can see why each row disappeared.

### 7. The clean stage (`core/pipeline.py`)

```python
def clean(run_id: str, store: RunStore, settings: Settings) -> CleanSummary:
    stage_run_id = store.start_stage(run_id, "clean")
    run = store.get_run(run_id)
    audit = AuditLog(settings.data_dir / "runs" / run_id / "audit.jsonl")
    leads, changes, junk = [], [], 0
    for raw in store.get_raw_leads(run_id):
        lead, lead_changes, is_junk = clean_row(raw, run, stage_run_id)
        changes += lead_changes
        if is_junk:
            junk += 1
        else:
            leads.append(lead)
    store.replace_stage_leads(run_id, "clean", leads)
    audit.write(changes)
    summary = CleanSummary(...)
    store.finish_stage(stage_run_id, summary)
    return summary
```

Also write `start_run(paths, event_name, default_region) -> tuple[str, list[MappingReport]]` here. Use `uuid.uuid4().hex[:8]` or a timestamp-based ID for `run_id`.

The order of operations matters: the stage writes its snapshot and the audit log, then marks itself finished. If it crashes halfway, the stage stays "started", and rerunning it replaces the partial snapshot.

### 8. CLI commands

```bash
uv run leadflow start sample_data/gen/summit_badges.csv sample_data/gen/summit_form.xlsx \
    --event "Colombo AI Summit" --region LK      # prints run_id and mapping reports
uv run leadflow clean <run_id>                   # prints CleanSummary
```

Make the CLI print summaries with `rich` tables if you like; keep the logic in the core.

### 9. Measure cleaning accuracy

`evals/measure_cleaning.py`: for every non-junk row in `ground_truth.csv`, compare each cleaned field with the row's `expected_*` value. Print accuracy per field, plus junk detection precision and recall. Save the output; it's your first real number, and M9 will fold it into the full eval.

Look at every mismatch for one field. Each is either a bug in a rule, a missing rule, or a ground-truth mistake in the generator. All three are worth fixing.

**Check:** field accuracy is printed per field. Aim for 97%+, but report what you get.

### 10. Turn on the coverage gate

Uncomment `fail_under = 85` in `pyproject.toml`. From now on CI fails if core coverage drops.

## Tests to write

**Unit (`tests/unit/test_clean_*.py`).** Use `pytest.mark.parametrize` tables:

```python
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("JOHN", "John"),
        ("o'brien", "O'Brien"),
        ("MCDONALD", "McDonald"),
        ("ludwig van beethoven", "Ludwig van Beethoven"),
        ("anne-marie", "Anne-Marie"),
        ("DeVito", None),  # mixed case: leave alone
    ],
)
def test_fix_name_case(raw: str, expected: str | None) -> None:
    fix = fix_name_case(raw)
    assert (fix.value if fix else None) == expected
```

Do the same for emails (typos, invalid ones, plus addressing, uppercase), phones (all M2 formats, invalid ones), company keys (`ACME Inc.`, `Acme, Ltd`, `Acme Corporation` all give `acme`), titles, and junk detection.

**Property-based (`tests/property/test_clean_props.py`):**

```python
from hypothesis import given, strategies as st


@given(st.text())
def test_name_case_idempotent(s: str) -> None:
    once = fix_name_case(s)
    v1 = once.value if once else s
    twice = fix_name_case(v1)
    assert twice is None or twice.value == v1


@given(st.text())
def test_email_rules_never_crash(s: str) -> None:
    clean_email(s)  # must not raise, whatever the input
```

Also: `company_key` is idempotent, and `to_e164` either returns `None`/invalid or a string starting with `+`.

**Ingestion:** the cp1252 file decodes correctly; a phone with a leading zero keeps it; `NA` stays the string `NA`; unmapped columns stay in `RawLead.data`; the same file gives the same row IDs twice.

**Golden file:** a 10-row input in `tests/fixtures/` produces exactly the expected clean leads and audit lines (compare to saved JSON). If you change a rule on purpose, update the golden file and the diff shows exactly what changed.

**Idempotency:** running `clean` twice on one run leaves the same snapshot.

## Done when

- [ ] CSV (any encoding) and Excel read as text, with stable row IDs
- [ ] Two-tier column mapping with a mapping report; unmapped columns kept
- [ ] One pure function per rule, each producing named `Change` records
- [ ] Junk rows set aside with reasons in the audit log
- [ ] Run store and audit log working; `clean` is idempotent
- [ ] `leadflow start` and `leadflow clean` work end to end
- [ ] Unit, property and golden tests; coverage gate on and passing
- [ ] Per-field cleaning accuracy measured and recorded

## DECISIONS.md entries

- **D7: Raw data is immutable; clean values are a separate layer.**
- **D8: One pure function per rule, each named.** Testability and explainability.
- **D9: Respect mixed-case names as typed.** Only fix all-caps or all-lower.
- **D10: Invalid values become empty plus a flag, never a guess.** (Phones, emails.)
- **D11: SQLite run store with a snapshot per stage.** Resumable, idempotent, and agent-friendly.

## Traps

- Reading with default pandas types and losing leading zeros. Always `dtype=str, keep_default_na=False`.
- Excel files where phones were *already* stored as numbers: the zero is gone before you read it. You can't fix that in code; the phone rule will flag some as invalid, which is the honest result.
- Making `.title()` your name fixer: it gives `O'brien` and `Mcdonald`.
- Writing SQL with f-strings. Always use `?` parameters.
- Rules that read settings or the database directly. Pass what they need as arguments so they stay pure.

## Check your understanding

<details><summary>Why one function per rule instead of one big clean_email function?</summary>

Each rule gets a name that appears in the audit log, in counts in the summary, and in tests. You can say "412 emails were lowercased and 9 had a typo fixed", turn one rule off in config, and test each one on its own. A single big function gives you one opaque change.
</details>

<details><summary>Why is "cleaning twice equals cleaning once" such a useful property?</summary>

It catches rules that keep changing their own output, for example a casing rule that flips on every run, or an abbreviation rule without word boundaries that turns "Engineering" into "Engineeringineering" because it found "Eng" inside it. Pipelines get rerun, so non-idempotent rules cause data to drift.
</details>

<details><summary>Why not fix "Macdonald" to "MacDonald"?</summary>

Because it's ambiguous: "Mack", "Macy" and "Machado" also start with "Mac". A wrong fix is worse than no fix, and the person can correct it in review if it matters. It's an honest limitation to list in the README.
</details>

<details><summary>Why hash the file contents for row IDs instead of using the file name?</summary>

File names change ("leads_final_v2.csv") while the content doesn't, and two different files can share a name. A content hash means the same data always gets the same IDs, which keeps audit records stable across reruns.
</details>
