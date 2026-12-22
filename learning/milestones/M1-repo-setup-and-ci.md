# M1 · Repo setup and CI

> **Time:** 1–2 days · **Branch:** `chore/m1-repo-setup` · **Brief:** 6.1

## Why this milestone exists

Everything later depends on fast, automatic feedback: does it lint, does it type-check, do the tests pass? Setting this up first means every later milestone is checked the same way, on every commit and every pull request. It also makes the repo look professional from the first commit, which matters when the repo is your portfolio.

## Learn first

- **`uv`.** A fast Python package and project manager. `uv add x` updates `pyproject.toml` and the lockfile `uv.lock`; `uv run cmd` runs a command in the project's environment. The lockfile pins exact versions so CI and your laptop install the same thing.
- **`src/` layout.** Code lives in `src/leadflow/`, so tests import the *installed* package, not whatever happens to be in the current folder. This catches packaging mistakes early.
- **ruff.** Linter and formatter in one, replacing flake8, isort and black.
- **mypy `--strict`.** Requires type hints everywhere and refuses `Any` leaking in silently. Painful for a day, then it catches real bugs.
- **pydantic-settings.** Reads configuration from environment variables and `.env` into a typed object, so a typo in a setting name fails at startup instead of halfway through a run.
- **structlog.** Structured logging: each log line is a JSON object with fields (`run_id`, `stage`, `event`), so logs can be searched and filtered.
- **pre-commit.** Runs checks before each commit, so broken code rarely reaches CI.
- **Pinning actions to SHAs.** A tag like `v4` can be moved to different code by whoever controls the action. A full commit SHA can't, so it protects you against a compromised action.

## Steps

### 1. Branch and initialise the project

```bash
cd ~/Documents/repos/leadFLow
git switch -c chore/m1-repo-setup
rm -rf .venv scratch/.venv     # the throwaway env from M0
uv init --package --name leadflow --python 3.12 .
```

Check what `uv init` created. You want `pyproject.toml`, `src/leadflow/__init__.py` and `.python-version`. Keep the existing `README.md`.

Create the folders from the brief's repo structure, with empty `__init__.py` files where they're packages:

```bash
mkdir -p src/leadflow/core src/leadflow/llm/prompts src/leadflow/integrations \
         tests/unit tests/property tests/contract tests/integration \
         scripts evals sample_data
touch src/leadflow/core/__init__.py src/leadflow/llm/__init__.py \
      src/leadflow/integrations/__init__.py src/leadflow/py.typed
```

`py.typed` tells mypy and other tools the package ships type hints.

### 2. Add dependencies

```bash
uv add pydantic pydantic-settings "pydantic[email]" structlog typer httpx
uv add --dev ruff mypy pytest pytest-cov hypothesis pre-commit respx
```

Add the rest as each milestone needs them (pandas in M3, rapidfuzz in M4, ollama in M5, and so on). Adding dependencies only when needed keeps each pull request focused, and each one is easy to justify.

**Check:** `uv run python -c "import leadflow; print('ok')"` prints `ok`.

### 3. Configure the tools in `pyproject.toml`

```toml
[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "B", "UP", "SIM", "RUF", "S", "PTH"]
ignore = []

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S101"]          # assert is fine in tests

[tool.mypy]
strict = true
python_version = "3.12"
files = ["src", "tests"]
plugins = ["pydantic.mypy"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers"
markers = [
  "integration: talks to real HubSpot or Ollama; skipped in CI",
]

[tool.coverage.run]
source = ["leadflow"]
branch = true

[tool.coverage.report]
show_missing = true
# fail_under = 85   # switch on in M3, once there's real code to cover
```

Why each ruff rule set: `E`/`F` basic errors, `I` import order, `B` common bugs, `UP` modern syntax, `SIM` simplifications, `RUF` ruff's own checks, `S` security (bandit), `PTH` prefer `pathlib`.

### 4. Configuration with pydantic-settings

