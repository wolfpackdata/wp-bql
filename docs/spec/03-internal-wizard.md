# Stage One — The Internal Wizard (as built)

## In one paragraph

Stage one is the path the consultant walks in their own Google Cloud projects, and it is
built and working today. `bql new` collects the handful of facts the tool cannot deduce and
saves an environment as JSON; `bql doctor` front-loads the failures that are cheap to detect;
`bql plan` renders exactly what would change and why; `bql apply` reconciles the project with
the blueprint, dry by default, and regenerates two documents — one for the client, one
internal; `bql looker` prints a pre-filled Looker Studio connection URL, which is the most
automation Looker Studio's API surface allows. Everything that talks to Google sits behind one
gateway protocol, so the whole flow can be demonstrated with `--offline` on a machine with no
credentials at all, and the entire test suite runs with no network. This document describes
what exists; the gaps are listed at the end and are stated as gaps.

---

## The flow

```
bql blueprints        see what shapes are available
      ↓
bql new               wizard → environment saved as JSON (no cloud calls at all)
      ↓
bql doctor <slug>     names, labels, grants, permissions, location collisions
      ↓
bql plan <slug>       the diff, in plain English, with reasons per dataset
      ↓
bql apply <slug> --no-dry-run
      ↓               datasets created/updated, both documents regenerated
bql looker <slug>     the pre-filled Looker Studio URL
```

Each step is independently re-runnable. `new` performs no Google Cloud calls whatsoever —
collecting configuration and mutating a cloud project are separate concerns, which is what
makes the wizard testable and re-runnable without consequence.

---

## The command surface

Read from [`cli.py`](../../src/bqlooker/cli.py). Two options recur:
`--offline` swaps the real BigQuery gateway for the in-memory one, and `--data-dir` overrides
the data directory for that command only.

| Command | Arguments | Options | What it does |
| --- | --- | --- | --- |
| `bql version` | — | — | Prints the installed version. |
| `bql blueprints` | — | — | Table of built-in blueprints: name, layer chain, description. |
| `bql new` | — | `--data-dir`, `--blueprint <name-or-path>` (default `standard`) | Runs the wizard, saves the environment, prints the next commands. |
| `bql list` | — | `--data-dir` | Table of saved environments: slug, project, location, blueprint, client. |
| `bql doctor` | `<slug>` | `--offline`, `--data-dir` | Runs every pre-flight check and prints a per-check table. Exits 2 if any check fails. |
| `bql plan` | `<slug>` | `--offline`, `--data-dir` | Builds and prints the plan. Writes nothing. |
| `bql apply` | `<slug>` | `--dry-run` / `--no-dry-run` (default `--dry-run`), `--skip-preflight`, `--offline`, `--data-dir` | Pre-flight, then plan, then — only with `--no-dry-run` — reconcile and regenerate documents. Exits 2 if pre-flight fails and `--skip-preflight` was not passed. |
| `bql docs` | `<slug>` | `--data-dir` | Regenerates both documents from the saved environment. No cloud calls, so no `--offline` option exists. |
| `bql dbt init` | `<slug>` | `--output`, `--offline`, `--data-dir` | Generates a dbt project bound to this environment. Pure local file generation, so there is no `--no-dry-run`. |
| `bql dbt build` | `<slug>` | `--select`, `--exclude`, `--project-dir`, `--dry-run` / `--no-dry-run` (default `--dry-run`), `--offline`, `--data-dir` | Runs the generated dbt project. `--offline` parses only; the default parses and compiles, writing nothing; `--no-dry-run` builds models and tests. Exits 2 on a failed model or test. |
| `bql collect` | `<slug>` | `--source`, `--dry-run` / `--no-dry-run` (default `--dry-run`), `--data-dir` | Collects matching files from the client's own FTP/SFTP server into the landing bucket. No `--offline`: every part of it is a conversation with someone else's server. |
| `bql load` | `<slug> <object-path>` | `--table`, `--format`, `--dry-run` / `--no-dry-run` (default `--dry-run`), `--offline`, `--data-dir` | Loads one object from the landing bucket into the raw dataset, labelling the table with its source object and writing a row into `bql_load_manifest`. Append-only — there is no truncate. |
| `bql upload-url` | `<slug> <filename>` | `--source`, `--expires-minutes`, `--offline`, `--data-dir` | Issues a V4 signed upload URL for one file into the landing bucket. Signing is keyless, via IAM `signBlob`; a downloaded key is refused rather than used. |
| `bql looker` | `<slug>` | `--data-dir` | Prints the Looker Studio connection URL for the blueprint's serving layer. No cloud calls. |

