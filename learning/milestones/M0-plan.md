# M0 · Plan and accounts

> **Time:** ½ day · **Branch:** none yet (work on `main` or locally) · **Brief:** sections 1–5, 10, 11

## Why this milestone exists

Before writing project code, you need to know the plan well enough to spot problems in it, and you need the two external pieces working: a HubSpot account you can safely write to, and a local model. Finding out on day 20 that your laptop can't run a 7B model, or that your HubSpot key lacks a scope, is expensive. Finding out today costs an hour.

## Learn first

- **Why a test CRM.** You'll create, update and possibly break contacts. Never point LeadFlow at a real company's HubSpot. A free account or a developer test account is a sandbox you're allowed to damage.
- **Least privilege.** A key should have only the permissions the program needs. LeadFlow needs to read and write contacts, nothing else. If the key leaks, the damage is limited to that.
- **Model size against RAM.** A 7B model in Ollama's default 4-bit format needs roughly 5–6 GB of memory; a 3B model about 2–3 GB. With 8 GB of RAM in total, use a 3B model. With 16 GB or more, 7–8B is comfortable.
- **Why read the whole brief first.** Senior engineers question a plan before building it. The brief itself asks you to say if anything is unclear, out of date, or could be done better.

## Steps

### 1. Read the brief and `00-project-explained.md` end to end

Read [docs/BUILD_BRIEF.md](../../docs/BUILD_BRIEF.md) once quickly, then once slowly with a notes file open.

Create `docs/OPEN_QUESTIONS.md` and write down anything you don't understand or disagree with. Some to get you started (these are real gaps in the brief worth thinking about):

