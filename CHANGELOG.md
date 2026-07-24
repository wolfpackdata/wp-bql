# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this
project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **dbt project generation — design.** Specification for generating and running a real dbt
  project from the four-layer blueprint, driven in-process from Python (dbt-core's
  `dbtRunner`, keyless auth via ADC / service-account impersonation, no key files). Maps
  `raw → staging → clean → analysis` onto dbt's `sources → staging → intermediate → marts`
  and adds two planned commands, `bql dbt init` and `bql dbt build`. See
  [docs/spec/05-dbt-project-generation.md](docs/spec/05-dbt-project-generation.md). No code
  yet — this is the plan.
- **Natural-language query layer — exploratory design.** Future spec for a client-facing
  assistant (a skill + a scoped, read-only BigQuery MCP tool) that answers plain-English
  questions against the curated `analysis` layer, with the semantic catalog generated from
  the dbt project and a per-client cost/read-only/isolation contract. See
  [docs/spec/06-nl-query-layer.md](docs/spec/06-nl-query-layer.md). Exploratory — stage three.

## [0.1.0] — 2026-07-21

Initial scaffold. Stage one — provisioning environments in your own Google Cloud projects —
works end to end. Stage two, the client-facing onboarding and authorization flow, is specced
but not built.

### Added

- **Environment blueprints** — a declarative YAML description of what an analytics
  environment is (dataset layers, retention, labels, access), validated on load. The
  built-in `standard` blueprint defines the raw → staging → clean → analysis layering.
- **Environments** — a blueprint bound to a real Google Cloud project, saved as JSON under
  the data directory so a later run reproduces exactly what was provisioned.
- **Plan and apply** — reconciliation that diffs desired against observed state and prints
  the full plan before changing anything. Dry run by default; additive only, so it never
  deletes a dataset or removes an access entry it did not create.
- **Pre-flight checks** — IAM permissions, dataset naming, label validity, and dataset
  location conflicts, all verified before any mutation.
- **Document generation** — a plain-language client authorization guide and an internal
  runbook, rendered per environment from editable Jinja2 templates.
- **Looker Studio linking** — pre-filled data-source and Linking API URLs. Looker Studio has
  no report-creation API, so getting the operator to a pre-filled screen in one click is the
  real ceiling here.
- **`bql` CLI** — `blueprints`, `new`, `list`, `doctor`, `plan`, `apply`, `docs`, `looker`,
  `version`. Every command that reads or writes BigQuery accepts `--offline`, which swaps in
  an in-memory backend so the tool can be run with no Google credentials at all.
- **Test instance** — all mutable state resolves through one overridable data directory
  (`BQL_DATA_DIR`), with launchers for Windows and POSIX that isolate a factory-fresh
  instance from real state, plus a guarded reset.
- **Research** — capability review of Python against Google Cloud, and a buy-vs-build
  landscape review, both cited, in `docs/research/`.
- **Specification** — product overview, environment blueprint standard, the internal wizard,
  and the stage-two client onboarding design, in `docs/spec/`.

[Unreleased]: https://github.com/wolfpackdata/wp-bql/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/wolfpackdata/wp-bql/releases/tag/v0.1.0
