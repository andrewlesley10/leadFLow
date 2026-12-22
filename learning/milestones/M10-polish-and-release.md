# M10 · Polish and release

> **Time:** 2–3 days · **Branch:** `docs/m10-release` · **Brief:** 1 ("The end goal"), 10 (M10), 12

## Why this milestone exists

A hiring manager gives your repo about a minute. In that minute they should understand the problem, see it working, see the numbers, and see that you think about safety. This milestone turns a finished project into a convincing one, and turns your DECISIONS.md into interview preparation.

## Learn first

- **Readers skim.** The top of the README does almost all the work: what it is, a GIF of it working, and the results table. Details go lower down or in `docs/`.
- **Quickstart as a test.** If a stranger can't get from `git clone` to a working demo in five commands, the project looks unfinished, whatever the code quality.
- **Semantic versioning.** `v1.0.0` means "this is the first version I stand behind". Later fixes are `1.0.1`, new features `1.1.0`.
- **Going public is publishing.** Once the repo is public, anything in its git history is public too, including a key committed and deleted six weeks ago.

## Steps

### 1. Clean up the code

```bash
git switch main && git pull && git switch -c docs/m10-release
uv run ruff check . && uv run mypy && uv run pytest --cov
grep -rn "TODO\|FIXME\|print(" src/ | grep -v "^src/leadflow/cli.py"
```

Resolve or ticket every TODO. Delete `scratch/` and dead code. Check that coverage on `src/leadflow/core` is 85%+.

### 2. Record the demo GIF

Use [vhs](https://github.com/charmbracelet/vhs) (scripted, so you can re-record it identically) or asciinema with `agg`.

`docs/demo.tape`:

```
Output docs/demo.gif
Set FontSize 16
Set Width 1200
Set Height 700
Type "uv run leadflow agent 'Clean sample_data/demo.csv for the Colombo AI Summit and show me the upload plan'"
Enter
Sleep 25s
Type "no"
Enter
Sleep 3s
```

Keep it under 30 seconds. Use a small demo file and a warm LLM cache so it's fast. Show the moment it stops and asks before uploading; that's the safety story in one frame.

Alternatively record Claude Code driving the MCP server. Either works; the local agent shows the "fully free" angle.

### 3. Write the README

Suggested order:

1. **Title and one-line description**, with CI and coverage badges.
2. **The problem in two sentences.**
3. **Demo GIF.**
4. **Results table** (from M9), with a link to `evals/results/results.md`.
5. **How it works:** the mermaid architecture diagram from the brief (GitHub renders mermaid), plus a five-line description of the pipeline.
6. **Where the AI is used, and where it isn't:** the four AI tasks, and one sentence on "rules first".
7. **Safety design:** dry run, review queue, plan hash with server-side confirmation, field allowlist, no blank overwrites, SSRF guard, injection handling, synthetic data only, local model.
8. **Quickstart** (five commands or fewer):
   ```bash
   git clone https://github.com/andrewlesley10/leadFLow && cd leadFLow
   uv sync
   ollama pull qwen2.5:7b
   uv run python scripts/generate_leads.py --seed 1 --n-people 100
   uv run leadflow agent "Clean sample_data/gen/summit_badges.csv for Demo Summit and show the plan"
   ```
   Then a short section on adding a HubSpot Service Key for real uploads.
9. **MCP tools:** the table of nine tools, and how to add the server to Claude Code.
10. **Testing:** the test layers and how to run them, including the eval.
11. **Limitations:** be specific (size is usually unknown; Mac-names aren't fixed; rebinding gap in the fetcher; HubSpot match by email only; small local models are unreliable agents).
12. **What I'd do next:** company records and associations, a Salesforce connector behind the same interface, optional paid enrichment, a small review UI, the IP-pinned fetcher.
13. **Design decisions:** link to `DECISIONS.md`.

Test the quickstart in a fresh clone in a temporary folder, with a fresh `.leadflow` directory. Fix anything that fails.

### 4. Finish DECISIONS.md

Make sure every decision has context, the decision, alternatives considered, and consequences, in plain English. Add a contents list at the top. Then read it out loud. Every entry should take you under a minute to explain without looking at it. If one doesn't, rewrite it until it does: that's your interview preparation.

### 5. Prepare to go public

```bash
# Scan the whole git history for secrets, not just the current files
gitleaks git . --verbose          # older gitleaks versions: gitleaks detect --source .

# Make sure no real personal data is committed
git log --all --stat | grep -i -E "\.csv|\.xlsx"
```

Check every committed data file is synthetic. If a secret is ever found in history, rotate the key in HubSpot first (assume it's leaked), then rewrite history before going public.

### 6. Tag and release

```bash
git switch main && git pull
git tag -a v1.0.0 -m "LeadFlow v1.0.0"
git push origin v1.0.0
gh release create v1.0.0 --title "LeadFlow v1.0.0" --notes-file docs/RELEASE_NOTES.md
```

Release notes: what it does, the headline results, how to install, known limitations.

### 7. Make it public and fill in the About box

```bash
gh repo edit --visibility public --accept-visibility-change-consequences
gh repo edit --description "Clean, deduplicate and enrich event leads into HubSpot via an MCP server, with a local open model and human-approved uploads." \
  --add-topic mcp --add-topic llm --add-topic ollama --add-topic hubspot \
  --add-topic entity-resolution --add-topic python
```

Pin the repo on your GitHub profile (Profile → Customize your pins). Check the README renders well, including the mermaid diagram and the GIF.

### 8. Practise the story

Using section 11 of [00-project-explained.md](../00-project-explained.md):
- Record yourself giving the 30-second, 1-minute and 2-minute explanations.
- Answer all the questions in section 12 of that file and in every milestone's "Check your understanding", out loud, without notes.
- Ask Claude Code to play a sceptical interviewer: "Read DECISIONS.md and evals/results/results.md and challenge my three weakest decisions."

## Done when

- [ ] README complete with GIF, results, architecture, safety design, quickstart, limitations, next steps
- [ ] Quickstart verified in a fresh clone
- [ ] DECISIONS.md has at least 8 complete decisions you can explain without notes
- [ ] Full-history secret scan clean; only synthetic data committed
- [ ] `v1.0.0` tagged and released
- [ ] Repo public, About box and topics filled in, pinned
- [ ] You've practised the explanations out loud

## Traps

- A README that starts with installation instructions. Start with the problem and the GIF.
- Results in the README that don't match `results.md`.
- Going public before scanning history.
- Listing limitations vaguely ("could be improved"). Specific limitations show you understand the system.

## Check your understanding

<details><summary>What should someone know after 60 seconds on your repo?</summary>

What problem it solves, that it works (GIF), how well it works (results table), that the AI is used deliberately and measured, and that it can't damage a CRM without a person's approval.
</details>

<details><summary>Why list limitations prominently?</summary>

Every real system has them. Naming them shows you understand where your system breaks and why, which is exactly what someone hiring an engineer to work with clients needs to see. It also stops a reviewer from finding them first and wondering whether you knew.
</details>