`src/leadflow/config.py`:

```python
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="LEADFLOW_", extra="ignore")

    # Paths
    data_dir: Path = Path(".leadflow")

    # HubSpot
    hubspot_service_key: SecretStr | None = Field(default=None, alias="HUBSPOT_SERVICE_KEY")
    hubspot_base_url: str = "https://api.hubapi.com"

    # LLM
    ollama_model: str = "qwen2.5:7b"
    ollama_host: str = "http://localhost:11434"

    # Cleaning
    default_phone_region: str = "LK"


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

Points worth understanding:
- `SecretStr` hides the key in logs and reprs: printing it shows `**********`. You call `.get_secret_value()` only where the key is actually sent.
- `env_prefix="LEADFLOW_"` keeps your settings from clashing with other programs' environment variables. The HubSpot key keeps its plain name through `alias`.
- `get_settings()` is cached, and tests can call `get_settings.cache_clear()` to reload with different values.

Create `.env.example` (committed) listing every setting with fake values:

```bash
HUBSPOT_SERVICE_KEY=your-service-key-here
LEADFLOW_OLLAMA_MODEL=qwen2.5:7b
LEADFLOW_DEFAULT_PHONE_REGION=LK
```

You'll add thresholds, weights and the field allowlist here as later milestones need them.

### 5. Logging with email masking

`src/leadflow/logging.py`:

```python
import re
from typing import Any

import structlog

_EMAIL = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


def mask_emails(text: str) -> str:
    """j.smith@acme.com -> j***@acme.com"""
    return _EMAIL.sub(r"\1***@\2", text)


def _mask_processor(_: Any, __: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    return {k: mask_emails(v) if isinstance(v, str) else v for k, v in event_dict.items()}


def configure_logging(json: bool = True) -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,  # carries run_id into every line
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            _mask_processor,
            structlog.processors.JSONRenderer() if json else structlog.dev.ConsoleRenderer(),
        ]
    )
```

Later, at the start of a run: `structlog.contextvars.bind_contextvars(run_id=run_id)`, and every log line from then on includes it.

### 6. A first test and a CLI stub

`tests/unit/test_logging.py`:

```python
from leadflow.logging import mask_emails


def test_masks_email() -> None:
    assert mask_emails("contact j.smith@acme.com now") == "contact j***@acme.com now"


def test_leaves_other_text() -> None:
    assert mask_emails("no email here") == "no email here"
```

`src/leadflow/cli.py`:

```python
import typer

app = typer.Typer(help="LeadFlow: clean event leads into HubSpot.")


@app.command()
def version() -> None:
    """Print the LeadFlow version."""
    from importlib.metadata import version as v

    typer.echo(v("leadflow"))
```

In `pyproject.toml`:

```toml
[project.scripts]
leadflow = "leadflow.cli:app"
```

**Check:** `uv run leadflow version` prints `0.1.0`, and `uv run pytest` passes.

### 7. pre-commit

`.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: vX.Y.Z            # run `pre-commit autoupdate` to fill in the latest
    hooks:
      - id: ruff
        args: [--fix]
      - id: ruff-format
  - repo: https://github.com/gitleaks/gitleaks
    rev: vX.Y.Z
    hooks:
      - id: gitleaks
  - repo: local
    hooks:
      - id: mypy
        name: mypy
        entry: uv run mypy
        language: system
        pass_filenames: false
        types: [python]
```

```bash
uv run pre-commit autoupdate
uv run pre-commit install
uv run pre-commit run --all-files
```

### 8. GitHub Actions CI

`.github/workflows/ci.yml`:

```yaml
name: CI
on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<SHA>          # vN
      - uses: astral-sh/setup-uv@<SHA>        # vN
        with:
          enable-cache: true
      - run: uv sync --locked
      - run: uv run ruff check .
      - run: uv run ruff format --check .
      - run: uv run mypy
      - run: uv run pytest -m "not integration" --cov --cov-report=term --cov-report=xml

  secrets:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<SHA>          # vN
        with:
          fetch-depth: 0
      - uses: gitleaks/gitleaks-action@<SHA>  # vN
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