`main()` catches `BqlError` and prints a clean one-line message rather than a traceback,
exiting with the error's own code: 1 for configuration, blueprint and naming errors, 2 for
pre-flight failures, 3 when the optional Google client libraries are not installed.

---

## The wizard

[`wizard.py`](../../src/bqlooker/wizard.py) asks six things and derives the rest.

1. **Environment name** — free text, required, re-prompted until non-empty.
2. **Slug** — defaulted by slugifying the name, validated, and re-prompted if an environment
   with that slug already exists. It prefixes every dataset id.
3. **Google Cloud project id** — defaulted from `BQL_DEFAULT_PROJECT` if set. The prompt says
   "the id, not the display name," because that is the recurring confusion.
4. **BigQuery location** — chosen from `US`, `EU`, `us-central1`, `us-east4`, `europe-west2`,
   `australia-southeast1`, defaulted from `BQL_DEFAULT_LOCATION` or the blueprint. The prompt
   is labelled immutable, because it is.
5. **Is this for a client?** — if yes, the client name is collected and becomes a dataset label.
6. **Consultant Google account** — optional; blank skips the derived grant.

The consultant's dataset role is then derived rather than asked outright: **client work starts
read-only**. `consultant_role` defaults to `READER` when the environment is client work and
`WRITER` when it is internal, and the wizard only offers to widen it to `WRITER` on client work
as an explicit extra question that defaults to no. Widening access on someone else's data
should be a deliberate answer, not the path of least resistance.

Before returning, the wizard prints a preview table of every dataset the environment will
produce — id, layer, expiration, purpose — so the operator sees the consequence of their
answers before anything is saved.

---

## Environment configs on disk

[`environment.py`](../../src/bqlooker/environment.py) writes one JSON file per environment to
`<data-dir>/environments/<slug>.json`, sorted and indented so it diffs cleanly. It records the
slug, display name, project id, location, blueprint name and source, client name, consultant
email and role, any extra grants, a `created_at` timestamp stamped once on first save, and a
`schema_version`.

This file is the reason a later `plan` reproduces the first `apply` rather than depending on
the operator recalling which flags they used — and it is what pins the immutable location.
Loading validates against the model, so a corrupt or hand-edited file reports its own path and
the validation error rather than failing obscurely later.

Resolving an environment against its blueprint produces the desired `DatasetSpec` list: dataset
id, friendly name, description, location, merged labels, retention in both days and
milliseconds, and the merged, deduplicated access grants. Grants come from three sources —
blueprint-wide, layer-specific, and the grant derived from `consultant_email` — and are
deduplicated by (role, kind, member).

**What the tool grants, precisely.** Access entries are written at the **dataset** level using
BigQuery's native ACL model (`READER` / `WRITER` / `OWNER` entries against a `userByEmail`,
`groupByEmail`, `domain`, `specialGroup` or `iamMember`). The tool does not touch
project-level IAM at all. The project-level roles a consultant needs — notably
`roles/bigquery.jobUser`, without which no query can run regardless of data access — are named
in the generated client document for a human to grant in the console. That split is
intentional for stage one, and closing it is stage-two work.

---

## Pre-flight checks

