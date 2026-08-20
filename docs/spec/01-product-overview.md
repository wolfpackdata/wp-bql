# Product Overview — BigQuery-Looker Analytics Workflow (`bql`)

## In one paragraph

`bql` is a Python command-line application that provisions a standardized, layered BigQuery
analytics environment — raw, staging, intermediate, marts — inside a Google Cloud project,
along with the Cloud Storage landing bucket every piece of client data arrives in before
BigQuery sees it; grants the consultant the access they need; generates the paperwork that
explains that access to the data's owner; and hands off to Looker Studio for the dashboard. It exists because setting up
a client-analysis warehouse by hand is forty minutes of clicking through the Cloud Console
that produces a slightly different result every time, and because the access conversation
with a client goes better when it arrives as a document than as a request. Stage one — the
internal path, where the operator provisions environments in projects they own — is built and
working. Stage two — the client-facing onboarding and authorization flow — is designed but
not built, and is specified in [04-client-onboarding.md](04-client-onboarding.md).

---

## What the product is

The recorded product description
([`transcripts/2026-07-21-product-description.srt`](../../transcripts/2026-07-21-product-description.srt))
frames it plainly: a workflow product that takes in a Google account for a workspace with
BigQuery enabled and "creates a BigQuery environment with datasets for a client analysis
project," where the datasets are the ones "typical of a data engineering ETL" plus analysis
and transformation layers, for "transforming client raw data into a clean data layer, and
then into analysis views and tables." Looker Studio then connects to that environment to
build interactive views and visualizations. That is the whole base output.

The part that earns its keep is not the dataset creation — anyone can click four "Create
dataset" buttons. It is the wizard that walks the operator through sprouting a new
environment consistently, the pre-flight checks that surface a permissions problem before
half the datasets exist, the plan that shows exactly what will change before anything does,
and the generated documentation that makes the access request reviewable by the person being
asked.

## Who it serves

Two audiences, in sequence.

**The consultant** is the primary and, today, the only user. In the recording: "what I really
need internally is, before we think of clients doing it, is the ability to set this up quickly
for myself, because I'm gonna make several BigQuery projects for Wolfpack, for my own analysis
projects, and to practice and refine this system." Stage one is built for exactly that — the
operator has full control over the terminal, the Google account, and the authorization
process, so the flow can be exercised repeatedly with no client on the other end.

**The client** is the stage-two audience. They are not expected to install anything or run
`bql`. They receive a generated document, follow it, and grant access in the Cloud Console.
The tool's obligation to them is that the document is honest, complete, and written in their
language rather than the consultant's.

## The two stages

| | Stage one — internal | Stage two — client-facing |
| --- | --- | --- |
| Status | **Built and working** | **Designed, not built** |
| Whose project | The consultant's own | The client's own |
| Who authorizes | The operator, at their own terminal | The client's project or org admin |
| Credential model | ADC from `gcloud auth application-default login` | Impersonation of a client-created service account |
| What the tool does | Wizard, pre-flight, plan, apply, docs, Looker link | All of stage one, plus a guided client authorization journey and a gcloud bootstrap script |
| Specified in | [03-internal-wizard.md](03-internal-wizard.md) | [04-client-onboarding.md](04-client-onboarding.md) |

Stage one is deliberately the whole product first. Every piece of stage two — the roles, the
revocation instructions, the layer explanations — is first exercised against the consultant's
own projects, where a mistake costs nothing.

## The core premise: the client owns their data

Everything provisioned lives inside a Google Cloud project the client already owns. The
consultant works inside it as a guest whose access is a set of IAM bindings the client can
delete in three clicks, without notice and without involving anyone else. Nothing is copied
into a platform that would have to be migrated off later. From the recording: "I can freely
work as a contractor partner inside of their own BigQuery environment, where they will own all
their own data. That's the point of this."

This is a competitive position as much as an ethical one. The prior-art research
([`prior-art-landscape.md`](../research/prior-art-landscape.md)) surveyed the field and found
that "nobody provisions into the client's own GCP project and hands over ownership" — the
closest competitor, Weld, provisions a *managed* BigQuery that is explicitly a ramp and
cannot connect to external BI tools. The whitespace is real.

