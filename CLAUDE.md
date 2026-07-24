# CLAUDE.md — wp-bql

## Canonical repository
**`wolfpackdata/wp-bql`** — always target this `owner/repo` for issues, PRs,
and labels. Resolve it from git (`gh repo view --json nameWithOwner`), never from the
selected subfolder name.

## Identity — who "me" is
When Ry says **"me" / "I" / "assign to me" / "my"**, he means the human **Ryan** —
`ryan@wolfstrategyllc.com` (Notion user id `255d872b-594c-8138-bcae-000259c16f42`).
**Claude's own connected identity is `main@wolfstrategyllc.com`** (Notion user "Main",
id `39cd872b-594c-817a-8412-00023f0d7dc8`) — Claude signs in and acts as `main@`, which is
**never** "me." Any assignee, calendar invite, document ownership, task owner, or @-mention
made on Ry's behalf must target `ryan@`, never `main@`.

## GitHub workflow
This repo follows the Wolfpack GitHub SOP (the `github-gitflow` and `create-github-issue`
skills + the [`wolfpackdata/wp-github-sop`](https://github.com/wolfpackdata/wp-github-sop)
repo). Nothing here overrides it — see those for branching, commits, PRs, labels,
versioning, and releases. Sessions that can't load the skills (e.g. the mobile app) read
the SOP from that repo's `docs/sop/`.

## Notion workspace
Work that touches my Notion team space follows the Wolfpack Notion SOP (the
`notion-create-project` / `-task` / `-product` / `-client` and `notion-link-task-github`
skills + the `wolfpackdata/wp-notion-team` repo's `docs/notion-sop/`). Nothing here
overrides it — the live Notion team space is authoritative for icons, templates, and schema.
Full SOP page (readable from any session, mobile included):
[Wolfpack Notion SOP](https://app.notion.com/p/39dc70e5c7b481078ab8e2f2de4603b8). If that
link doesn't resolve, warn Ry it's dead, then search the Notion teamspace for the
*Wolfpack Notion SOP* page (Wolfpack Document Hub) to recover the current URL.

## What this repo is
The **BigQuery-Looker Analytics Workflow** — a Python application that provisions a
standardized, layered BigQuery analytics environment (raw → staging → clean → analysis)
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