[`preflight.py`](../../src/bqlooker/preflight.py) runs five checks, each returning `ok`, `warn`
or `fail`. A `warn` never blocks; a `fail` exits `doctor` with code 2 and blocks `apply` unless
`--skip-preflight` is passed.

| Check | What it does | Failure mode |
| --- | --- | --- |
| dataset names | Validates every resolved dataset id against BigQuery's rules | `fail` |
| labels | Validates every label key and value | `fail` |
| access grants | Counts grants across all layers | `warn` when zero — only the dataset creator would be able to read them |
| iam permissions | `testIamPermissions` on the project for `bigquery.datasets.create`, `.get` and `.update` | `fail`, naming every missing permission at once; `warn` if the probe itself could not run |
| dataset locations | Compares each existing dataset's location against the blueprint's | `fail` — locations are immutable |

The permission set is checked as a set rather than one at a time so the operator sees every
missing permission in one run instead of discovering them across three failed runs. The probe
is `testIamPermissions` on the project via Cloud Resource Manager, which answers "can *I* do
this" without needing permission to read the policy — the approach the capability research
recommends ([`python-bigquery-capabilities.md` §6](../research/python-bigquery-capabilities.md)).

---

## Plan and apply

[`plan.py`](../../src/bqlooker/plan.py) compares each desired dataset against the observed one
and emits exactly one action per dataset: `create-dataset`, `update-dataset`, or `no-change`.
Each change carries human-readable reasons — a friendly name changing, a description
differing, specific labels to set, a retention change, a count of access entries to add — and
those reasons are what the CLI prints. The plan also carries warnings, which are for things
that are true but not fixable by applying.

`apply_plan` executes the actions and returns one log line per step. It defaults to
`dry_run=True` at the function level as well as the CLI level, because writing to a client's
Google Cloud project is the kind of thing that should require saying so out loud. On a real
apply, the CLI prints the target project in red with the change count, echoes each completed
step, and then regenerates both documents.

The merge that produces the state to write is the heart of the safety model. Labels are merged
observed-then-desired, so labels the tool did not set survive. Access entries are appended
only if not already present, so entries the tool did not add survive — including the OWNER
entry BigQuery seeds on every new dataset for its creator, which if clobbered would lock the
operator out of the dataset they just made. Location is taken from the observed dataset when
one exists, never overwritten.

---

## Safety invariants, and the tests that pin them

Each of these is a property the code enforces, not a convention it hopes for.

