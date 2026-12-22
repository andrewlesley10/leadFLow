# LeadFlow learning path

This folder teaches you to build LeadFlow yourself, one milestone at a time. The plan itself is in [docs/BUILD_BRIEF.md](../docs/BUILD_BRIEF.md). These guides turn each part of the plan into concrete steps, explain the ideas behind them, and give you questions to test yourself.

## Start here

1. Read **[00-project-explained.md](00-project-explained.md)**. It explains the whole project in plain English: the problem, every moving part, how one lead travels through the system, and the ideas you'll be asked about in interviews. Read it before you write any code, and again after M4 and M8. It makes more sense each time.
2. Work through the milestones in order. Each one builds on the one before it.

| # | Guide | What you'll have at the end | Time |
|---|---|---|---|
| M0 | [Plan and accounts](milestones/M0-plan.md) | A working HubSpot key, a local model, and a written list of open questions | ½ day |
| M1 | [Repo setup and CI](milestones/M1-repo-setup-and-ci.md) | A Python project with linting, type checks, tests and green CI | 1–2 days |
| M2 | [Synthetic data and ground truth](milestones/M2-synthetic-data.md) | A seeded generator that makes messy leads plus the correct answers | 2–3 days |
| M3 | [Ingestion and cleaning](milestones/M3-ingestion-and-cleaning.md) | Any lead file read, mapped and cleaned, with every change logged | 4–5 days |
| M4 | [Duplicates and merging](milestones/M4-dedupe-and-merge.md) | Rules-only duplicate detection with a measured baseline F1 | 4–5 days |
| M5 | [LLM layer](milestones/M5-llm-layer.md) | Validated, cached AI calls for the judgement tasks, and a new F1 | 4–5 days |
| M6 | [Enrichment and review](milestones/M6-enrichment-and-review.md) | Safe website enrichment, a review queue, and `leadflow explain` | 3–4 days |
| M7 | [HubSpot integration](milestones/M7-hubspot.md) | Dry-run plans, plan hashes, and safe, repeatable uploads | 4–5 days |
| M8 | [MCP server and agent](milestones/M8-mcp-and-agent.md) | An AI agent running the whole job from one request | 3–4 days |
| M9 | [Evaluation](milestones/M9-evaluation.md) | Reproducible numbers for every claim in the README | 2–3 days |
| M10 | [Polish and release](milestones/M10-polish-and-release.md) | A public v1.0.0 you can demo in one minute | 2–3 days |

## How each milestone guide is laid out

- **Why this milestone exists.** What problem it solves and where it sits in the pipeline.
- **Learn first.** The ideas to understand before you start, with short explanations.
- **Steps.** Numbered and in order. Each step says what to build, shows the shape of the code, and ends with a **Check:** line telling you how to confirm it works before moving on.
- **Tests to write.** The tests that prove the milestone works.
- **Done when.** A checklist. Don't open the pull request until every box is ticked.
- **DECISIONS.md entries.** The decisions to write down. Writing them yourself is most of the interview preparation.
- **Traps.** Mistakes people commonly make at this stage.
- **Check your understanding.** Questions to answer out loud, without notes. Model answers are folded underneath.

The code in these guides is a starting shape, not finished code. Type it yourself rather than pasting it, change it where your design differs, and make sure you can explain every line. Where a library's API may have changed since this was written (the MCP SDK v2 and HubSpot in particular), the guide says so: check the current docs before you rely on it.

## A routine for every milestone

```bash
git switch main && git pull
git switch -c feat/m3-ingestion-cleaning      # one branch per milestone
# ... build, with small commits:  feat: ..., test: ..., fix: ..., docs: ...
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
git push -u origin HEAD
gh pr create --fill                            # then wait for CI to go green
```

After merging, add the milestone's decisions to `DECISIONS.md` and tick the milestone off below.

## Your progress

- [ ] Read 00-project-explained.md
- [ ] M0 · Plan and accounts
- [ ] M1 · Repo setup and CI
- [ ] M2 · Synthetic data and ground truth
- [ ] M3 · Ingestion and cleaning
- [ ] M4 · Duplicates and merging (baseline F1: ____)
- [ ] M5 · LLM layer (rules + AI F1: ____)
- [ ] M6 · Enrichment and review
- [ ] M7 · HubSpot integration
- [ ] M8 · MCP server and agent
- [ ] M9 · Evaluation
- [ ] M10 · Polish and release

## Working with Claude Code

You can pair with Claude Code using the prompt in section 11 of the brief. To get the most learning out of it:

- Ask it to point you at the matching guide here (for example "we're on M4, follow learning/milestones/M4-dedupe-and-merge.md") so you both follow the same steps.
- Write the first version of each core function yourself, then ask Claude to review it, instead of asking it to write the function.
- After each milestone, answer the "Check your understanding" questions to Claude and ask it to push back where your answer is weak.
