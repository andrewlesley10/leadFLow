# LeadFlow design decisions

## Inputs and storage

1. **Keep the source.** Each row gets the file digest prefix and its logical row number. We retain every column, including unknown headers. Reordering or editing the file creates new identifiers. The run ID distinguishes replays of the same file.
2. **Use a text reader.** Python's CSV module preserves text, leading zeros and blank lines. Openpyxl reads the first sheet and leaves formulas unevaluated. A numeric Excel cell cannot recover zeros that were already lost. A separate JSON mapping lets a reviewer accept a header suggestion and start a fresh run.
3. **Persist stage boundaries.** SQLite stores a validated snapshot and a change journal. The JSONL file mirrors the journal for inspection. Committing a stage makes subsequent calls resumable. A writer holds a database lock during the stage, so this version targets one local operator. A job queue would suit concurrent imports.

## Matching and review

4. **Use several ways to find candidates.** Exact address, phone, a phonetic name code, and business plus surname initial each catch different variations. This keeps ordinary imports small. Common names and shared numbers can still produce large groups.
5. **Prioritize identity evidence.** Name similarity gets 46%, email local part 18%, company 16%, matching domain 10% and phone 10%. Exact email and a shared valid phone with a very close name get special treatment. Conflicting work emails and inconsistent names can veto a merge. The score ranks pairs and has no probabilistic interpretation.
6. **Keep the ambiguous band.** The default low and high thresholds are 0.70 and 0.95. The [sweep](evals/results.md) shows the effect on recall and review volume. These settings favor exact email and strong phone matches. Tune on independently labelled samples before adopting them for another event. Union-find handles transitive links, followed by a whole-group conflict and size check.
7. **Pick values independently.** Use the most complete name, prefer work email, keep a valid phone and take the last populated title in file order. File order is a proxy for recency. The audit identifies the contributing rows. Reject junk separately and revalidate human corrections. A reviewer must resolve duplicate addresses before both records can proceed.
8. **Constrain model output.** Ollama returns schema-validated JSON at temperature zero. The cache key includes the input, schema, model, version and prompt text. A failed retry leaves ambiguous pairs for people. Optional classifications may stay blank. Industry requires a quote found on the page and size requires an explicit employee count. Evidence checks reduce risk but cannot prove the model interpreted a quote correctly.
9. **Limit contact with websites.** Fetch at most one HTTPS homepage per work domain per stage. Check all DNS results and connect to the selected public IP using the domain for TLS. Skip redirects, compressed responses and oversized pages. This sacrifices coverage on sites that redirect to www. Requests are sequential.

## Integration boundaries

10. **Diff before writing.** Read by email, including alternate addresses for merged rows. Update by CRM ID. A conflict stops planning. The integration omits blank values, keeps the primary CRM address and excludes owner and sales status. Event and run tags accompany a real change. Tags alone never cause an update.
11. **Bind confirmation to the plan.** The fingerprint covers the run, target configuration, proposed operations and prior values of changed fields. Review imports clear approval. Immediately before writing, a second read checks for changes. A CRM edit can still race a write. After a network interruption inspect HubSpot and refresh the plan before retrying.
12. **Separate tools from authority.** The MCP host receives summaries. Upload requires a matching plan, a boolean confirmation and a local human approval. The demo agent only offers dry-run tools to the model. The operator can explicitly enable a final prompt. Keep hosts with shell access restricted, since a process with the user's privileges can invoke the CLI directly.
13. **Keep the first release contact-only.** Company records and associations need independent matching, approval and rollback rules. Contact enrichment writes to a small configurable subset of fields. Creating those properties manually keeps schema permissions off the service key.
