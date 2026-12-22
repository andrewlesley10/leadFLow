# M6 · Enrichment, validation, review queue and audit trail

> **Time:** 3–4 days · **Branch:** `feat/m6-enrich-review` · **Brief:** 6.7, 6.8, 6.12, 9

## Why this milestone exists

Three things happen here. LeadFlow adds information the file didn't have (industry, size) by reading company websites, which is the first time it reaches out to the internet, so it has to do that safely. It decides which leads are fit for the CRM and sends the rest to a person, with clear reasons. And it closes the loop: the person's fixes come back in, recorded as human decisions, and anyone can ask for the full history of any lead.

## Learn first

- **SSRF.** Your program fetches a URL built from data. If the "company domain" is `localhost`, `10.0.0.5`, or `169.254.169.254` (the cloud metadata address that hands out credentials on AWS and others), your program calls an internal system on an attacker's behalf. The defence: resolve the name to IP addresses first, refuse any that aren't public, and re-check after every redirect.
- **DNS rebinding.** A clever attacker's domain can resolve to a public IP when you check it and a private one a moment later when you connect. Checking then connecting with a normal client leaves that small gap. Know the term and the mitigation (pin the checked IP for the connection), and state the remaining risk honestly.
- **Bounded fetching.** Never trust a server to be quick or small. Use a timeout, stream the body, and stop reading at a size limit.
- **Empty is better than wrong.** A blank industry costs little. A wrong one makes sales target the wrong segment and erodes trust in the whole CRM.
- **Human in the loop.** The review queue isn't a failure mode; it's a feature. The goal is a small review queue with clear reasons, not an empty one.

## Steps

### 1. Setup

```bash
git switch main && git pull && git switch -c feat/m6-enrich-review
uv add selectolax          # fast HTML parsing; BeautifulSoup is fine too
```

Settings: `fetch_timeout_s = 5`, `fetch_max_bytes = 500_000`, `fetch_concurrency = 5`, `fetch_user_agent = "LeadFlow/0.1 (+https://github.com/<you>/leadflow)"`, `enrich_min_confidence = 0.7`, `allow_role_emails = False`, `internal_domains = []`.

### 2. Company domain (`core/enrich.py`)

```python
def company_domain(lead: Lead, personal: set[str]) -> str | None:
    if not lead.email or lead.is_personal_email:
        return None
    domain = lead.email.split("@", 1)[1].lower()
    return None if domain in personal else domain
```

That's all. No guessing a domain from the company name: `Acme` could be `acme.com`, `acme.io`, or a different Acme entirely. Write that down as a decision.

### 3. A safe fetcher

```python
BLOCKED_REASON = "refused: resolves to a non-public address"


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return addr.is_global and not addr.is_multicast


def resolve_public(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    ips = sorted({info[4][0] for info in infos})
    if not ips or not all(is_public_ip(ip) for ip in ips):
        raise UnsafeTarget(f"{host}: {BLOCKED_REASON}")
    return ips


def fetch_homepage(
    domain: str, client: httpx.Client, max_bytes: int, max_redirects: int = 3
) -> FetchResult:
    if not DOMAIN_RE.fullmatch(domain):  # letters, digits, dots, hyphens only
        return FetchResult.refused(domain, "not a valid domain name")
    url = f"https://{domain}/"
    for _ in range(max_redirects + 1):
        parsed = httpx.URL(url)
        if parsed.scheme not in {"http", "https"}:
            return FetchResult.refused(domain, f"scheme {parsed.scheme} not allowed")
        try:
            resolve_public(parsed.host)
        except (UnsafeTarget, socket.gaierror) as err:
            return FetchResult.refused(domain, str(err))
        with client.stream("GET", url, follow_redirects=False) as r:
            if r.is_redirect:
                url = str(r.url.join(r.headers["location"]))
                continue  # check the new target before following
            body = bytearray()
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    break
            return FetchResult.ok(
                domain, r.status_code, bytes(body[:max_bytes]), r.headers.get("content-type", "")
            )
    return FetchResult.refused(domain, "too many redirects")
```

The `httpx.Client` is created once with `timeout=settings.fetch_timeout_s` and the user agent header. If `https://` fails to connect, try `http://` once.

`is_global` rejects private (`10/8`, `172.16/12`, `192.168/16`), loopback, link-local (`169.254/16`), reserved and other special ranges, for IPv4 and IPv6. Check it in a test with each kind.

About the rebinding gap: this design checks then connects separately. For v1, document it as a known residual risk. The stronger fix is a custom transport that connects to the already-checked IP while sending the original host name for TLS; it's a good "what I'd do next" item.

Run fetches concurrently with a small thread pool (`fetch_concurrency`), and fetch each domain only **once per run** even if 30 leads share it.

**Cache** results in SQLite (domain, status, title, description, text, fetched_at, refused reason) and reuse them for a configurable time, say 30 days. Evals and reruns get much faster, and you're polite to the sites.

### 4. Extracting text