| Invariant | Enforced in | Pinned by |
| --- | --- | --- |
| A dry run writes nothing, and every log line says so | `apply_plan` in [`plan.py`](../../src/bqlooker/plan.py) | `test_dry_run_changes_nothing` — [`tests/test_plan.py`](../../tests/test_plan.py) |
| Applying twice is not a second change | `build_plan` / `_differences` | `test_apply_is_idempotent` — [`tests/test_plan.py`](../../tests/test_plan.py) |
| The tool never deletes a dataset the blueprint does not mention | `build_plan` iterates desired specs only; there is no delete action | `test_plan_never_deletes_a_dataset_the_blueprint_does_not_mention` — [`tests/test_plan.py`](../../tests/test_plan.py) |
| Access entries the tool did not create are preserved | `_merge_onto_observed` | `test_apply_preserves_access_entries_it_did_not_create` — [`tests/test_plan.py`](../../tests/test_plan.py) |
| Labels the tool did not create are preserved | `_merge_onto_observed` | `test_apply_preserves_labels_it_did_not_create` — [`tests/test_plan.py`](../../tests/test_plan.py) |
| A location mismatch warns instead of planning an update that would certainly fail | `build_plan` | `test_a_location_mismatch_warns_instead_of_planning_an_impossible_update` — [`tests/test_plan.py`](../../tests/test_plan.py); `test_a_location_collision_fails_preflight` — [`tests/test_preflight.py`](../../tests/test_preflight.py) |
| Every missing permission is reported at once, not one per failed run | `_check_permissions` in [`preflight.py`](../../src/bqlooker/preflight.py) | `test_missing_permissions_fail_and_name_every_missing_one` — [`tests/test_preflight.py`](../../tests/test_preflight.py) |
| An unverifiable permission probe warns rather than blocking | `_check_permissions` | `test_an_unverifiable_permission_check_warns_rather_than_blocking` — [`tests/test_preflight.py`](../../tests/test_preflight.py) |
| An environment with no grants warns rather than failing | `_check_grants_have_members` | `test_an_environment_with_no_grants_warns_rather_than_failing` — [`tests/test_preflight.py`](../../tests/test_preflight.py) |
| Identifiers BigQuery would reject never reach an API call | [`naming.py`](../../src/bqlooker/naming.py), called from the model validators and pre-flight | `test_validate_dataset_id_rejects_characters_bigquery_forbids`, `test_validate_labels_rejects_an_uppercase_value` — [`tests/test_naming.py`](../../tests/test_naming.py); `test_an_invalid_slug_is_rejected_at_construction` — [`tests/test_environment.py`](../../tests/test_environment.py) |
| A blueprint typo fails loudly instead of being silently ignored | `extra="forbid"` on every model in [`blueprint.py`](../../src/bqlooker/blueprint.py) | `test_unknown_fields_are_rejected_rather_than_silently_ignored` — [`tests/test_blueprint.py`](../../tests/test_blueprint.py) |
| The shipped blueprint carries no live email address | [`standard.yaml`](../../src/bqlooker/templates/blueprints/standard.yaml) | `test_standard_blueprint_ships_with_no_hardcoded_grants` — [`tests/test_blueprint.py`](../../tests/test_blueprint.py) |
| The client document contains no internal references | [`client-authorization.md.j2`](../../src/bqlooker/templates/docs/client-authorization.md.j2) | `test_the_client_document_carries_no_wolfpack_internals` — [`tests/test_docgen.py`](../../tests/test_docgen.py) |
| An unfilled placeholder fails the render rather than shipping a blank to a client | `StrictUndefined` in [`docgen.py`](../../src/bqlooker/docgen.py) | `test_a_missing_consultant_email_is_visible_rather_than_blank` — [`tests/test_docgen.py`](../../tests/test_docgen.py) |
| The client document always explains revocation and the permanence of location | The template | `test_the_client_document_explains_how_to_revoke_access`, `test_the_client_document_warns_that_location_is_permanent` — [`tests/test_docgen.py`](../../tests/test_docgen.py) |
| `BQL_DATA_DIR` set but empty is an error, not a silent fallback to real state | `resolve_data_dir` in [`config.py`](../../src/bqlooker/config.py) | `test_an_empty_environment_variable_is_an_error_not_a_silent_default` — [`tests/test_config.py`](../../tests/test_config.py) |
| Resolving the data directory creates nothing on disk | `resolve_data_dir` | `test_resolving_does_not_create_anything` — [`tests/test_config.py`](../../tests/test_config.py) |
| `created_at` is stamped once and never overwritten | `Environment.save` | `test_save_stamps_created_at_once` — [`tests/test_environment.py`](../../tests/test_environment.py) |

The in-memory gateway ([`gcp/memory.py`](../../src/bqlooker/gcp/memory.py)) deliberately
enforces the same invariants the real API does — notably rejecting a location change on update
— so a plan that succeeds against it is not obviously wrong against the real thing.

---

## Generated documentation

`bql apply --no-dry-run` and `bql docs` both write two files to
`<data-dir>/generated-docs/<slug>/`. Both render from Jinja2 templates so the wording can be
edited without touching code, and both render from the same resolved environment that drives
provisioning, so neither can describe an environment that does not exist.