Three consequences follow from the premise and shape the entire design:

1. **The tool is a guest in someone else's project.** It must never delete a dataset it did
   not create, never remove an access entry it did not add, and never assume it holds
   administrative rights. Reconciliation is additive by construction (see the decision log
   below and [`plan.py`](../../src/bqlooker/plan.py)).
2. **The access request has to be defensible.** A client who cannot see why a role is needed
   is right to refuse it. Every role the consultant asks for is named in the generated
   client document alongside the honest reason for it, and the document ends with revocation
   instructions rather than burying them.
3. **The consultant will hit permission walls, and that is normal.** The capability research
   ([`python-bigquery-capabilities.md`](../research/python-bigquery-capabilities.md))
   catalogues twelve gaps where Python cannot act because the consultant does not hold the
   role. The design treats these as a handoff step, not a bug — detect, explain, and hand the
   client a script.

## Scope boundaries for v1

**In scope.** Dataset-layer provisioning inside an existing project; the Cloud Storage landing
bucket and the delivery paths into it; loading raw from the bucket with the source object
recorded; dataset-level and bucket-level access grants; naming, labelling and retention
conventions; pre-flight permission, naming and location-compatibility checks; a readable plan
before any mutation; generated client-facing and internal documentation; a pre-filled Looker
Studio connection URL; an isolated test instance.

**Out of scope, deliberately.**

- **Project creation and billing linkage.** Possible in principle, blocked in practice by
  permissions a contractor does not hold (research gaps G1 and G2). The tool takes an existing
  project id and works inside it.
- **Transformation — the T, not the E or the L.** Getting a delivered file from the landing
  bucket into `<slug>_raw` is in scope, because that path is the audit trail and has to be
  the tool's. What happens *after* raw is not: transformation happens in Python locally and is
  loaded back to BigQuery — "that transformation will still happen in Python, locally, because
  it's faster... and then I'll push tables to BigQuery." Server-side processing is named in the
  recording as a later step. `bql` fills `raw` and provisions the containers downstream of it;
  it does not fill those.
- **Looker (Google Cloud core).** A different, paid product requiring an annual sales contract
  and roughly an hour to provision an instance (research gap G7). Looker Studio — free, and
  included in the Workspace subscription the recording assumes — is the target.
- **Creating Looker Studio reports.** There is no API for it. The Linking API is a URL a human
  clicks (research gap G6). The tool emits the URL and says so plainly rather than promising
  dashboard automation.
- **Terraform, OpenTofu, or any IaC engine as a runtime dependency.** See the decision log.
- **Scheduled queries and Data Transfer Service configs.** The client libraries support them;
  nothing in v1 creates them.

## Key architectural decisions

### Decision log