```python
def extract(html: bytes) -> PageText:
    tree = HTMLParser(html)
    for node in tree.css("script, style, noscript, svg, nav, footer"):
        node.decompose()
    title = tree.css_first("title")
    desc = tree.css_first('meta[name="description"]') or tree.css_first(
        'meta[property="og:description"]'
    )
    body = " ".join((tree.body.text(separator=" ") if tree.body else "").split())
    return PageText(
        title=title.text(strip=True)[:200] if title else None,
        description=desc.attributes.get("content", "")[:500] if desc else None,
        text=" ".join(body.split()[:300]),  # first ~300 words is plenty
    )
```

### 5. Classification (the fourth AI task)

```python
class Industry(StrEnum):
    SOFTWARE = "software"
    FINTECH = "fintech"
    FINANCIAL_SERVICES = "financial_services"
    HEALTHCARE = "healthcare"
    EDUCATION = "education"
    MANUFACTURING = "manufacturing"
    RETAIL_ECOMMERCE = "retail_ecommerce"
    TELECOM = "telecom"
    CONSULTING = "consulting"
    MEDIA = "media"
    GOVERNMENT = "government"
    NONPROFIT = "nonprofit"
    LOGISTICS = "logistics"
    ENERGY = "energy"
    OTHER = "other"
    UNKNOWN = "unknown"


class SizeBucket(StrEnum):
    S1_10 = "1-10"
    S11_50 = "11-50"
    S51_200 = "51-200"
    S201_1000 = "201-1000"
    S1001_PLUS = "1001+"
    UNKNOWN = "unknown"


class CompanyClassification(BaseModel):
    industry: Industry
    industry_confidence: float = Field(ge=0, le=1)
    size: SizeBucket
    size_confidence: float = Field(ge=0, le=1)
    evidence: str = Field(max_length=300)  # a short quote or paraphrase from the page
```

The prompt `classify_company.v1.md` should say: use only the page text provided; if the page doesn't say, answer `unknown`; size is usually *not* stated on a homepage, so `unknown` is the expected answer unless the page gives a number of employees or offices. Wrap the page text in `<page>` delimiters and strip any delimiter tags from inside it, as in M5.

