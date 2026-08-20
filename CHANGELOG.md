# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this
project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **`bql dbt build <slug>`** runs the generated dbt project in-process through `dbtRunner` and
  reports at the same altitude as `bql plan` / `bql apply` (#28).
- **Three modes, not two, because `dbt compile` is not an offline operation.** The BigQuery
  adapter opens a connection to resolve relations, so it needs credentials even though it
  writes nothing. `--offline` parses only; the default parses and compiles read-only;
  `--no-dry-run` builds. `--offline` does **not** promise the compiled SQL it cannot produce,
  and `--empty` is not offered at all — it zeroes input rows but still executes model SQL
  against BigQuery, which would be a real run under a reassuring name.
- **The report is read from `run_results.json` and `manifest.json`, not from dbt's in-memory
  result objects**, which dbt documents as uncontracted and liable to change between versions.
  Only `success` and `exception` come from the result object.
- dbt's own logging is suppressed with `--quiet` rather than filtered. A freshly generated
  project always warns about its empty `intermediate/` folder, and filtering that one line
  would mean parsing log output; rendering from artifacts sidesteps it entirely. Errors still
  print.
- **A failed test fails the run.** dbt can exit zero with failing tests, and reporting that as
  fine would defeat the point of running them. Exit code 2, so this is usable in a scheduled
  runner later. A *skipped* node is not counted as a failure — it is a consequence of an
  upstream failure, and flagging it would bury the one that matters.
- The generated internal runbook gains a **Transformation layer** section and both dbt commands.

### Decided

**Where dbt executes, and which emitter ships** — both ruled 2026-08-19, closing the last open
questions in `docs/spec/05-dbt-project-generation.md`.

- **v1 runs dbt from the consultant's machine**, on ADC or impersonation. A hosted Cloud Run
  runner and Dataform-in-BigQuery are deferred. The distinction that dissolves the apparent
  conflict with the recorded product description: **the laptop is the orchestrator; the SQL
  still executes in BigQuery.** Running dbt locally does not make the compute local — what
  moves to the laptop is the invocation, not the work.
- **Cost is controlled where cost happens**, not by moving the host: dry by default, `--empty`
  or a sample while developing, and `maximum_bytes_billed` as the backstop.
- **v1 emits dbt only.** Dataform is deferred unless a client forbids dbt or already lives in
  it — a client-driven exception rather than a roadmap item.

### Known limitation

**`--empty` is named as a cost lever but is not reachable from the CLI.** `bql dbt build` does
not expose it. It is a genuine cost control — it starves the inputs, so a model that would scan
a terabyte scans almost nothing — but it is *not* a dry run, since it still executes model SQL
against BigQuery. Wiring it through as an explicit flag, distinct from `--dry-run`, is
outstanding.

- **`bql dbt init <slug>`** generates a dbt project bound to an environment `bql` already
  provisioned (#26). Pure local file generation — it touches no Google Cloud state, so there
  is no `--no-dry-run`. Closes a gap first-party tooling leaves open: `dbt init` does not
  create the staging/intermediate/marts folders, `dbt-codegen` prints to stdout rather than
  writing files, and neither knows anything about the datasets that were just provisioned.
- **The `+schema` trap is handled and pinned.** dbt *concatenates* `+schema` onto the target's
  schema via `generate_schema_name` rather than using it as the dataset name, so the profile's
  target schema is the environment **slug** and each layer configures the bare layer key. A
  generator written against the obvious reading would put every model in
  `<slug>_<slug>_staging` — a silent, total failure with no error anywhere. `dbt_project.yml`
  is pinned with a golden file, and the generated project was parsed with real dbt to confirm
  models resolve to `<slug>_staging` and sources to `<slug>_raw`.
- **`profiles.yml` is keyless by construction** — `method: oauth`, plus
  `impersonate_service_account` for client-owned projects — and is written into the data
  directory, never the repo. No code path can emit a `keyfile:` field, pinned structurally.
- **Two things the generated project sets that dbt does not by default:**
  `send_anonymous_usage_stats: false`, because dbt-core bundles `snowplow-tracker` and phones
  home; and `maximum_bytes_billed`, because an unbounded generated query against client data
  is a cost incident and dbt-bigquery has the field natively.
- The raw dataset is introspected to emit a source entry and a 1:1 `stg_` stub per table, with
  the no-joins rule written into each stub rather than only into a spec. `--offline` generates
  the same structure from the blueprint alone. **`bql_load_manifest` is excluded** — it is
  bql's own bookkeeping, and a staging model for it would put our audit trail in the client's
  analytics DAG.
- `dbt-core` and `dbt-bigquery` are a new optional **`dbt`** extra. Kept out of the base
  install because it is a measured 10x footprint increase, and `src/bqlooker/dbt/` is pinned
  by a test never to import dbt at module scope — which would quietly make it mandatory.

- **`bql collect <slug>`** pulls matching files from a client's own FTP/SFTP server into the
  landing bucket (#13). Nothing is pushed to us and we host nothing — which is usually the
  reassurance a client's security team is actually asking for. Dry by default.
- **Credentials live in Google Secret Manager in the client's own project** and are read only
  for the duration of a connection. The config field is validated to be a Secret Manager
  *reference*: pasting the password itself is rejected, because that value would otherwise be
  written into the environment JSON and, sooner or later, committed. There is deliberately no
  write path to Secret Manager — creating the secret is the client admin's job.
- **A transport we cannot trust is refused before the credential is fetched**, not after.
  Plain FTP requires an explicit `allow_plaintext` opt-in, so choosing it is recorded rather
  than accidental. SFTP requires a **pinned host-key fingerprint** — without one the first
  connection trusts whoever answers on that hostname and hands them the password, which makes
  unpinned SFTP no safer than FTP. Verification happens *before* authentication, so a server
  that fails it never receives the credential. FTPS calls `prot_p()`, without which the
  control channel is encrypted and the file itself is not.
- **Collecting twice does not collect twice.** Objects are pathed by the remote file's own
  modification time rather than by when we ran, so a re-run maps to the same path and can see
  the file is already there. A file whose size changed *is* re-collected — the case a
  path-only check misses is a client replacing a file in place — and versioning keeps the
  earlier copy.
- `paramiko` is a new optional `ftp` extra, needed only for SFTP.

- **`bql load <slug> <object-path>`** loads one delivered object from the landing bucket into
  the raw dataset **and records where it came from** (#14). Dry by default, like every other
  command that touches real Google Cloud state.
- **Provenance is recorded in two places, because neither is sufficient alone.** Table labels
  name the *last* load — cheap, visible in the console beside the table — and cannot hold a
  `gs://` URI, since BigQuery caps label values at 63 characters and forbids slashes, so they
  carry the basename and generation. A **`bql_load_manifest` table inside the raw dataset**
  holds the full history: complete URI, generation, size, arrival time, job id, row count and
  write disposition.
- **The generation is the field that matters.** Two deliveries can share a path and, with
  versioning on, both still exist — a manifest keyed on path alone would quietly claim a table
  came from a file it did not.
- Raw stays append-only: **no code path offers `WRITE_TRUNCATE`**, pinned by a test that parses
  the package for that literal rather than grepping its text. Correcting a bad load means
  loading the corrected object, not erasing the evidence of the first attempt.
- The destination table and source format are **derived** from the object path, so the same
  file delivered monthly lands in the same table — and an unrecognised extension is **refused
  rather than guessed**, since a misidentified format loads successfully and puts nonsense in
  the one layer that has to be trustworthy.
- The internal runbook now explains how to answer "which file did this number come from".

- **`bql upload-url <slug> <filename>`** — a V4 signed upload URL for one file into the
  landing bucket (#12). The client needs no Google Cloud account, no login, and no permission
  at all; the URL permits exactly one `PUT` to exactly one path, with no read and no listing.
  Expiry defaults to 24 hours and is **rejected rather than clamped** past Google's seven-day
  cap — silently shortening a link the operator told a client would last a fortnight is a
  support call.
- **Signing is keyless, and refuses to be otherwise.** It goes through the IAM `signBlob` API
  via impersonated credentials, and `bql` **refuses to sign with a downloaded service-account
  key even when one is available** — succeeding there would be worse than failing, because the
  URL would work and nobody would notice the auth posture had been abandoned. The refusal runs
  before anything else in the signing path, pinned by a structural test.
- Plain user ADC **cannot** sign — a user credential has no signer, so there is nothing to
  sign with. The error says so and names the fix: impersonate the engagement service account,
  which must hold `roles/iam.serviceAccountTokenCreator` **on itself**. That is the reason for
  the odd-looking self-grant in the bootstrap script.
- Delivered objects land at `<client>/<source>/<YYYY>/<MM>/<DD>/<filename>`, so two deliveries
  of `export.csv` a month apart are distinguishable before anyone resorts to comparing object
  generations. Odd filenames are rejected rather than propagated into every table label and
  manifest row that later references them.
- The command prints the `curl` invocation alongside the URL, because **a bare signed PUT URL
  is not clickable** — see the open decision below.

### Known limitation

"We send you a link" is not yet true end to end for a non-technical client. A signed PUT URL
needs `curl` or a small upload page that posts to it, and only the first exists — `bql` prints
the exact `curl` command rather than leaving the operator to work it out.

**The mechanism is now decided** (2026-08-19): the link a client receives will be a page on
their own subdomain, hosted behind Cloudflare, carrying a **signed POST policy** and a plain
HTML form. Not built.

Choosing a policy form over the signed `PUT` URL removes the bucket CORS work entirely — a
cross-origin form post has always been allowed, where a JavaScript upload to a `PUT` URL is
not. The one constraint that remains is recorded in `docs/spec/04-client-onboarding.md` so it
is not discovered late: a signed policy cannot outlive seven days, so the page is regenerated
per delivery rather than backed by a service that mints one on demand.

- **Pre-flight covers the landing bucket** (#11). `bql doctor` probes the five Cloud Storage
  permissions as a set — every gap named in one run, matching the BigQuery probe — and
  inspects the bucket itself: an **incompatible bucket/dataset location fails**, an existing
  bucket missing an enforced protection warns and says apply will correct it, and the bucket
  name is validated against Cloud Storage's rules alongside the dataset ids. The two services
  disagree about what is legal (1024-character dataset ids, 63-character bucket names), so an
  environment can be valid for one and not the other.
- **`locations_compatible()`** encodes the co-location rule a load job actually needs, so a
  `us-central1` bucket is accepted against `US` datasets instead of being flagged as a
  mismatch. Deliberately conservative: a false "incompatible" costs a question, a false
  "compatible" costs an environment that can never ingest anything and cannot be fixed in
  place. `bql plan` uses the same rule.
- Running pre-flight **without** a storage gateway, against a blueprint that declares a
  bucket, now warns on both bucket checks rather than passing silently — a green pre-flight
  that never looked at the bucket is worse than a noisy one.

### Changed

- The `dataset names` pre-flight check is now `resource names`, since it covers the bucket
  name too.

- **The Cloud Storage landing bucket is provisioned, secured and planned like any other
  resource** (#10). The blueprint gains a `landing_bucket` block — name suffix, storage class
  and lifecycle rules — and `bql plan` / `bql apply` now cover it. Four settings are
  **enforced rather than configurable**, because each is a way client data leaks or becomes
  unrecoverable: uniform bucket-level access on, public access prevention enforced, object
  versioning on, soft delete never disabled. A bucket that has drifted — made public in the
  console, versioning switched off — is reported in the plan as a `SECURITY:` reason and
  corrected on the next apply.
- **Bucket-scoped IAM, derived from the environment**, never granted at project level:
  `roles/storage.objectAdmin` for internal work, `roles/storage.objectViewer` for client work,
  mirroring the read-only-first rule the dataset grants already follow.
- **A `StorageGateway` seam** with a real and an in-memory implementation, matching the
  BigQuery one, so `--offline` and the whole test suite stay credential-free. Neither
  implementation has a delete method at all — a structural guarantee, pinned by a test, that
  no future plan action can grow one.
- The shipped `standard` blueprint (now v3) tiers delivered files to Nearline at 90 days and
  Coldline at 365, and declares **no delete rule**. A blueprint that adds one is allowed but
  named in the plan as deleting client files.
- Both generated documents describe the bucket: the client document explains in their terms
  why their files land there first and how to send them, and the runbook records the name,
  location, lifecycle, labels and IAM.

### Changed

- `Action.dataset_id` is now `Action.target`, since a plan step can name a bucket as well as
  a dataset, and the plan table's column header follows. `build_plan` and `apply_plan` take an
  optional `storage=` gateway; a plan built without one, against a blueprint that declares a
  bucket, **warns rather than silently omitting** the most security-sensitive resource in the
  environment.
- `google-cloud-storage` joins the `gcp` extra.

- **`docs/research/dbt-from-python.md`** — the dbt mechanism verified against a real install
  rather than documentation (#19). Three findings changed the design. **`dbt compile` is not an
  offline operation** — the BigQuery adapter opens a connection to resolve relations and fails
  without credentials, while `parse` and `ls` succeed — so `bql dbt build` needs three modes
  (offline / dry / real) rather than two, and `--offline` cannot promise compiled SQL.
  **`--empty` is not a dry run** either; it still executes model SQL against the warehouse.
  And **the Fusion licensing warning is obsolete**: dbt Core v2.0 moved that code under
  Apache-2.0 on 2026-06-01, so the version floor is an API-stability choice, not a legal one.
  Also measured: adding dbt takes the environment from 26 packages / 77 MB to 106 / 821 MB,
  pulling in Vertex AI, Dataproc, google-genai, pandas and MetricFlow. Confirmed keyless
  `impersonate_service_account` is a first-class adapter field — **which the current dbt docs
  page fails to mention at all** — and confirmed `+schema:` resolves to exactly the dataset ids
  the blueprint reserves.

- **`docs/spec/05-dbt-project-generation.md`** — pins the blueprint ↔ dbt layer mapping as a
  committed contract (#17): `raw` is a *source* declaration dbt never writes to, `staging` is
  `stg_<source>__<entity>s` as views, `intermediate` is `int_<entity>__<verb>`, and marts are
  named by plain entity noun with no `fct_`/`dim_` prefixes, subdivided by business domain per
  the official dbt guide. Records that `+schema:` is **concatenated** onto the target schema by
  dbt's `generate_schema_name` macro rather than used verbatim — a generator that assumed
  otherwise would write every model into the wrong dataset. The generator design around the
  mapping stays explicitly unbuilt, and **where dbt executes** — the consultant's machine, a
  hosted Cloud Run job, or Dataform-in-BigQuery — is left open, along with the fact that
  adopting dbt at all is a pivot from the recorded local-Python transformation workflow.

### Changed

- **Raw data now lands in a Cloud Storage bucket first; nothing loads into BigQuery
  directly** (#9). The spec described clients loading straight into `<slug>_raw`, which is no
  longer the design. Preparing raw against objects in a bucket costs nothing on BigQuery's
  query meter, the delivered file survives byte for byte as the audit trail, a botched load
  re-runs from the same object, and archive storage classes undercut BigQuery long-term
  storage. `docs/spec/02` gains a **The landing bucket** section covering the enforced
  settings, the bucket/dataset location-compatibility constraint, bucket-scoped IAM, and the
  three client delivery paths; `docs/spec/04` gains the delivery journey and the bucket steps
  in the bootstrap script; `docs/spec/01` and the README follow. Documentation only — no code
  implements the bucket yet (#10-#14).

- **Layer vocabulary now follows dbt's de-facto standard** — `raw` → `staging` →
  `intermediate` → `marts`, replacing `raw` → `staging` → `clean` → `analysis` (#5). Two
  findings drove this past a simple rename: the old `clean` layer was defined as the conformed
  business model everything downstream reads from, which is dbt's *marts* rather than its
  *intermediate*, so the definition moved up and `intermediate` became a genuinely new layer
  carrying the modelling work between staging and the published outputs (#7); and `analysis`
  collided with dbt's reserved `analyses/` directory for SQL that is compiled but never
  materialised. **Breaking for any provisioned environment** — BigQuery cannot rename a
  dataset — but nothing had been provisioned when this landed.
- The plain-language names survive as a new `layer-alias` label, emitted only where the two
  vocabularies differ (`intermediate`→`clean`, `marts`→`analysis`).
- The client authorization document gained a **Stage** column, so each dataset id sits beside
  its plain-language name.
- The `standard` blueprint is now version 2.

### Added

- **`serving_layer` on the blueprint** — names the layer BI tools connect to, validated at
  load against the declared layer keys.

### Fixed

- **`bql looker` no longer depends on a hardcoded layer name** (#5). It resolved its target by
  testing `layer_key == "analysis"`, so any blueprint that renamed that layer — renaming being
  the documented customisation seam — silently lost the command. It now follows
  `serving_layer`, and declines to guess when a blueprint names none.
- The generated internal runbook and client document resolve the landing and serving datasets
  from the blueprint instead of appending `_raw` / `_analysis` to the environment slug, so
  neither can name a dataset a custom blueprint never creates.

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
