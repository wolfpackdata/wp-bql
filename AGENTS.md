# AGENTS.md — wp-bql

Codex reads this file automatically at the repo root. It is the **repo-level** contract. The
**global** contract — the one that binds Codex in *every* Wolfpack repo — lives at
`~/.codex/AGENTS.md` and is maintained in
[`wolfpackdata/wp-codex-sop`](https://github.com/wolfpackdata/wp-codex-sop). Where the two
disagree, **this file wins** (it is nearer the work).

Keep this file thin. It carries **pointers, not copies**: Codex truncates instruction files
past `project_doc_max_bytes` with no warning, and a stale copy of an SOP silently overrides
the good one.

## Canonical repository
**`wolfpackdata/wp-bql`** — always target this `owner/repo` for issues, PRs, and labels.
Resolve it from git (`gh repo view --json nameWithOwner`), never from the selected subfolder
name.

## GitHub workflow
This repo follows the Wolfpack GitHub SOP —
[`wolfpackdata/wp-github-sop`](https://github.com/wolfpackdata/wp-github-sop), authoritative
text in that repo's `docs/sop/`. **Read it before the first git or GitHub action of a
session**; nothing here overrides it. Risk-tiered changes — auth, data migration, security,
release tooling, CI/rulesets, or the SOP and skills other agents obey — and **every** release
PR take the **AI-review stage** before merge, with Codex as the AI Reviewer: see
`docs/sop/10-ai-review.md` and `docs/sop/runbooks/ai-review.md` in that repo, and
`docs/sop/09-roles-and-permissions.md` for what the AI Reviewer may and may not do (it
reviews; its approval never satisfies the `main` gate).

## Notion workspace
Work that touches the Notion team space follows the Wolfpack Notion SOP —
[Wolfpack Notion SOP](https://app.notion.com/p/39dc70e5c7b481078ab8e2f2de4603b8) (mirror:
`wolfpackdata/wp-notion-team` → `docs/notion-sop/`). **Read it before the first Notion write
of a session**, and before that write confirm via `self` that the identity is **Main**
(`main@wolfstrategyllc.com`, `39cd872b-594c-817a-8412-00023f0d7dc8`) — any other identity is
a hard stop. Codex and Claude both act as Main, so **Codex suffixes every Notion comment it
writes with ` [codex]`**; Claude's are unmarked. If the SOP link doesn't resolve, warn the
Requester it's dead, then search the Notion teamspace for the *Wolfpack Notion SOP* page
(Wolfpack Document Hub) to recover the current URL.

## What this repo is
The **BigQuery-Looker Analytics Workflow** — a Python application that provisions a
standardized, layered BigQuery analytics environment (raw → staging → intermediate → marts,
following dbt's standard vocabulary)
for a client-analysis project, grants the consultant the access they need, and stands up
the Looker Studio connection on top of it. Stage one is the internal path: a wizard that
sprouts a new environment inside Ry's own Google Workspace/BigQuery. Stage two (later) is
the client-facing onboarding + authorization flow, where the client owns their own data
and Ry works inside their project as a contractor partner.

**Product source of truth:** the description Ry recorded is checked in verbatim at
[transcripts/2026-07-21-product-description.srt](transcripts/2026-07-21-product-description.srt).
The written spec derived from it lives in [docs/spec/](docs/spec/); research findings live
in [docs/research/](docs/research/).

**Stack:** Python 3.11+, `src/` layout, packaged with `pyproject.toml` (hatchling), CLI via
Typer, config via Pydantic. Google Cloud calls are isolated behind `src/bqlooker/gcp/` so
the rest of the code is testable without credentials.

**Commands** (from the repo root, inside the venv):

```bash
pip install -e ".[dev]"    # install with dev extras
pytest                     # full test suite — the pre-merge gate
ruff check . && ruff format --check .
bql --help                 # the CLI
```

**Test instance:** all mutable state lives under one overridable data directory
(`BQL_DATA_DIR`). `scripts/run-test-instance.ps1` launches a factory-fresh instance
against a throwaway data dir without touching real state — see the README.

**Safety rule specific to this repo:** anything that mutates real Google Cloud state
(datasets, IAM bindings, projects) must support `--dry-run` and must print the full plan
before applying. Never widen an IAM binding or delete a dataset without an explicit,
non-default confirmation flag.