To find the SHA for a tag, for example the latest `actions/checkout` release:

```bash
gh release view --repo actions/checkout --json tagName -q .tagName       # e.g. v5.0.0
git ls-remote https://github.com/actions/checkout refs/tags/v5.0.0      # the SHA
```

Write the SHA in the `uses:` line and the tag in the comment beside it, so humans can read it and Dependabot can update it.

`permissions: contents: read` gives the workflow's token the least access it needs.

`.github/dependabot.yml`:

```yaml
version: 2
updates:
  - package-ecosystem: "uv"
    directory: "/"
    schedule: { interval: "weekly" }
  - package-ecosystem: "github-actions"
    directory: "/"
    schedule: { interval: "weekly" }
```

If Dependabot rejects the `uv` ecosystem, check GitHub's docs for its current support and use `pip` as the fallback.

### 9. README skeleton with a badge

```markdown
# LeadFlow

![CI](https://github.com/andrewlesley10/leadFLow/actions/workflows/ci.yml/badge.svg)

Turns messy post-event lead spreadsheets into clean, deduplicated contacts in HubSpot,
run by an AI agent through MCP, with a person approving every upload.

> Work in progress. See [docs/BUILD_BRIEF.md](docs/BUILD_BRIEF.md).
```

Note: the badge only renders for people who can see the repo, so it'll show for you now and for everyone once it's public.

### 10. Commit, push, open the pull request

```bash
git add -A
git status            # make sure .env is NOT listed
git commit -m "chore: set up project, tooling and CI"
git push -u origin HEAD
gh pr create --fill
gh pr checks --watch
```

Merge when green.

## Tests to write

- `mask_emails` masks normal emails, multiple emails in one string, and leaves text without emails alone.
- `Settings` loads a value from an environment variable (use pytest's `monkeypatch.setenv` and `get_settings.cache_clear()`).
- `SecretStr` doesn't reveal the key: `"real-key" not in repr(settings)`.

## Done when

- [ ] `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest` passes locally
- [ ] pre-commit runs on commit
- [ ] CI runs on the pull request and is green, with all actions pinned to SHAs
- [ ] gitleaks runs in CI; Dependabot config committed
- [ ] `.env.example` committed, `.env` ignored
- [ ] README shows the green badge

## DECISIONS.md entries

- **D3: Tooling choices.** uv, ruff, mypy strict, and why strict typing is worth it for a data pipeline.
- **D4: Configuration through environment and `.env`.** No constants in code; secrets as `SecretStr`.

## Traps

- Running `uv init` without `--package`, which gives a flat layout instead of `src/`.
- mypy errors from libraries without type hints: add `[[tool.mypy.overrides]]` with `ignore_missing_imports = true` for that module only, never globally.
- Turning on the coverage gate before there's code: CI fails for a reason that teaches you nothing.
- Pinning to a SHA without the tag comment: nobody, including you in a month, can tell which version it is.

## Check your understanding

<details><summary>Why pin GitHub Actions to commit SHAs instead of tags?</summary>

Tags can be moved to point at different code, so a compromised or careless maintainer can change what runs in your CI. A SHA identifies exact content and can't change. Dependabot still keeps them up to date by proposing new SHAs.
</details>

<details><summary>Why mask emails in logs when the data is synthetic?</summary>

Because the code will eventually handle real data, and logs get copied, shipped to logging services and shared in bug reports. Building the habit and the code now means it's already there. It's also a concrete privacy point for the README.
</details>

<details><summary>What does `uv sync --locked` do in CI, and why `--locked`?</summary>

It installs exactly the versions in `uv.lock`. `--locked` fails if the lockfile is out of date with `pyproject.toml`, so CI never silently resolves different versions from what you tested locally.
</details>