**`client-authorization.md`** — the artifact that turns "grant me access to your cloud
account" from an alarming request into a reviewable one. It opens by stating that the data
stays in an account the client owns, lists the datasets and what each holds, walks through
enabling the BigQuery API and confirming billing, names the consultant's Google account, and
tabulates the roles to grant with the honest reason for each:

| Role | Why the document says it is needed |
| --- | --- |
| `roles/bigquery.dataEditor` | Create and load the datasets and tables, and update them as the analysis develops. |
| `roles/bigquery.jobUser` | Run queries and load jobs. Without this, no query can be executed at all — including read-only ones. |
| `roles/bigquery.metadataViewer` | List datasets and tables and read their schemas, so the tooling can see what already exists before it changes anything. |

It then states plainly what those roles do **not** allow — no other Cloud service, no Gmail or
Drive, no billing changes, no ability to add people or grant themselves more — offers a
read-only alternative, and closes with step-by-step revocation instructions and four questions
worth asking the consultant. It carries no internal references.

**`internal-runbook.md`** — the Wolfpack-side record: environment slug, project, location,
blueprint version, client, consultant account, created timestamp; per-layer purpose, retention,
labels and grants; the working conventions (never edit the landing dataset by hand,
transformation happens in local Python then loads, Looker Studio connects to the serving layer
only); the routine commands; a troubleshooting table; and an open-items checklist. The landing
and serving datasets are resolved from the blueprint rather than assembled by appending a
suffix to the slug, so a runbook never names a dataset a custom blueprint does not create.

---

## The Looker Studio handoff

There is no API for creating a Looker Studio report — confirmed independently by both research
documents. The Looker Studio API supports asset search and permissions only, and the Linking
API is a URL format rather than a REST interface that requires a signed-in human in a browser.
The tool's job is therefore to get the operator to a pre-filled screen in one click, not to
pretend it can create dashboards unattended, and the CLI says so on screen.

`bql looker <slug>` resolves whichever layer the blueprint's `serving_layer` names — `marts`
in the shipped `standard` blueprint — and prints a
`https://lookerstudio.google.com/datasources/create` URL pre-filled with the BigQuery
connector, the project, the dataset, a `YOUR_TABLE` placeholder and the billing project. If the
blueprint names no serving layer, it lists the available layers and declines to guess.

The layer is named in the blueprint rather than assumed by the code. Resolving it by testing
for a hardcoded key meant that renaming a layer — the documented customisation seam — silently
broke the one command that depends on layer identity; a `serving_layer` that matches no layer
now fails at blueprint load, not at use.

[`looker.py`](../../src/bqlooker/looker.py) also implements `build_report_url`, which
constructs a full Linking API URL cloning a template report with its BigQuery data sources
rebound — `c.reportId`, `r.reportName`, and a `ds.<alias>.*` set per binding. It is tested
([`tests/test_looker.py`](../../tests/test_looker.py)) but **is not wired to any CLI command**,
because no template report has been curated yet. That is listed as a gap below.

One caveat carried forward from the research and not yet resolved in code: the official Linking
API documentation still shows the legacy `datastudio.google.com/reporting/create` host, while
`lookerstudio.google.com` is the current product hostname. The implementation uses
`lookerstudio.google.com`. Both forms should be tested against a real report before generated
URLs are sent to a client.

---

## The test instance

All mutable state lives under one directory, resolved in this order: an explicit `--data-dir`
argument, then `BQL_DATA_DIR`, then the platform default from `platformdirs`. The directory
tree — `environments/`, `generated-docs/`, `logs/` — is created only by commands that intend
to write, so a read-only command never leaves a stray directory on a machine that has never
provisioned anything.

[`scripts/run-test-instance.ps1`](../../scripts/run-test-instance.ps1) and
[`scripts/run-test-instance.sh`](../../scripts/run-test-instance.sh) set `BQL_DATA_DIR` to
`<repo>/.bql-test` **for that process only** — deliberately not a user- or machine-scoped
variable, which would redirect the real instance too — and invoke `python -m bqlooker.cli` with
whatever arguments follow. `--reset` / `-Reset` deletes the test data directory and nothing
else, and the script refuses to run at all unless the directory's leaf name is exactly
`.bql-test`, so a mistyped override cannot recursively delete real state.

