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

From the `standard` blueprint, one Cloud Storage landing bucket and four datasets per
environment — the bucket is where the client's data arrives, and the datasets are the stages
on its way to a dashboard:

| Dataset | Holds |
| --- | --- |
| `<slug>_raw` | Exactly what the client gave you, never edited. The audit trail. |
| `<slug>_staging` | Type-cast, deduplicated, renamed. One view per raw table, no joins yet. |
| `<slug>_intermediate` | The modelling work — the first joins across sources, regraining, complex logic built up in readable steps. Not published. |
| `<slug>_marts` | The finished, business-ready tables and views. Looker Studio reads only from here. |

Plus the bucket that feeds it:

| Resource | Holds |
| --- | --- |
| `<project-id>-<slug>-landing` | Every file the client delivers, byte for byte, under its original name. Uniform bucket-level access on, public access prevention enforced, object versioning on — none of which are configurable, because each is a way client data leaks or becomes unrecoverable. |

The bucket name leads with the project id because bucket names share **one global namespace
with every other Google Cloud customer** — `acme-landing` is almost certainly already taken
by a stranger, and a project id is itself globally unique.

**Raw data lands in the bucket first, and BigQuery is loaded from the bucket. Nothing loads
into BigQuery directly, and no client is ever asked to.** Preparing data against objects costs
nothing on BigQuery's query meter; the delivered file survives a bad load; and archive storage
classes undercut BigQuery for data kept for audit but rarely read. The bucket's location is
fixed at creation and must be compatible with the datasets' — the second irreversible decision
the wizard asks about explicitly.

Clients deliver by a signed upload link (no Google account needed), from their own FTP/SFTP
server, or by uploading to the bucket themselves.

The layering isn't arbitrary: the three transformation names are **dbt's de-facto standard**
(staging → intermediate → marts), which Google's own Dataform best practices also prescribe.
Using the standard names means an analyst you hire later recognises the structure without a
briefing. `raw` is not a dbt layer — dbt declares *sources* against tables something else
already loaded, and never creates them, which is exactly the gap this fills. Keeping raw
untouched is what lets you trace any number on a dashboard back to the file it came from.

Each dataset also carries a `layer-alias` label with the plain-language name (`marts` is
labelled `analysis`, `intermediate` is labelled `clean`) so a console dataset list stays
readable to someone who has never used dbt.

Which layer Looker Studio connects to is the blueprint's `serving_layer` — `marts` in the
shipped blueprint. Rename the layers in your own blueprint and `bql looker` follows.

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
| `bql looker <slug>` | Print a pre-filled Looker Studio connection URL for the blueprint's serving layer |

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
  the internal wizard, and the stage-two client onboarding flow.
- [docs/research/](docs/research/) — what Python can and cannot do against Google Cloud, and
  the buy-vs-build landscape review.
- [transcripts/](transcripts/) — the original recorded description this was all derived from.

---

*Wolf Strategy LLC — internal. See [CLAUDE.md](CLAUDE.md) for the repo's working conventions.*
