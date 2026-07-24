# Spec 05 — dbt project generation, driven from Python

**Status: planned (design).** Nothing in this document is built yet; it specifies the dbt
workstream tracked as tasks 8–12 on the [BQ-Looker Workflow R&D + Spec] project. Sibling
specs referenced here — `01` product overview, `02` environment blueprint, `03` internal
wizard, `04` client onboarding — define the surfaces this one extends.

> **Depends on an open decision — do not treat this as settled.** [`01`](01-product-overview.md)
> ("Two decisions that remain open") and [`02`](02-environment-blueprint.md) ("The open
> question") deliberately do **not** decide (a) whether `bql` emits a transformation project at
> all, or (b) the layer vocabulary. This spec assumes both resolve toward *"yes, generate a
> dbt project."* If they don't, it doesn't apply. The mapping and command surface below are the
> **recommended** shape pending Ry's ruling on the Notion open-questions task (7) — not a
> committed design. A second, newer question this spec raises — **where dbt executes** in a
> cloud-hosted, no-local-compute model — is called out under "Execution" below and is also
> unresolved.

## Why this exists

The [prior-art landscape](../research/prior-art-landscape.md) reaches an unambiguous verdict
on the transformation layer: **adopt dbt's layering convention outright and generate a real
dbt project — do not invent a bespoke scheme.** A hand-rolled layering forfeits dbt's tests,
docs, lineage, packages and hiring pool for nothing, and the four-layer blueprint `bql`
already provisions (`raw → staging → clean → analysis`) *is* the dbt convention wearing
Wolfpack names.

Today `bql` creates the four **datasets** and stops. The datasets are empty containers; the
SQL that moves data from `raw` to `analysis` is still written by hand in the console. This
workstream closes that gap: `bql` generates a correctly-structured dbt project bound to the
environment it just provisioned, and can run it — all from Python, with no service-account
keys and no separate toolchain the consultant has to install and wire up by hand.

The guiding constraint, from [`python-bigquery-capabilities.md`](../research/python-bigquery-capabilities.md):
**everything inside a BigQuery project is scriptable from Python**, and dbt-core ships a
first-class Python entry point (`dbtRunner`), so the whole transformation layer can be driven
in-process rather than by shelling out to a `dbt` binary the tool would have to locate,
version-pin, and redistribute.

## Layer mapping — the one decision this settles (task 9)

`bql`'s blueprint layers map 1:1 onto dbt's [canonical structure](https://docs.getdbt.com/best-practices/how-we-structure/1-guide-overview).
This table is the contract between the two vocabularies:

| Blueprint layer | dbt concept | dbt path | Materialization | Naming |
|---|---|---|---|---|
| `raw` | Sources (declarations only, **not a model layer**) | `models/staging/<source>/_<source>__sources.yml` | — (the landed tables) | source `name` = the `raw` dataset |
| `staging` | Staging models — 1:1 with each raw table; rename/cast/light compute, **no joins** | `models/staging/<source>/stg_<source>__<entity>.sql` | `view` | `stg_<source>__<entity>s` |
| `clean` | Intermediate models — regrain, pivot, isolate complex logic; not exposed downstream | `models/intermediate/int_<entity>__<verb>.sql` | `view` (or `ephemeral`) | `int_` prefix |
| `analysis` | Marts — business-conformed outputs Looker Studio reads | `models/marts/<entity>.sql` | `table` (or `incremental`) | plain entity nouns (`customers`, `orders`) |

Two corrections lifted from the research so they don't get re-litigated in code review:

- The official guide names marts **by entity and does not mandate `fct_`/`dim_` prefixes** —
  that is community convention. We follow the official guide.
- Medallion terms (bronze/silver/gold) map only *loosely* and are exposed as **labels over
  the one generated structure**, never as a second folder scheme.

Each generated dbt model's target dataset (its `schema`) is set per-layer via
`dbt_project.yml` `+schema:` config so that `staging` models land in the `<slug>_staging`
dataset, `clean` in `<slug>_clean`, and `analysis` in `<slug>_analysis` — reusing the exact
dataset names the blueprint already reserved. `raw` is a *source*, never written by dbt.

> **The `clean` ↔ `intermediate` fit is the soft spot, and [`02`](02-environment-blueprint.md)
> already flags it.** Spec 02 describes `clean` as *"the conformed business model… everything
> downstream reads from here"* — which is dbt **marts** semantics — while dbt `intermediate`
> is explicitly *"not exposed in the production schema."* dbt has only three model layers
> (staging/intermediate/marts) for `bql`'s two middle-plus-serving layers, so the four→dbt map
> is not clean either way: `clean→intermediate, analysis→marts` (this table) makes `clean` an
> exposed intermediate; the alternative `clean→marts, analysis→(BI/serving subfolder or metrics)`
> keeps semantics but leaves `analysis` without a native dbt home. **This is part of the open
> ruling (task 9), not a settled mapping — and it decides whether the dataset ids change.**

## Driving dbt from Python (task 8 — to verify, then build on)

The intended mechanism, to be confirmed by the research task before the build task commits to
it:

- **`dbtRunner` in-process, not a subprocess.** dbt-core exposes a programmatic entry point
  (`from dbt.cli.main import dbtRunner, dbtRunnerResult`). `bql` invokes
  `dbtRunner().invoke(["build", "--project-dir", ..., "--profiles-dir", ...])` and inspects
  the structured `dbtRunnerResult` rather than parsing stdout. This keeps dbt a Python
  dependency in an optional extra, not a binary the tool has to find on `PATH`.
- **The `dbt-bigquery` adapter is Apache-2.0** and now lives in the `dbt-adapters`
  monorepo. It is the BigQuery target.
- **`dbt` stays behind a seam**, exactly like Google access lives behind `gcp/`. A new
  `bqlooker/dbt/` package isolates the import so the domain logic and its tests install and
  run without dbt present, mirroring the existing `gcp` extra pattern. A thin protocol
  (`DbtRunner`) has a real implementation wrapping `dbtRunner` and a **no-op/spy** one for
  tests (assert what would be invoked without running dbt).
  > **Don't over-build the seam.** Unlike Google calls — which need credentials + network and
  > *must* have an in-memory fake — dbt `parse`/`compile` is cheap, offline, and needs no
  > BigQuery. Project *generation* is pure file output, tested with golden files, no runner at
  > all. So a full "in-memory dbt that fakes compilation" is likely YAGNI: the dry path can run
  > the *real* `dbt parse`, and tests can use a spy. Build the fake only if a concrete test
  > actually needs it.

### Keyless auth — no `profiles.yml` secret ever touches disk with a key

The generated `profiles.yml` uses **the same keyless posture the rest of `bql` already
enforces** (see spec 04 and the auth section of the capabilities research):

- **Consultant's own project:** `method: oauth` — dbt-bigquery reads Application Default
  Credentials, the same ADC the consultant set up with `gcloud auth application-default
  login`. Audit logs name the human.
- **Client-owned project:** `method: oauth` plus `impersonate_service_account:
  <sa>@<client-project>.iam.gserviceaccount.com`. dbt-bigquery impersonates the
  client-created service account the consultant holds `roles/iam.serviceAccountTokenCreator`
  on. No key file is generated, referenced, or supported — consistent with the repo safety
  rule and with client orgs that enforce `iam.disableServiceAccountKeyCreation`.

`profiles.yml` is written **into the environment's data directory, not the repo**, and the
generator refuses to emit any `keyfile:` field.

### Execution & scheduling — unresolved (needs a ruling)

The auth posture above quietly assumes dbt runs **on a human's machine** (ADC from
`gcloud auth application-default login`). That collides with two things:

- **The recorded product direction.** [`01`](01-product-overview.md) (v1 scope) and
  [`02`](02-environment-blueprint.md) quote the transcript: *"that transformation will still
  happen in Python, locally, because it's faster… and then I'll push tables to BigQuery."*
  dbt is **in-warehouse SQL (ELT)**, which is a different architecture from local-Python-then-load.
  Adopting dbt is therefore a **pivot away from the recorded first workflow**, not an extension
  of it — and the transcript is the repo's source of truth. Ry should confirm the pivot
  explicitly.
- **The "fully cloud, no client local compute" direction** Ry raised. In a hosted, scheduled
  model there is no laptop ADC: the runner (Cloud Run job, or Dataform executing inside
  BigQuery) authenticates as its **own** service account / WIF, not a human's. Spec 05 does not
  yet describe hosted execution, scheduling, or the cost guardrails (`maximum_bytes_billed`,
  partition/incremental defaults, bytes/day quota) that a client-driven scheduled runner needs.

**Open until ruled:** (1) does dbt run on the consultant's machine, on a hosted Cloud Run job,
or is **Dataform-in-BigQuery** the better fit for the no-local-compute tier (same BQ compute,
zero runner to host)? (2) what is the scheduling mechanism and the enforced efficiency
defaults? These decide the auth model, the seam, and whether this stays "one transform emitter"
(recommended: **pick one for v1** — dbt *or* Dataform — and defer the other; do not build both).

## New commands

Two commands, both following the CLAUDE.md rule that anything touching real Google Cloud is
dry by default and prints its plan first.

### `bql dbt init <slug>`

Generates a dbt project for a saved environment. Pure local file generation — touches no
Google Cloud state, so it needs no `--no-dry-run`.

- Reads the saved `Environment` (blueprint + bound project + location).
- Optionally introspects the `raw` dataset's tables (when not `--offline`) to emit `sources`
  YAML and 1:1 `stg_` model stubs — the gap first-party tooling leaves open (`dbt init`
  scaffolds none of this; `dbt-codegen` only prints to stdout).
- Writes `dbt_project.yml`, `profiles.yml`, the `staging/intermediate/marts` folder tree,
  `_sources.yml`, staging stubs, and a `.gitignore` under the environment's data directory
  (or `--output <dir>`).
- `--offline` generates the full structure from the blueprint alone, with placeholder
  sources — so the command is exercisable with no credentials, matching every other `bql`
  command.

### `bql dbt build <slug>`

Runs the generated project against BigQuery via `dbtRunner`.

- **Dry by default:** with no flag it runs `dbt parse` + `dbt compile` (and, once available,
  `--empty` build) so the operator sees the compiled SQL and DAG without writing tables.
- `--no-dry-run` runs `dbt build` (models + tests) for real, writing into the
  `staging`/`clean`/`analysis` datasets.
- `--select` / `--exclude` pass through to dbt's node selection.
- Renders the `dbtRunnerResult` as a Rich table: nodes run, models built per layer, test
  pass/fail — the same reporting altitude as `bql plan`/`bql apply`.

## Architecture fit

```
src/bqlooker/
  dbt/                     # NEW — the transformation seam, mirrors gcp/
    __init__.py
    runner.py              #   DbtRunner protocol
    dbt_core.py            #   real impl wrapping dbt.cli.main.dbtRunner  (extra: dbt)
    memory.py              #   parse/compile-only impl for tests + --offline
    generator.py           #   Environment -> dbt project files on disk
    templates/             #   Jinja2: dbt_project.yml.j2, profiles.yml.j2,
                           #   sources.yml.j2, stg_model.sql.j2, ...
```

- The generator consumes the existing `Environment` and `Blueprint` models — no new source
  of truth for layer names; the blueprint stays authoritative.
- `dbt` is a new **optional extra** in `pyproject.toml`
  (`dbt = ["dbt-core>=1.8", "dbt-bigquery>=1.8"]`), kept out of the base install so the
  domain logic and its tests keep running with no dbt, no credentials, and no network — the
  same rule the `gcp` extra follows today.
- Generated documents (spec 04's `internal-runbook.md`) gain a short "Transformation layer"
  section pointing at the generated dbt project and the two commands.

## Testability

- Project **generation** is pure file output from a fixed `Environment`; asserted with
  golden files, no dbt import required.
- The `DbtRunner` **protocol** lets tests inject the in-memory runner; `dbt parse`/`compile`
  are invokable without BigQuery, so the parse-only path is covered in CI with no network.
- A **real** end-to-end `dbt build` against a live Wolfpack BigQuery project is the QA task
  (12), run by hand like the existing acceptance checks — not in the credential-free CI gate.

## Open questions to close in the research task (8)

1. Exact current `dbtRunner` import path and `dbtRunnerResult` shape on the pinned dbt-core.
2. Whether `dbt-bigquery`'s `impersonate_service_account` works transparently with ADC source
   credentials (expected yes) and whether it needs `dataproject`/`execution_project` split.
3. Minimum viable `dbt --empty`/`--dry-run` support on the pinned version for the dry path.
4. dbt-core / dbt-bigquery version floor that stays Apache-2.0 (avoid the Fusion binary's
   mixed licensing — invoke dbt-core, never redistribute the Fusion binary).
5. Whether to also emit a **Dataform** project as a second target for BigQuery-only clients
   with no Python appetite (research flags it as structurally identical and cheaper than
   Composer) — deferred, not v1.

## Task map

| Task (Notion) | This spec |
|---|---|
| 8. Research: driving dbt-core from Python | "Driving dbt from Python" + open questions |
| 9. Spec: layer mapping | "Layer mapping" table |
| 10. Build: `bql dbt init` | "`bql dbt init`" + "Architecture fit" |
| 11. Build: `bql dbt build` | "`bql dbt build`" |
| 12. QA: end-to-end dbt run | "Testability" (real-run paragraph) |

[BQ-Looker Workflow R&D + Spec]: https://app.notion.com/p/3a4c70e5c7b4801a8c97e1f70124a218