- `Lead.email` is `EmailStr`, so a lead with an invalid email can't be stored as a `Lead`. Should invalid emails be `None` with a flag, while the raw value stays in `RawLead`? (Recommended: yes.)
- The brief's block keys use *company domain* plus last-name initial. A duplicate with a gmail address has no company domain. Should there also be a *company matching key* plus last-name initial key? (Recommended: yes; see M4.)
- Creating the custom `leadflow_event` and `leadflow_run_id` HubSpot properties through the API needs an extra schema scope. Create them once by hand in the HubSpot UI instead, so the key keeps only the two contact scopes? (Recommended: yes; see M7.)
- An 85% coverage gate in CI fails on an empty project. When should the gate switch on? (Recommended: M3, once there's real code.)

**Check:** you can explain the seven pipeline stages and the four AI tasks without looking.

### 2. Create a HubSpot test account and a Service Key

1. Sign up for a free HubSpot account, or a developer account with a test account inside it. Use a test portal, not your employer's.
2. Follow HubSpot's current guide to create a **Service Key** (the brief links it in section 13). Legacy private apps can no longer be created, so don't follow older tutorials that use them.
3. Give it only `crm.objects.contacts.read` and `crm.objects.contacts.write`.
4. Copy the key into a local file that git will ignore. For now:

```bash
cd ~/Documents/repos/leadFLow
printf 'HUBSPOT_SERVICE_KEY=paste-your-key-here\n' > .env
printf '.env\n' >> .gitignore
git check-ignore .env   # must print ".env"; if it prints nothing, stop and fix .gitignore
```

5. Add a few contacts by hand in the HubSpot UI (including one with a lead status set), so you have something to read.

**Check:** `git status` doesn't list `.env`.

### 3. Install Ollama and pull a model

```bash
brew install ollama          # or download the app from ollama.com
ollama serve                 # leave running in its own terminal (the desktop app does this for you)
ollama pull qwen2.5:7b       # or qwen2.5:3b / llama3.2:3b with 8 GB RAM
ollama run qwen2.5:7b "Reply with the single word: ready"
```

Note how long the first reply takes, and how long a second one takes. That's your rough per-call cost, and it explains why caching and the grey zone matter later.

**Check:** the model replies, and `curl http://localhost:11434/api/tags` lists it.

### 4. Write a throwaway smoke-test script

This proves both external pieces work before you build anything. It lives outside the package and gets deleted later.

```bash
uv venv && uv pip install httpx ollama python-dotenv pydantic
mkdir -p scratch && printf 'scratch/\n' >> .gitignore
```

`scratch/smoke.py`:

```python
import os
import time

import httpx
import ollama
from dotenv import load_dotenv
from pydantic import BaseModel

load_dotenv()

# 1. HubSpot: read one contact
key = os.environ["HUBSPOT_SERVICE_KEY"]
r = httpx.get(
    "https://api.hubapi.com/crm/v3/objects/contacts",
    params={"limit": 1, "properties": "email,firstname,lastname"},
    headers={"Authorization": f"Bearer {key}"},
    timeout=10,
)
print("HubSpot status:", r.status_code)
r.raise_for_status()
print("First contact:", r.json()["results"][:1])


# 2. Ollama: structured output
class Verdict(BaseModel):
    verdict: str
    confidence: float


start = time.perf_counter()
resp = ollama.chat(
    model="qwen2.5:7b",
    messages=[
        {
            "role": "user",
            "content": "Are 'Bob Smith, Acme' and 'Robert Smith, Acme Corp' the same person? "
            "Answer with verdict same/different/unsure and a confidence 0-1.",
        }
    ],
    format=Verdict.model_json_schema(),
    options={"temperature": 0},
)
print("Model reply:", Verdict.model_validate_json(resp.message.content))
print(f"Took {time.perf_counter() - start:.1f}s")
```

```bash
uv run python scratch/smoke.py
```

**Check:** HubSpot returns 200 and a contact, and the model returns valid JSON matching `Verdict`. If HubSpot returns 401, the key is wrong; 403 means a missing scope.

### 5. Confirm the GitHub repo

The repo exists at `github.com/andrewlesley10/leadFLow` (private for now). The brief's goal is a public repo, but keep it private until M10 so half-finished work isn't the first impression.

Decide now: the brief calls the package `leadflow`. The repo folder is `leadFLow`. Python packages should be lowercase, so use `leadflow` for the package and keep the repo name as is (or rename it to `leadflow` on GitHub; links redirect).

### 6. Plan your weeks

Put the milestone dates in your calendar at 6–8 hours a week. Write them at the top of `docs/OPEN_QUESTIONS.md`. A plan you can see is a plan you'll follow.

## Done when

- [ ] Brief and explainer read; `docs/OPEN_QUESTIONS.md` written, with your recommended answer to each question
- [ ] HubSpot test account with a Service Key limited to contact read and write
- [ ] `.env` holds the key and is ignored by git
- [ ] Ollama runs a model that fits your RAM; you know roughly how long a call takes
- [ ] `scratch/smoke.py` succeeds for both HubSpot and Ollama

## DECISIONS.md entries

Create `DECISIONS.md` now with this format and the first two entries:

```markdown
# Decisions

## D1: Rules first, AI only for judgement calls
**Context:** ...
**Decision:** ...
**Alternatives considered:** sending whole rows to the model; rules only.
**Consequences:** ...

## D2: Local open model through Ollama instead of a paid API
...
```

Write the context and consequences in your own words. That writing is the interview preparation.

## Traps

- Following an old HubSpot tutorial that uses private app tokens. Use a Service Key.
- Committing `.env`. Always run `git check-ignore .env` after creating it.
- Choosing a model too large for your RAM. It will run, but painfully slowly, because it swaps to disk.

## Check your understanding

<details><summary>Why use a test HubSpot account even though LeadFlow has dry runs and confirmations?</summary>

Because bugs happen in exactly the code meant to prevent them. Defence in depth applies to your own development too: the safest place to find a bug in the upload code is a portal where damage doesn't matter.
</details>

<details><summary>What's the risk of giving the key more scopes "just in case"?</summary>

If the key leaks, or the code has a bug, the damage reaches everything the key can touch. Minimum scopes limit the blast radius, and they're a small, concrete security point to mention in the README.
</details>

<details><summary>Why time the model call now?</summary>

It sets your expectations for performance. If one call takes 3 seconds, sending 1,000 rows to the model takes nearly an hour, which shows why only grey-zone pairs go to the AI and why responses are cached.
</details>