Apply results only when confidence ≥ `enrich_min_confidence`. Otherwise the field stays empty and the lead gets the flag `industry_low_confidence` (an informational flag, not a review trigger on its own: an empty industry doesn't block a CRM upload).

The `evidence` field is valuable: it lets a reviewer (and you, during evals) see *why* the model chose that industry.

### 6. Suspected prompt injection

Add a cheap detector in `core/validate.py` that runs over every text field and fetched page:

```python
INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) instructions",
    r"disregard (the )?(system|previous) (prompt|instructions)",
    r"you are now",
    r"system prompt",
    r"\bact as\b",
    r"mark all leads",
]
```

A match adds the flag `suspected_injection`. This detector isn't the defence (delimiters, schemas and the confirmation step are); it's a way to surface the attempt to a person and to count it in the eval.

### 7. Validation (`core/validate.py`)

Two lists of rules, each a small function returning a reason or nothing:

**Rejected** (not fixable by review; goes to `rejected.csv`):
- junk rows from M3 (already set aside, listed with their reasons)
- no email at all and no phone: no way to contact them

**Review** (a person should look; goes to `review_queue.csv`):
- `email_invalid`, or no valid email
- no first and no last name
- role address (unless `allow_role_emails`)
- `dedupe_unsure`, `cluster_too_large`, `cluster_conflict`
- any AI decision applied below its threshold (if you allowed any)
- `phone_invalid` on an otherwise good lead
- `suspected_injection`

Everything else is **ready**.

Each review row carries a `reason` and a `suggested_fix` in plain language, for example:

| reason | suggested_fix |
|---|---|
| `dedupe_unsure` | "May be the same person as lead m:1a2b (Robert Smith, Acme). Set `merge_with` to that ID, or leave blank." |
| `email_invalid` | "Email 'john.smith@' is incomplete. Correct it or set decision to reject." |
| `suspected_injection` | "Company field contains instruction-like text. Check the original row." |

### 8. Writing the three CSVs

`validate_leads(run_id)` writes `ready.csv`, `review_queue.csv` and `rejected.csv` into `.leadflow/runs/<run_id>/` and returns a summary with counts by reason. The review CSV has these columns: `lead_id`, `reason`, `suggested_fix`, the editable lead fields, `decision` (blank, `approve`, `reject`) and `merge_with`.

### 9. Re-importing reviewed rows

```bash
uv run leadflow review-import <run_id> path/to/review_queue.csv
```

For each row:
1. The `lead_id` must exist in the run. Unknown IDs are errors, never new leads.
2. Compare each editable field with the stored value. Each difference becomes a `Change` with `source=human`, `rule_or_task="review.edit"`.
3. `decision=reject` moves the lead to rejected (`review.reject`); `approve` clears the review flags it was sent for; `merge_with` merges it into that lead using the same survivorship code as M4.
4. Edited values go through the cleaning rules again (an edited email is still lowercased and validated).
5. Then rerun validation, so a human-fixed lead can become ready.

### 10. `leadflow explain <lead_id>`

Show a lead's whole life:

```
Lead m:1a2b  Robert Smith <robert.smith@acme.com>   status: ready
Merged from: f1:17, f2:203

Raw rows
  f1:17   First=ROBERT  Last=SMITH  Email Address=robert.smith@acme.com  Org=ACME Inc. ...
  f2:203  Full name=Bob Smith  E-mail=bob.smith@gmial.com  Company name=Acme ...

History (latest run of each stage)
  clean   f1:17   first_name  ROBERT -> Robert           rule  name.fix_case
  clean   f2:203  email       bob.smith@gmial.com -> bob.smith@gmail.com
                                                          rule  email.fix_domain_typo
  dedupe  f1:17~f2:203  same (0.86)  llm  qwen2.5:7b  dedupe_judge.v1
          "Bob is a nickname for Robert; same surname, same company."
  merge   m:1a2b  email  -> robert.smith@acme.com      rule  survivor.work_email_over_personal
  enrich  m:1a2b  industry  -> manufacturing (0.91)    llm   classify_company.v1
```

Read the audit log, find every record for the lead and its `merged_from` members, keep only the latest `stage_run_id` per stage, and print with `rich`.

### 11. Pipeline stages

Add `enrich_leads(run_id)` and `validate_leads(run_id)` to the pipeline and CLI, both idempotent with summaries: domains found, fetched, refused (with reasons), cached, classified, left empty; and ready / review / rejected counts by reason.

## Tests to write

- `is_public_ip` refuses `127.0.0.1`, `10.1.2.3`, `172.16.0.1`, `192.168.1.1`, `169.254.169.254`, `::1`, `fc00::1`, `0.0.0.0`, and accepts a public address.
- `fetch_homepage` with **respx** (no real network): a normal page; a redirect to `http://127.0.0.1/` is refused; a body over the limit is cut; a timeout gives a clean failure, not an exception. Patch `resolve_public` or `socket.getaddrinfo` so tests don't depend on DNS.
- Invalid domain strings (`acme.com/../`, `a b.com`, `user@host`) are refused before any network call.
- `extract` on a saved fixture HTML file gives the expected title, description and text.
- Classification below threshold leaves the field empty and flags the lead (fake LLM client).
- An injection string in a company cell sets `suspected_injection` and lands in review; the fake LLM's output for that lead still only contains allowed enum values.
- Each validation rule routes a hand-made lead to the right file with the right reason.
- Review import: an edit creates a `source=human` change; an unknown `lead_id` is an error; a rejected lead moves to `rejected.csv`; an edited email is re-cleaned.
- `explain` output for a merged lead includes both raw rows and the AI decision.

## Done when

- [ ] Domains only from work emails
- [ ] Fetcher with scheme check, SSRF guard re-checked on redirects, timeout, size limit, concurrency limit and cache
- [ ] Industry and size classification with evidence and confidence threshold
- [ ] Injection detector flags suspicious text
- [ ] `ready.csv`, `review_queue.csv` (with reasons and suggested fixes) and `rejected.csv`
- [ ] Human re-import, logged as `source=human`
- [ ] `leadflow explain` shows a lead's full history
- [ ] Review rate measured on generated data (target under 10%)

## DECISIONS.md entries

- **D22: Enrichment only from the company's own homepage, and only for work-email domains.**
- **D23: SSRF guard design and the documented rebinding risk.**
- **D24: Empty is better than wrong;** confidence thresholds for enrichment.
- **D25: Three outcomes (ready, review, rejected) with plain-language reasons.**
- **D26: Human edits are first-class audit records.**

## Traps

- Only checking the first URL and then letting the client follow redirects.
- Checking only the first resolved IP. A name can resolve to several; check all of them.
- Reading the whole body before checking its size.
- Letting the model fill the industry from the company *name* when the page fetch failed. No page, no classification.
- A review queue with reasons like `flag_7`. The reviewer is a marketing person; write reasons they understand.

## Check your understanding

<details><summary>Why re-check the address after every redirect?</summary>

Because the first URL can be perfectly public and then redirect to `http://169.254.169.254/` or `http://localhost:8080/admin`. If the client follows redirects automatically, your check on the first URL protects nothing.
</details>

<details><summary>Why does the injection detector not count as the defence?</summary>

Pattern matching is easy to evade with rephrasing, other languages or encoding. The real defences are structural: data is delimited, outputs are limited to fixed values, and the model can't trigger the upload. The detector just helps a person notice the attempt, and lets the eval count it.
</details>

<details><summary>Why is "size" usually unknown, and why is that fine?</summary>

Homepages rarely state headcount. Forcing an answer would produce a confident-looking guess. Reporting a high "unknown" rate honestly, and listing paid enrichment APIs as a next step, is better engineering than inventing numbers.
</details>

<details><summary>Why must an edited email go through the cleaning rules again?</summary>

People make the same mistakes the original file had: uppercase, spaces, typos. The rules are the single definition of "clean", and human input isn't exempt from it. The human edit is recorded, then the rule changes on top of it are recorded too.
</details>
