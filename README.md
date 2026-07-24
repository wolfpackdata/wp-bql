# BigQuery-Looker Analytics Workflow (`bql`)

Spin up a standardized, layered BigQuery analytics environment — and the Looker Studio
connection on top of it — in one guided walkthrough instead of forty minutes of clicking
through the Cloud Console.

The premise: **the client owns their data.** Everything is provisioned inside a Google Cloud
project the client (or you) already owns, and the consultant works inside it as a guest whose
access can be revoked at any time. Nothing is copied into a platform you'd have to migrate
off later.

> **Status: stage one.** The internal path — provisioning environments in your own projects —
> works today. The client-facing onboarding and authorization flow is specced but not built;
> see [docs/spec/04-client-onboarding.md](docs/spec/04-client-onboarding.md).

---

## What it creates

From the `standard` blueprint, four datasets per environment, each a stage in the path from
raw client data to a dashboard:

| Dataset | Holds |
| --- | --- |
| `<slug>_raw` | Exactly what the client gave you, never edited. The audit trail. |
| `<slug>_staging` | Type-cast, deduplicated, renamed. One view per raw table, no joins yet. |
| `<slug>_clean` | The conformed business model — joined entities at an agreed grain. |
| `<slug>_analysis` | Curated tables and views shaped for a question. Looker Studio reads only from here. |