| # | Decision | Rationale | Where it lives |
| --- | --- | --- | --- |
| D1 | **Python client libraries, not Terraform** | A dataset plus a handful of IAM members has no dependency graph, so an IaC engine's diffing earns little while its state file costs a lot: something to store, secure, and reconcile against console edits the client makes. The prior-art review reaches the same conclusion, and notes that the "Terraform in Python" category is effectively closed (CDKTF deprecated 2025-12-10) and that Terraform's dataset-IAM resources strip authorized-view permissions. Re-reading live state every run makes drift a non-issue by construction. See [`prior-art-landscape.md` §1](../research/prior-art-landscape.md). | [`gcp/bigquery.py`](../../src/bqlooker/gcp/bigquery.py) |
| D2 | **Plan-then-apply, dry run by default** | The one genuinely Terraform-shaped requirement is a human reviewing changes before they land on someone else's data. That is satisfiable without an engine: read live state, compute the diff, render it in plain English, require an explicit flag. `apply` prints the full plan and changes nothing unless `--no-dry-run` is passed. | [`plan.py`](../../src/bqlooker/plan.py), [`cli.py`](../../src/bqlooker/cli.py) |
| D3 | **Additive-only reconciliation — never delete, never revoke** | The tool is a guest. It creates datasets and updates the fields it manages; it never deletes a dataset and never removes an access entry or label it did not put there. BigQuery seeds every new dataset with an OWNER entry for its creator, and clobbering that locks the operator out of the dataset they just made. Removing access is a decision a human should make in the console, with the audit trail that carries. | `_merge_onto_observed` in [`plan.py`](../../src/bqlooker/plan.py) |
| D4 | **Every Google call behind one gateway protocol** | A single `BigQueryGateway` protocol with a real implementation and an in-memory one. This makes the whole domain layer testable with no credentials and no network, and gives `--offline` for free — the plan output is real even when the cloud calls are not. The test suite runs entirely against the in-memory gateway. | [`gcp/gateway.py`](../../src/bqlooker/gcp/gateway.py), [`gcp/memory.py`](../../src/bqlooker/gcp/memory.py) |
| D5 | **ADC plus impersonation; no service-account key files** | Google's own ranking puts downloaded SA keys last and says to avoid them wherever possible, citing non-repudiation — audit logs cannot tell who used a key. Worse for this product, org policy blocks key creation by default for organizations created on or after 2024-05-03, so a key-based workflow simply will not onboard at many clients. `bql` resolves ADC, and impersonates a service account when `BQL_IMPERSONATE_SERVICE_ACCOUNT` is set. See [`python-bigquery-capabilities.md` §2](../research/python-bigquery-capabilities.md). | [`gcp/auth.py`](../../src/bqlooker/gcp/auth.py) |
| D6 | **Narrow OAuth scopes, not `cloud-platform`** | Credentials are requested for BigQuery plus read-only cloud-platform, so a stray call cannot touch an unrelated Google Cloud service in a client's project. | `DEFAULT_SCOPES` in [`gcp/auth.py`](../../src/bqlooker/gcp/auth.py) |
| D7 | **A single overridable data directory** | All mutable state — saved environment configs, generated documents, logs — lives under one directory that resolves to a platform default and is overridable per-process via `BQL_DATA_DIR`. That one seam does double duty: it is how the test-instance launcher runs a factory-fresh copy beside real state, and how the automated tests get a scratch directory without monkey-patching anything. | [`config.py`](../../src/bqlooker/config.py), [`scripts/run-test-instance.ps1`](../../scripts/run-test-instance.ps1) |
| D8 | **The environment is a saved artifact, not a set of remembered flags** | A blueprint bound to a project is written to disk as JSON, so a later `plan` or `apply` reproduces exactly what was provisioned the first time rather than depending on the operator recalling which flags they used. It also pins the location, which BigQuery makes immutable. | [`environment.py`](../../src/bqlooker/environment.py) |
| D9 | **Blueprints are YAML, and they are the customisation seam** | The recording asks for "customizability over what happens when a new BigQuery project is onboarded." That question is answered by editing a blueprint file, not by editing code. Layers, retention, labels and grants are all declarative. | [`blueprint.py`](../../src/bqlooker/blueprint.py), [`templates/blueprints/standard.yaml`](../../src/bqlooker/templates/blueprints/standard.yaml) |
| D10 | **Pre-flight checks are a first-class command, not an afterthought** | Every permission gap fails at *runtime* with a 403, and a half-provisioned environment is worse than none. The capability research recommends probing `testIamPermissions` up front for exactly this reason. `bql doctor` checks names, labels, grants, permissions and location collisions before anything is written. | [`preflight.py`](../../src/bqlooker/preflight.py) |
| D11 | **Emit a Looker Studio URL; do not pretend to build dashboards** | Looker Studio has no report-creation API. The Linking API is a URL format, not a REST interface, and requires a signed-in human in a browser. Both research documents confirm this independently. The tool's job is to get the operator to a pre-filled screen in one click. | [`looker.py`](../../src/bqlooker/looker.py) |
| D12 | **The client document is generated, not written per engagement** | The recording asks for "standardized generic documentation for sending to a client, so they can authorize BigQuery and set it up." Generating it from the same environment definition that drives the provisioning means the document can never describe a different environment from the one that exists. Templates render with `StrictUndefined`, so an unfilled placeholder fails the render rather than shipping a blank to a client. | [`docgen.py`](../../src/bqlooker/docgen.py) |
| D13 | **dbt's layer vocabulary — its names, not its toolchain** | The layers are `raw` → `staging` → `intermediate` → `marts`. dbt's naming is the de-facto standard and Google's Dataform best practices prescribe the same shape, so an incoming analyst recognises the structure without a briefing. Two specifics forced the change beyond a rename: the old `clean` layer was defined as the conformed business model everything reads from, which is dbt's *marts* rather than its intermediate; and `analysis` collided with dbt's reserved `analyses/` directory for compiled-but-never-materialised SQL. Decided while nothing was provisioned, because BigQuery cannot rename a dataset and the cost only rises. The plain-language names survive as the `layer-alias` label. The **toolchain** was deliberately not adopted — see the open decision below. | [`templates/blueprints/standard.yaml`](../../src/bqlooker/templates/blueprints/standard.yaml), [02-environment-blueprint.md](02-environment-blueprint.md) |
| D14 | **The serving layer is named in the blueprint, not assumed by the code** | `bql looker` used to resolve its target by testing `layer_key == "analysis"`. Since renaming layers is the documented customisation seam, any custom blueprint silently lost the one command that depends on layer identity. A `serving_layer` field makes the dependency declared, and validating it at load turns a typo into a load-time error instead of a surprise long after the datasets exist. | `serving_layer` in [`blueprint.py`](../../src/bqlooker/blueprint.py), [`cli.py`](../../src/bqlooker/cli.py) |

