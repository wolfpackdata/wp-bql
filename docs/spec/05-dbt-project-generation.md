# Spec 05 — dbt Project Generation, Driven from Python

> **Status: the mapping is settled; the toolchain is not.** The table under
> [Layer mapping](#layer-mapping--the-contract) is a **committed contract** — it falls out of
> the vocabulary decision already made in
> [02-environment-blueprint.md](02-environment-blueprint.md) and D13 in
> [01-product-overview.md](01-product-overview.md), and code may depend on it. Everything
> after it is **planned design**: nothing in [`src/bqlooker/`](../../src/bqlooker/) generates
> or runs a dbt project today, and one question that decides the auth model —
> [where dbt executes](#where-dbt-executes--unresolved) — is deliberately left open.

## In one paragraph

`bql` provisions the four datasets and stops. They are empty containers, and the SQL that
moves data from `raw` to `marts` is still written by hand. This spec describes closing that
gap: `bql` generates a correctly-structured dbt project bound to the environment it just
provisioned, and can run it — **from Python, in-process**, with the same keyless auth posture
as the rest of the tool and no separate toolchain the consultant has to install and wire up.
The layers `bql` already creates *are* the dbt convention, so nothing new is invented; the
generator's job is to write the folders, the YAML and the stubs that first-party tooling
leaves to the operator.

---

## Why this exists

The [prior-art landscape](../research/prior-art-landscape.md) reaches an unambiguous verdict on
the transformation layer: **adopt dbt's layering convention outright and generate a real dbt
project — do not invent a bespoke scheme.** A hand-rolled layering forfeits dbt's tests, docs,
lineage, packages and hiring pool for nothing.

Half of that verdict is already implemented. [02-environment-blueprint.md](02-environment-blueprint.md)
records the decision to adopt dbt's **names**, and the shipped blueprint provisions
`raw` → `staging` → `intermediate` → `marts`. What was deliberately deferred was the
**toolchain**: nothing generates a dbt or Dataform project, and
[01-product-overview.md](01-product-overview.md) still carries that as the one open decision.

The gap is genuinely unserved by first-party tooling, which is the argument for closing it
here rather than telling operators to do it themselves:

- `dbt init` scaffolds a project but **does not create the `staging` / `intermediate` /
  `marts` folders** — the structure the whole convention is about.
- `dbt-codegen` generates source YAML and base-model SQL but **prints it to stdout** for
  copy-paste; it writes no files.
- Neither knows anything about the datasets `bql` just created, the location they live in, or
  the impersonation the engagement runs under.

So the generator's value is not "run dbt for you." It is that the project it writes is already
bound, correctly, to an environment that exists.

---

## Layer mapping — the contract

`bql`'s blueprint layers map 1:1 onto dbt's
[canonical structure](https://docs.getdbt.com/best-practices/how-we-structure/1-guide-overview).
**This table is the contract between the two vocabularies. The generator reads it; nothing
else redefines it.**

| Blueprint layer | dbt concept | Path in the generated project | Materialization | Model naming |
| --- | --- | --- | --- | --- |
| `raw` | **Sources** — declarations only, never a model layer, never created by dbt | `models/staging/<source>/_<source>__sources.yml` | — (the landed tables themselves) | source `name` is the `<slug>_raw` dataset |
| `staging` | **Staging models** — 1:1 with each raw table; rename, cast, light compute; **no joins** | `models/staging/<source>/stg_<source>__<entity>s.sql` | `view` | `stg_<source>__<entity>s` — double underscore between source system and entity, plural entity, one subfolder per source system |
| `intermediate` | **Intermediate models** — the first join across sources, regraining, fan-out, pivots, complex logic in readable steps; not exposed downstream | `models/intermediate/int_<entity>__<verb>.sql` | `view`, or `ephemeral` where a step exists only to be read once | `int_` prefix, verb describing what the step does |
| `marts` | **Marts** — business-conformed outputs, subdivided by business domain | `models/marts/<domain>/<entity>.sql` | `table`, or `incremental` where volume justifies it | plain entity nouns: `customers`, `orders` |

### The three things this table settles

**1. `raw` is a source, and dbt never writes to it.** dbt has no raw *layer*. It declares
sources — YAML pointing at tables some other process already loaded — and it creates none of
them. `<slug>_raw` is exactly that landing target, filled from the Cloud Storage landing bucket
by `bql` itself (see [02](02-environment-blueprint.md#the-landing-bucket)). A generated project
declares sources against it and owns nothing in it. **A generated model that writes into `raw`
is a bug**, not a configuration choice: it would put derived data in the audit trail.

**2. Marts are named by entity. No `fct_` / `dim_` prefixes.** The official dbt guide subdivides
marts by business domain (`marts/finance/`, `marts/marketing/`) and names entities in plain
English. The `fct_`/`dim_` convention is community practice, not the standard, and adopting it
would mean every generated project carries a naming scheme the official documentation does not
teach. We follow the official guide.

**3. Medallion terms are labels, never a second folder scheme.** bronze / silver / gold map to
raw / staging+intermediate / marts only loosely — strict "bronze" means raw-as-loaded, whereas
dbt staging already renames and casts. Where a client uses the vocabulary, it is exposed as a
label over the one generated structure. Two parallel folder schemes is how a project stops
being navigable.

### How a model reaches the right dataset

Each layer's target dataset comes from `+schema:` in `dbt_project.yml`, set per folder from the
blueprint's own layer keys:

```yaml
models:
  <project>:
    staging:
      +schema: staging          # resolves to <slug>_staging
      +materialized: view
    intermediate:
      +schema: intermediate     # resolves to <slug>_intermediate
      +materialized: view
    marts:
      +schema: marts            # resolves to <slug>_marts
      +materialized: table
```

> **The one dbt behaviour that will surprise someone.** dbt does not use `+schema` as the
> dataset name — it **concatenates** it onto the target's default schema, via the
> `generate_schema_name` macro. Left alone, `+schema: staging` against a target whose schema is
> `acme` produces `acme_staging`, which is precisely the dataset id the blueprint reserves.
> That is a convenient coincidence and not a design to lean on: the generator sets the target
> schema to the environment slug so the default macro produces the right ids, and pins the
> behaviour with a golden-file test. A generator that emitted bare dataset ids and assumed dbt
> would use them verbatim would write every model into the wrong place.

**The blueprint stays the only source of truth for layer names.** The generator reads
`Blueprint` and `Environment` and derives every path, schema and source name from them. A
custom blueprint that renames or adds a layer produces a correspondingly different project,
with no second list to keep in sync. `serving_layer` — which `bql looker` already reads — is
what tells the generator which folder holds the models a dashboard will connect to.

### What `bql` contributes that a bare dbt project does not

`bql` creates the `marts` dataset (and the other three) as real, labelled, located, access-
controlled BigQuery resources. A dbt project on its own will happily create a dataset
implicitly on first build, unlabelled, inheriting whatever location the target implies, with no
access entries and no place in the plan the client reviewed. The datasets existing *first*, by
plan, is the point.

---

## Driving dbt from Python

The intended mechanism, to be confirmed against current releases by the research task before
the build task commits to it (see [Open questions](#open-questions-for-the-research-task)):

- **`dbtRunner` in-process, not a subprocess.** dbt-core exposes a programmatic entry point.
  `bql` invokes it and inspects the structured result object rather than parsing stdout. dbt
  stays a Python dependency in an optional extra, not a binary the tool has to find on `PATH`,
  version-pin, and redistribute.
- **`dbt-bigquery` is the adapter**, sourced from the `dbt-adapters` monorepo — the standalone
  repository is archived.
- **Apache-2.0 only.** dbt-core and dbt-bigquery are Apache-2.0. The dbt Fusion binary is
  mixed Apache-2.0 / ELv2 / proprietary; `bql` may invoke dbt-core and must never redistribute
  Fusion.
- **dbt lives behind a seam**, exactly as Google access lives behind [`gcp/`](../../src/bqlooker/gcp/).
  A `bqlooker/dbt/` package isolates the import so the domain logic and its tests install and
  run with dbt absent, mirroring the `gcp` extra. A thin `DbtRunner` protocol has a real
  implementation and a **spy** for tests.

> **Do not over-build the seam.** The `gcp` seam needs an in-memory fake because real calls
> need credentials and network. dbt does not: `parse` and `compile` are cheap, offline and need
> no BigQuery, and project *generation* is pure file output testable with golden files and no
> runner at all. Build a fake dbt only if a concrete test actually needs one.

### Keyless auth — no key file, ever

The generated `profiles.yml` uses the same posture D5 already enforces:

| Whose project | `profiles.yml` | Audit trail |
| --- | --- | --- |
| The consultant's own | `method: oauth` — dbt-bigquery reads the ADC established by `gcloud auth application-default login` | Names the human |
| Client-owned | `method: oauth` plus `impersonate_service_account: <sa>@<client-project>.iam.gserviceaccount.com` | Names both the human and the service account, in the client's own logs |

No key file is generated, referenced, or supported. This is not only a preference: org policy
blocks service-account key creation by default for organizations created on or after
2024-05-03, so a key-based workflow simply would not onboard at many clients.

`profiles.yml` is written **into the environment's data directory, not into the repo**, and the
generator refuses to emit a `keyfile:` field at all.

---

## Where dbt executes — unresolved

**This is the open question, and it is a product call rather than a technical one.** The auth
table above quietly assumes dbt runs on a human's machine, on ADC. Two things collide with
that.

**It is a pivot away from the recorded product description.** The transcript — the repo's
source of truth — says *"that transformation will still happen in Python, locally, because it's
faster… and then I'll push tables to BigQuery."* dbt is in-warehouse SQL: the compute moves
from the laptop into BigQuery, and the bill moves with it. That is a different architecture,
not an extension of the recorded one, and [01](01-product-overview.md) still lists
transformation as out of scope for exactly that reason. Adopting dbt should be recorded as a
deliberate change of direction, not arrived at by implication.

**A hosted, scheduled model has no laptop ADC.** In a fully-cloud tier with no client-side
compute, the runner authenticates as its *own* identity — a Cloud Run job's service account, or
workload identity federation — not as a human's ADC. That changes the auth model, the seam, and
what the bootstrap script has to ask a client for.

Three candidates, and the choice decides more than it looks like it does:

| Option | Auth | What it costs | What it buys |
| --- | --- | --- | --- |
| **Consultant's machine** | ADC, human-attributed | Nothing to host; nothing runs when the laptop is closed | Simplest, and matches how stage one already works |
| **Hosted Cloud Run job** | The job's own service account / WIF | A runner to deploy, monitor and pay for, per client | Scheduling, no client compute, works unattended |
| **Dataform in BigQuery** | Dataform's service account, inside BigQuery | Abandons dbt's ecosystem; BigQuery-only | Zero runner to host, same BigQuery compute, Google-native |

**Recommendation, pending a ruling: pick one emitter for v1 and defer the other.** Building both
dbt and Dataform paths doubles the surface before either has been used once. The consultant's
machine is the cheapest starting point and the one that matches stage one; hosted execution is
a second increment with its own spec.

**Also unresolved, and dependent on the above:** the scheduling mechanism, and the enforced
efficiency defaults a client-driven runner needs — `maximum_bytes_billed`, partition and
incremental defaults, and a bytes-per-day ceiling. An unbounded generated query against client
data is a cost incident, and the guardrail belongs in whichever runner is chosen rather than in
a convention nobody enforces.

---

## The two commands

Both follow the repo rule that anything touching real Google Cloud is dry by default and prints
its plan first.

### `bql dbt init <slug>`

Generates a dbt project for a saved environment. Pure local file generation — it touches no
Google Cloud state, so it needs no `--no-dry-run`.

- Reads the saved `Environment` — blueprint, bound project, location, impersonation target.
- Writes `dbt_project.yml`, a keyless `profiles.yml`, the `staging` / `intermediate` / `marts`
  tree, `_<source>__sources.yml`, 1:1 `stg_` stubs, and a `.gitignore`, under the environment's
  data directory or `--output <dir>`.
- Optionally introspects the `raw` dataset to emit real sources and stubs from the tables that
  are actually there.
- `--offline` generates the full structure from the blueprint alone with placeholder sources,
  so the command is exercisable with no credentials — matching every other `bql` command.

### `bql dbt build <slug>`

Runs the generated project through `dbtRunner`.

- **Dry by default:** `parse` + `compile`, so the operator sees the compiled SQL and the DAG
  without writing tables.
- `--no-dry-run` runs `dbt build` — models and tests — for real.
- `--select` / `--exclude` pass through to dbt's node selection.
- Renders the structured result as a Rich table: nodes run, models built per layer, tests
  passed and failed — the same reporting altitude as `bql plan` and `bql apply`.
- Exits non-zero on a failed model or test, so it is usable in a scheduled runner later.

---

## Architecture fit

```
src/bqlooker/
  dbt/                     # NEW — the transformation seam, mirrors gcp/
    __init__.py
    runner.py              #   DbtRunner protocol
    dbt_core.py            #   real implementation           (extra: dbt)
    generator.py           #   Environment -> project files on disk
    templates/             #   Jinja2: dbt_project.yml.j2, profiles.yml.j2,
                           #   sources.yml.j2, stg_model.sql.j2, ...
```

- The generator consumes the existing `Environment` and `Blueprint` models. No new source of
  truth for layer names.
- `dbt` becomes an optional extra in `pyproject.toml`, kept out of the base install so the
  domain logic and its tests keep running with no dbt, no credentials and no network — the same
  rule the `gcp` extra follows.
- The generated internal runbook gains a short "Transformation layer" section pointing at the
  project and the two commands.

## Testability

- **Generation** is pure file output from a fixed `Environment`; asserted with golden files,
  no dbt import required.
- The `DbtRunner` protocol lets tests inject a spy. `parse` and `compile` need no BigQuery, so
  the dry path is coverable in CI with no network.
- A **real** end-to-end `dbt build` against a live Wolfpack project is an acceptance check run
  by hand, not part of the credential-free gate.

## Open questions for the research task

1. The current `dbtRunner` import path and result shape on the version we would pin.
2. Whether `dbt-bigquery`'s `impersonate_service_account` composes with ADC source credentials
   with no key file, and whether it needs a `project` / `execution_project` split.
3. What the dry path can actually be — `parse`, `compile`, `--empty` — and which of those touch
   BigQuery.
4. The dbt-core / dbt-bigquery version floor that stays Apache-2.0.
5. Whether `dbt-core` installs as an optional extra without dragging conflicting pins into the
   base install.
6. Whether to emit a **Dataform** project as a second target for BigQuery-only clients — the
   research flags it as structurally identical and cheaper than Composer. Deferred; see the
   recommendation to pick one emitter for v1.

---

## Related

- [01-product-overview.md](01-product-overview.md) — D13 (dbt's names, not its toolchain) and
  the open decision this spec would close.
- [02-environment-blueprint.md](02-environment-blueprint.md) — the layer definitions this
  mapping binds to, and the landing bucket that fills `raw`.
- [03-internal-wizard.md](03-internal-wizard.md) — the command surface these two commands join.
- [`prior-art-landscape.md`](../research/prior-art-landscape.md) — the adopt-dbt verdict and
  the licensing survey behind it.