The CLI prints a yellow `TEST INSTANCE` banner with the data directory whenever it is running
against an overridden directory, because a test instance and the real one are otherwise
indistinguishable on screen.

**The isolation covers this tool's own state, not Google's.** If a test environment names a
real project and `apply --no-dry-run` runs, real datasets are created in that real project.
`--offline`, or a throwaway project, is what makes a run genuinely consequence-free. Both the
README and the launcher's own help say this.

---

## Not yet built — stage-one gaps

These are gaps in stage one, distinct from stage two entirely. None of them is implemented; all
are stated in the future tense.

**Provisioning surface.**

- The tool creates datasets only. It will not create tables, views, routines or scheduled
  queries, and there is no seam in the blueprint for declaring them.
- It writes dataset-level ACL entries only, and never touches project-level IAM. The
  project-level roles the client document asks for are granted by a human in the console. A
  future version could set them where the operator holds `resourcemanager.projects.setIamPolicy`.
- Nothing emits a dbt or Dataform project, and nothing emits OpenTofu HCL as an export artifact
  — both recommended in [`prior-art-landscape.md`](../research/prior-art-landscape.md).
- Nothing generates ingestion scaffolding (`dlt` pipelines, Data Transfer Service configs, the
  GA4 export toggle). The recording's first workflow is local Python transformation followed by
  loads, which the tool does not touch either way.
- The 100 MB local-file load cap and GCS staging above it — the single most important number
  for a local-ETL product — are not addressed anywhere, because nothing in the tool loads data.

**Pre-flight coverage.**

- Only three permissions are probed. Nothing checks whether the BigQuery API is enabled,
  whether a billing account is linked, whether the ADC quota project is set, or whether an org
  policy restricts the chosen location — all of which the capability research identifies as
  runtime-403 failure modes worth front-loading.
- Nothing detects the domain-restricted-sharing org policy, which is the failure mode most
  likely to bite a real client engagement. See [04-client-onboarding.md](04-client-onboarding.md).

**Operational.**

- `logs_dir` is created but nothing writes to it. Apply runs leave no on-disk record; the log
  lines are printed and discarded.
- There is no command to delete, rename or edit a saved environment. Environments are edited by
  hand in JSON.
- `apply --no-dry-run` requires no interactive confirmation beyond the flag itself. The flag is
  the confirmation.
- `build_report_url` is implemented and tested but unreachable from the CLI, pending a curated
  template report and a place to configure its id.
- Nothing exports or archives a provisioned environment for handover.

**Testing.**

- [`cli.py`](../../src/bqlooker/cli.py) and [`wizard.py`](../../src/bqlooker/wizard.py) are
  covered by [`tests/test_cli.py`](../../tests/test_cli.py) and
  [`tests/test_wizard.py`](../../tests/test_wizard.py): the command surface, the dry-run
  default, the TEST INSTANCE badge, clean exit on an unknown environment, and — most
  importantly — the wizard's read-only-by-default rule for client work, which is a rule about
  how much access someone gets on a client's data and so should never have rested on having
  driven it by hand once.
- The real gateway in [`gcp/bigquery.py`](../../src/bqlooker/gcp/bigquery.py) is not exercised
  by any test; the suite runs entirely against the in-memory implementation. That is the
  intended design for a credential-free suite, but it means the real gateway's error mapping is
  verified only by inspection.

---

## Related

- [01-product-overview.md](01-product-overview.md) — the decision log behind these mechanics.
- [02-environment-blueprint.md](02-environment-blueprint.md) — what the layers mean.
- [04-client-onboarding.md](04-client-onboarding.md) — stage two, not yet built.