| D15 | **Raw lands in Cloud Storage first; nothing loads into BigQuery directly** | The blueprint provisions one bucket alongside the four datasets, and it is the only way in. Four reasons, in descending weight: preparing data against objects costs nothing on BigQuery's query meter, where preparing it out of a BigQuery table means paying to extract data that was only stored there; the delivered file survives byte for byte, which is what makes the traceability claim literally true rather than rhetorical; a botched load re-runs from the same object instead of needing a fresh copy from the client; and Nearline/Coldline/Archive undercut BigQuery long-term storage for data kept for audit. The fifth reason is that it is *one* ingestion path to build and support instead of two that drift. The cost is a second irreversible location decision, since bucket and dataset locations must be compatible or every load fails. | [02-environment-blueprint.md](02-environment-blueprint.md#the-landing-bucket) |

| D16 | **Emit a dbt project, run from the consultant's machine** | Decided 2026-08-19, closing what had been this document's one open question. `bql dbt init` generates a project bound to the provisioned environment and `bql dbt build` runs it, in-process on ADC or impersonation. **The laptop is the orchestrator; the SQL still executes in BigQuery** — which is what reconciles this with the transcript's *"that transformation will still happen in Python, locally"*: the line is about where the operator sits, not about where bytes are scanned. Cost is controlled where cost happens — dry by default, `--empty` or a sample while developing, and `maximum_bytes_billed` as the backstop — rather than by moving the host. **v1 emits dbt only**; Dataform is deferred unless a client forbids dbt or already lives in it, and a hosted runner is a later increment. | [`dbt/`](../../src/bqlooker/dbt/), [05-dbt-project-generation.md](05-dbt-project-generation.md) |

### No decisions remain open

The transformation question — whether to emit a project at all, which toolchain, and where it
runs — is closed by D16 above and specified in
[05-dbt-project-generation.md](05-dbt-project-generation.md). What remains is **deferred work
with a known shape** rather than an unanswered question: a hosted, scheduled runner and the
efficiency defaults it would need, and a Dataform emitter if a client ever requires one.

---

## Where to go next

- [02-environment-blueprint.md](02-environment-blueprint.md) — the dataset layering standard,
  naming, labels, retention, and the open dbt-vocabulary question.
- [03-internal-wizard.md](03-internal-wizard.md) — stage one exactly as implemented, with the
  real command surface and the safety invariants the tests pin.
- [04-client-onboarding.md](04-client-onboarding.md) — the stage-two design. Not yet built.
- [05-dbt-project-generation.md](05-dbt-project-generation.md) — the blueprint ↔ dbt layer
  mapping, settled; and the generator design around it, which is not.
- [`docs/research/`](../research/) — the capability and prior-art research these decisions
  rest on.