The layering isn't arbitrary — it's the standard analytics-engineering split (dbt calls the
middle two staging and marts). Keeping raw untouched is what lets you trace any number on a
dashboard back to the file it came from. Because the four layers *are* the dbt convention
under Wolfpack names, `bql` is growing the ability to **generate and run a real dbt project**
bound to the environment it provisions — driven from Python, no keys, no separate toolchain.
See [Roadmap](#roadmap--dbt-driven-transformation) and
[docs/spec/05-dbt-project-generation.md](docs/spec/05-dbt-project-generation.md).

---

## Install

```bash
git clone https://github.com/wolfpackdata/wp-bql.git
cd wp-bql
python -m venv .venv
.venv\Scripts\activate          # Windows;  source .venv/bin/activate on macOS/Linux

pip install -e ".[dev,gcp]"
```

The `gcp` extra pulls in the Google client libraries. Leave it out and everything still
installs and runs — you just can't reach real BigQuery, which is exactly what `--offline`
mode is for.

### Authenticate

```bash
gcloud auth application-default login
```

Downloaded service-account key files are deliberately not supported. If you need to act as a
service account, set `BQL_IMPERSONATE_SERVICE_ACCOUNT` and `bql` will impersonate it — no key
ever touches disk.

---

## Quickstart

```bash
# See what blueprints exist
bql blueprints

# Walk through creating an environment (nothing touches Google Cloud yet)
bql new

# Check permissions, names, and locations before changing anything
bql doctor acme

# See exactly what would change
bql plan acme

# Apply for real
bql apply acme --no-dry-run
```

`apply` is a **dry run by default**. It prints the full plan and changes nothing unless you
pass `--no-dry-run`.

### Try it with no Google account at all

Every read/write command takes `--offline`, which swaps real BigQuery for an in-memory
stand-in. The plan output is real; the cloud calls are not.

```bash
bql new
bql plan acme --offline
bql apply acme --offline --no-dry-run
```

---

## Commands

| Command | What it does |
| --- | --- |
| `bql blueprints` | List the built-in environment blueprints |
| `bql new` | Interactive wizard — creates and saves an environment definition |
| `bql list` | List saved environments |
| `bql doctor <slug>` | Pre-flight checks: permissions, dataset names, labels, location conflicts |
| `bql plan <slug>` | Show what applying would change, and why |
| `bql apply <slug>` | Reconcile the project with the blueprint (dry run unless `--no-dry-run`) |
| `bql docs <slug>` | Regenerate the client authorization guide and the internal runbook |
| `bql looker <slug>` | Print a pre-filled Looker Studio connection URL for the analysis layer |

### Generated documentation

`bql apply` and `bql docs` write two documents per environment:

- **`client-authorization.md`** — plain-language, no internal references. Explains what
  BigQuery is, exactly which roles you need and the honest reason for each, and how to revoke
  access. Send this one to the client.
- **`internal-runbook.md`** — what was provisioned where, the working conventions for each
  layer, and a troubleshooting table. Keep this one.

---

## Customising what gets created

A blueprint is a YAML file. Copy the built-in one, edit it, point at it:

```bash
python -c "import bqlooker.templates.blueprints as b, pathlib; print(pathlib.Path(b.__file__).parent)"
# copy standard.yaml out of that directory, edit it, then:
bql new --blueprint ./my-blueprint.yaml
```

Add layers, change retention, change the labels. This is the seam for "what happens when a
new BigQuery project is onboarded" — you answer it by editing a blueprint, not by editing
code.

---

## Roadmap — dbt-driven transformation

`bql` provisions the four **datasets** today; the SQL that moves data from `raw` to
`analysis` is still hand-written. The next workstream closes that gap by generating a real,
correctly-structured [dbt](https://docs.getdbt.com/) project — and running it — entirely from
Python. Full design in
[docs/spec/05-dbt-project-generation.md](docs/spec/05-dbt-project-generation.md).

The blueprint layers map 1:1 onto dbt's canonical structure, so no new naming is invented:

| Blueprint layer | dbt concept | Materialization |
| --- | --- | --- |
| `raw` | Sources (declarations only) | — |
| `staging` | Staging models — 1:1 with each raw table, no joins | view |
| `clean` | Intermediate models | view / ephemeral |
| `analysis` | Marts — what Looker Studio reads | table |

Two planned commands, both dry-by-default like the rest of the CLI:

| Command | What it will do |
| --- | --- |
| `bql dbt init <slug>` | Generate a dbt project (folders, `dbt_project.yml`, a keyless `profiles.yml`, `sources` + 1:1 staging stubs introspected from the `raw` dataset) bound to a saved environment |
| `bql dbt build <slug>` | Run the project via dbt-core's Python `dbtRunner` — compile-only by default, `--no-dry-run` to build models and tests for real |

dbt is driven **in-process** (`dbtRunner`, not a shelled-out binary) behind a `bqlooker/dbt/`
seam mirroring `gcp/`, shipped as an optional `dbt` extra, and authenticated with the same
keyless posture as everything else — ADC for your own projects, service-account impersonation
for client-owned ones. No key file is ever generated.

## Running a test instance

`bql` keeps everything it owns — saved environments, generated documents, logs — under a
single data directory. You can point a second copy at a different directory and run it beside
your real one without the two ever seeing each other.

```powershell
# Windows
.\scripts\run-test-instance.ps1 list
.\scripts\run-test-instance.ps1 new
```

```bash
# macOS / Linux
./scripts/run-test-instance.sh list
```

The launcher sets `BQL_DATA_DIR` **for that process only** — your real environments are never
read, written, or listed. To start over from factory-fresh:

```powershell
.\scripts\run-test-instance.ps1 --reset
```

`--reset` deletes the test data directory and nothing else. It refuses to run if the
configured test directory looks like your real one.

### Two cautions

1. **The two instances look identical on screen.** `bql` prints a yellow `TEST INSTANCE`
   banner whenever it's running against an overridden data directory — check for it before
   doing anything destructive.
2. **A test instance is only isolated on *your* disk.** If you point a test environment at a
   real Google Cloud project and run `apply --no-dry-run`, it will create real datasets in
   that real project. Isolation covers this tool's own state, not Google's. Use `--offline`,
   or a throwaway project, when you mean to test rather than provision.

---

## Development

```bash
pytest                                  # the full suite — the pre-merge gate
pytest --cov=bqlooker --cov-report=term-missing
ruff check . && ruff format --check .
```

The test suite runs with no credentials and no network. Everything that touches Google is
behind `src/bqlooker/gcp/`, and the tests use the in-memory gateway.

### Layout

```
src/bqlooker/
  blueprint.py     # the declarative environment definition (YAML → validated model)
  environment.py   # a blueprint bound to a real project; saved to disk as JSON
  plan.py          # diff desired vs observed, then reconcile — nothing writes without a plan
  preflight.py     # the checks that run before anything is applied
  docgen.py        # client-facing and internal documentation generation
  looker.py        # Looker Studio Linking API URLs
  wizard.py        # the interactive walkthrough
  cli.py           # the `bql` command
  gcp/             # everything that talks to Google, behind one protocol
    gateway.py     #   the interface
    bigquery.py    #   the real implementation
    memory.py      #   the in-memory one (tests + --offline)
    auth.py        #   credential resolution
docs/
  spec/            # the written specification
  research/        # capability and prior-art research backing the design decisions
transcripts/       # the original recorded product description
```

---

## Background

- [docs/spec/](docs/spec/) — the specification: product overview, environment blueprint,
  the internal wizard, the stage-two client onboarding flow,
  [dbt project generation](docs/spec/05-dbt-project-generation.md), and a future
  [natural-language query layer](docs/spec/06-nl-query-layer.md) over the analysis layer.
- [docs/research/](docs/research/) — what Python can and cannot do against Google Cloud, and
  the buy-vs-build landscape review.
- [transcripts/](transcripts/) — the original recorded description this was all derived from.

---

*Wolf Strategy LLC — internal. See [CLAUDE.md](CLAUDE.md) for the repo's working conventions.*
