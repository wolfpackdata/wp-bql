# Prior-Art Landscape: Buy-vs-Build for the BigQuery–Looker Analytics Workflow

**Research date: 2026-07-21.** Every price and product status below was checked on this date. Vendor-page figures are distinguished from third-party round-ups; anything that could not be confirmed is marked **could not verify** rather than guessed.

**Product under review:** a Python CLI/wizard that provisions a standardized BigQuery analytics environment inside a *client's own* Google Cloud project — layered datasets (raw / staging / clean / analysis), IAM grants for an external consultant, seed ETL scaffolding, a Looker Studio connection, and generated client-facing documentation authorizing that access.

---

## Bottom line

- **Layering convention — BUY (adopt outright; do not invent).** There is an unambiguous de-facto standard: dbt's `staging/` → `intermediate/` → `marts/`, per [How we structure our dbt projects](https://docs.getdbt.com/best-practices/how-we-structure/1-guide-overview). Google's [Dataform repository best practices](https://cloud.google.com/dataform/docs/best-practices-repositories) prescribe the same shape (declarations → staging → intermediate → outputs). Map your four names onto the standard and **generate a real dbt project**; a bespoke scheme forfeits dbt's tests, docs, lineage, packages and hiring pool for nothing.
- **Provisioning — BUILD on the Python client libraries; do not depend on Terraform.** For a dataset plus a handful of IAM members there is no dependency graph, so Terraform's core benefit costs the most: a state file you must store and that goes stale the moment the client edits IAM in the console. Direct `google-cloud-bigquery` + IAM read-modify-write has no binary to ship, no state, and no BUSL exposure. **The "Terraform in Python" category is effectively closed** — [CDKTF was deprecated 2025-12-10](https://developer.hashicorp.com/terraform/cdktf), `python-terraform` has been abandoned since 2019, and `tftpy` is [a TFTP protocol library](https://pypi.org/project/tftpy/), unrelated to Terraform.
- **Keep the reviewable-plan benefit without the engine.** The one genuinely Terraform-shaped requirement — a client reviewing changes before granting access — is satisfiable with a `--dry-run` that reads live IAM policy, computes the diff, and renders it for confirmation. Optionally **emit OpenTofu HCL as an export artifact** for clients who insist on owning the IaC. [OpenTofu is MPL-2.0 under the Linux Foundation, in the CNCF since April 2025, v1.12.5 (2026-07-21)](https://scalr.com/learning-center/what-is-opentofu) — prefer it to Terraform for anything you distribute.
- **Deployment Manager is dead.** It [reached end of support 2026-03-31, blocks new API enablement from 2026-06-30, and shuts down 2027-06-30](https://cloud.google.com/deployment-manager/docs/deprecations). Config Connector needs a Kubernetes cluster and is absurd at this scale.
- **Ingestion — BUY/WRAP, never build.** Embed [dlt](https://dlthub.com/pricing) (Apache 2.0, `pip install`, first-class BigQuery destination) as the generated pipeline; create [BigQuery Data Transfer Service](https://cloud.google.com/bigquery/docs/dts-introduction) configs for Google-sourced data (first-party connectors are free); toggle the [GA4 native export](https://support.google.com/analytics/answer/9358801?hl=en) (free, 1M events/day on daily batch). Document Fivetran/Airbyte as escape hatches.
- **Looker Studio — WRAP the Linking API and accept a hard ceiling.** A [Looker Studio API does exist](https://developers.google.com/looker-studio/integrate/api), but it exposes only `assets:search` and permissions methods — **no create/update/delete for report content**. The only sanctioned creation path is the [Linking API](https://developers.google.com/looker-studio/integrate/linking-api), a `.../reporting/create` URL that clones a template with data sources substituted, and it **requires a signed-in human in a browser**. Ship a template report, generate the link. No mature OSS tool does this — a typed Linking-API generator is a genuine gap.
- **Consultant access — BUILD; this is the actual differentiator.** No product packages "grant an outside consultant least-privilege BigQuery access to a client-owned project, with client-readable paperwork." The mechanics are documented but scattered, and one of them will bite every engagement (see domain-restricted sharing below).
- **Direct competitors — one near-miss, no direct hit.** [Weld](https://weld.app/pricing) is the closest: it provisions managed BigQuery from $99/mo and runs an agency partner program — but its managed warehouse is explicitly a ramp, and [it cannot connect to external BI tools](https://weld.app/docs/destinations/weld-managed-bigquery). Mozart Data is Snowflake-only. Keboola offers BigQuery backends on Enterprise only. **Nobody provisions into the client's own GCP project and hands over ownership.**
- **Net recommendation: build a thin orchestrator, not a platform.** Own (1) the wizard UX, (2) the IAM/consent model and its generated documentation, (3) the dbt/Dataform project generator, (4) the Looker Studio linking step. Delegate everything else.

---

## Summary table

| Tool | Category | Cost (checked 2026-07-21) | Covers | Gap it leaves | Verdict |
|---|---|---|---|---|---|
| [Terraform CLI](https://www.hashicorp.com/en/blog/hashicorp-adopts-business-source-license) | IaC engine | Free binary; [BUSL 1.1 since v1.6.0](https://spacelift.io/blog/terraform-license-change) | Declarative datasets/IAM, `plan` review, drift | State file to own; embedding in a product is a legal question | **Wrap (via OpenTofu)** |
| [OpenTofu](https://scalr.com/learning-center/what-is-opentofu) | IaC engine | Free, MPL-2.0, LF/CNCF; v1.12.5 (2026-07-21) | Drop-in Terraform replacement; **native state encryption** | Same state burden | **Adopt if emitting HCL** |
| [hashicorp/google provider](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/bigquery_dataset) | IaC provider | Free, **still MPL-2.0**; v7.40.0 (2026-07-14) | `google_bigquery_dataset`, `_table`, three-way dataset IAM | IAM resources **strip authorized-view permissions**; can't mix families | **Reference** |
| [terraform-google-modules/bigquery](https://github.com/terraform-google-modules/terraform-google-bigquery) | IaC module | Free, Apache 2.0; v10.2.1 (2025-10-01) | Datasets, tables, views, routines; `data_warehouse` submodule enables Dataform API | Input schema to satisfy for <50 lines of HCL; dataset IAM lives in a different repo | **Reference, not dependency** |
| [Pulumi](https://www.pulumi.com/pricing/) | IaC | CLI/SDK Apache 2.0; Cloud Individual free, Team from $40/mo | Python-native IaC; `PulumiCommand.install()` self-bootstraps the CLI | Still an engine + state backend | **Escape hatch only** |
| Cloud Deployment Manager | IaC | n/a | — | [EOS 2026-03-31; shutdown 2027-06-30](https://cloud.google.com/deployment-manager/docs/deprecations) | **Skip** |
| [Infrastructure Manager](https://cloud.google.com/infrastructure-manager/docs/overview) | IaC | Pricing **could not verify** | Google-managed Terraform state + preview | A GCP service the **client** must enable — inverts trust model | **Skip (v1)** |
| [Config Connector](https://cloud.google.com/config-connector/docs/overview) | IaC | Free; GKE Standard or [Config Controller ~$0.10/hr](https://cloud.google.com/blog/products/containers-kubernetes/anthos-config-management-config-controller-available-on-gke) | Declarative GCP via k8s CRDs | Requires a cluster | **Skip** |
| [google-cloud-bigquery](https://cloud.google.com/python/docs/reference/bigquery/latest/google.cloud.bigquery.dataset.AccessEntry) + Resource Manager | API | Free, Apache 2.0; v3.42.2 (2026-07-08) | Dataset create, ACL entries, IAM get/setPolicy, jobs | You own idempotency, ordering, rollback | **Adopt (core)** |
| [dbt Core](https://docs.getdbt.com/blog/dbt-core-v2-is-here) | Transform | Free, Apache 2.0 (Fusion runtime relicensed into v2.0) | The standard layering, tests, docs, lineage | `dbt init` does **not** scaffold the layer folders | **Adopt (generate a project)** |
| [dbt Fusion binary](https://github.com/dbt-labs/dbt-fusion/blob/main/LICENSES.md) | Transform | Free to use; **mixed Apache 2.0 / ELv2 / proprietary** | Fast local CLI | Redistribution is a licence question | **Invoke, don't ship** |
| [dbt Cloud](https://www.getdbt.com/pricing) | Transform SaaS | Developer free (1 seat, 3,000 models/mo); Starter $100/seat/mo | Hosted IDE, scheduling, catalog | Per-seat **and** per-model-build metering punishes generated projects | **Skip** |
| [dbt-bigquery](https://github.com/dbt-labs/dbt-adapters/tree/main/dbt-bigquery) | Transform | Free, Apache 2.0 | BigQuery target, impersonation auth | [Standalone repo archived](https://github.com/dbt-labs/dbt-bigquery) — target the monorepo | **Adopt** |
| [Dataform](https://cloud.google.com/dataform/pricing) | Transform | **Free service**; pay BigQuery compute + Cloud Logging | GCP-native transforms; [Terraform-provisionable](https://cloud.google.com/dataform/docs/terraform); [OSS CLI](https://cloud.google.com/dataform/docs/use-dataform-cli) | Smaller ecosystem; BigQuery-only | **Adopt as 2nd emitter** |
| [SQLMesh](https://github.com/TobikoData/sqlmesh) | Transform | Free, Apache 2.0, Linux Foundation | Virtual data environments, column-level lineage, dbt-compatible | Smaller community | **Optional wrap** |
| [Tobiko Cloud](https://www.tobikodata.com/tobiko-cloud) | Transform SaaS | Contact sales — rates **could not verify** | Managed SQLMesh, SSO/RBAC | Opaque pricing | **Skip** |
| [dbt-codegen](https://github.com/dbt-labs/dbt-codegen) | Scaffolding | Free, Apache 2.0 | Macros emitting source YAML + base-model SQL | Prints for copy-paste; does not write files | **Reference** |
| [BigQuery Data Transfer Service](https://cloud.google.com/bigquery/docs/dts-introduction) | Ingestion | [First-party connectors at no cost](https://cloud.google.com/blog/products/data-analytics/bigquery-data-transfer-service-enhancements); third-party moving to slot-hour billing at GA | Google Ads, GA4, YouTube, CM360, DV360, S3, Salesforce, Redshift, Snowflake (preview) | Exact third-party slot-hour rate not published | **Adopt (default)** |
| [GA4 → BigQuery export](https://support.google.com/analytics/answer/9358801?hl=en) | Ingestion | Free to enable; daily batch capped 1M events/day; streaming ~$0.05/GB | Event-level web/app data | Raw schema needs staging models | **Adopt** |
| [dlt (dlthub)](https://dlthub.com/docs/dlt-ecosystem/destinations/bigquery) | Ingestion | Library free, **Apache 2.0**; [dltHub managed from $1,190/mo](https://dlthub.com/pricing) | Python-native EL, schema inference, GCS staging, partition/cluster hints | You own scheduling | **Adopt (embed)** |
| [Airbyte](https://airbyte.com/pricing) | Ingestion | Core self-hosted free (**ELv2**); Standard from $10/mo; Plus from $500/mo annual | 600+ connectors; [PyAirbyte](https://github.com/airbytehq/PyAirbyte) embeds connectors in Python | Self-hosting is a Docker/K8s burden on the client | **Optional emitter** |
| [Fivetran](https://www.fivetran.com/pricing) | Ingestion | **Free: 500,000 MAR/mo**, 3,500 activation MAR, 5,000 model runs; paid $5 base per connection | 700+ managed connectors | MAR burns fast on DB syncs; no embeddable OSS | **Document only** |
| [Meltano](https://github.com/meltano/meltano) | Ingestion | Free, MIT; v4.2.1 (2026-06-16) | Singer taps via declarative `meltano.yml` | [Meltano Cloud → Arch, which shut down; Matatika now maintains](https://www.matatika.com/looking-for-arch/) | **Skip** |
| [Stitch (Qlik)](https://www.integrate.io/blog/stitch-pricing/) | Ingestion | Secondary sources: Standard ~$100/mo; **not verifiable on vendor site** | Hosted Singer ELT | Third owner, slowed connector development | **Skip** |
| [Datastream](https://cloud.google.com/datastream/pricing) | Ingestion | Per-GiB processed; first 500 GB/mo of backfill free | DB CDC → BigQuery | Processed bytes can be 2–5× source size | **Optional wrap** |
| [Cloud Data Fusion](https://cloud.google.com/data-fusion/pricing) | Ingestion | Per instance-hour; 2026 rates **could not verify** | Visual pipelines | ~Hundreds/mo even idle | **Skip** |
| [project-factory](https://github.com/terraform-google-modules/terraform-google-project-factory) | Provisioning | Free, Apache 2.0; v18.3.0 (2026-06-25) | Project creation, billing, API enablement, IAM; `project_services` submodule | Assumes you own the org — you don't | **Submodule only** |
| [Terraform Example Foundation](https://github.com/terraform-google-modules/terraform-example-foundation) | Provisioning | Free, Apache 2.0 | Staged secure foundation (0-bootstrap … 4-projects) | Google states audience is "large enterprise with a dedicated platform team" | **Skip** |
| [cloud-foundation-fabric / FAST](https://github.com/GoogleCloudPlatform/cloud-foundation-fabric) | Provisioning | Free, Apache 2.0; v57.0.0 | Landing zones; excellent standalone modules incl. Dataform repository | FAST stages are org-level machinery | **Mine modules** |
| [terraform-google-dbt-composer-blueprint](https://github.com/GoogleCloudPlatform/terraform-google-dbt-composer-blueprint) | Blueprint | Free, Apache 2.0 | Composer + dbt + BigQuery **and a Looker Studio dashboard template** | Stale since Jan 2024; Composer is heavy per client | **Mine the IAM wiring** |
| [Looker Studio Linking API](https://developers.google.com/looker-studio/integrate/linking-api) | BI | Free | `reporting/create` URL cloning a template with substituted data sources | URL-based; needs a signed-in human; cannot generate charts | **Adopt (only option)** |
| [Looker Studio API](https://developers.google.com/looker-studio/integrate/api/reference) | BI | Free | `assets:search`, permissions get/patch/addMembers/revoke | **No report CRUD**; Workspace/Cloud Identity + domain-wide delegation required | **Adopt for sharing automation** |
| [Looker Studio Pro](https://docs.cloud.google.com/looker/docs/studio/looker-studio-pro-subscription-overview) | BI | ~$9/user/mo per third parties (**not confirmed on a Google page**); billed per licence **per Google Cloud project** | Team workspaces, org content ownership | Per-project binding multiplies across clients | **Document; client's call** |
| [Looker (enterprise)](https://cloud.google.com/looker/pricing) | BI | All editions "call sales," annual commitment | LookML, real API 4.0, [`looker-sdk` MIT](https://pypi.org/project/looker-sdk/), Blocks | Contact-sales pricing kills SMB economics | **Skip** |
| [Weld](https://weld.app/pricing) | Competitor | Basic $99/mo, Premium $389, Business $959 | **Provisions managed BigQuery**; dbt + orchestration; [agency partner program](https://weld.app/partners) | Managed BQ [can't connect to external BI tools](https://weld.app/docs/destinations/weld-managed-bigquery) | **Study closely** |
| [Mozart Data](https://www.mozartdata.com/pricing) | Competitor | Free; Concerto $1,200/mo + $1,000 setup; Symphony $3,000; Opera $6,000 | Turnkey stack incl. dbt Core | **Snowflake, not BigQuery** | **Skip (copy pricing model)** |
| [Keboola](https://www.keboola.com/pricing) | Competitor | Free $0 (60 min/mo, then $0.14/min); Enterprise contact sales | Full ops platform; BigQuery backend on Enterprise | Consultant-friendly but not client-tenancy | **Skip** |
| [Y42](https://www.y42.com/pricing) | Competitor | Business $500/mo (2 spaces, 3 users); ingestion from $15/M rows | dbt Core + Python + orchestration on BYO BigQuery | No BI; no provisioning | **Wrap** |
| [Windsor.ai](https://windsor.ai/pricing/) | Marketing ETL | Free; $23/$118/$299/$598 monthly ($19/$99/$249/$499 annual) | 350+ connectors, **BigQuery destination on all tiers** | Pipes, not provisioning | **Recommend to clients** |
| [Supermetrics](https://supermetrics.com/pricing) | Marketing ETL | Starter $55/mo, Growth $222/mo; [BigQuery is sales-contact](https://supermetrics.com/pricing/bigquery) | Ad-platform connectors | BQ gated to Enterprise | **Support as BYO** |
| [Funnel.io](https://funnel.io/pricing) | Marketing ETL | Starter from $300/mo, Business from $600/mo; exports only at $600 | Marketing data warehousing | Expensive for SMB consulting | **Skip** |

---

## 1. Infrastructure-as-code for BigQuery

### Terraform and the google provider

The provider exposes [`google_bigquery_dataset`](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/bigquery_dataset), `google_bigquery_table`, and a three-resource IAM family with meaningfully different semantics: `_iam_policy` (authoritative — replaces the whole policy), `_iam_binding` (authoritative per role), `_iam_member` (non-authoritative — adds one member). Four caveats are load-bearing for a tool that provisions into a **client's existing** project:

1. The IAM resources **cannot be mixed** with `google_bigquery_dataset_access` or the `access` field on the dataset — they fight over the policy.
2. Using any of them **removes authorized-view permissions** from the dataset. If your design uses authorized views (see §4), this is a trap.
3. Legacy `OWNER`/`WRITER`/`READER` are rejected; use `roles/bigquery.dataOwner|dataEditor|dataViewer`.
4. `_iam_policy` cannot coexist with `_binding`/`_member`.

For shared/client-owned projects, `_iam_member` is the only safe choice. The same read-modify-write discipline applies via the API — always use the etag, never a blind `setIamPolicy`.

**Licensing.** HashiCorp moved the Terraform **CLI** to BUSL 1.1 on [2023-08-10](https://www.hashicorp.com/en/blog/hashicorp-adopts-business-source-license), first shipping in v1.6.0. **Providers did not follow** — hashicorp/google is still MPL-2.0 at v7.40.0 (2026-07-14). Internal and CI/CD provisioning is permitted; the carve-out targets competitive offerings that "embed or host" the software. A commercial CLI that ships the Terraform binary to provision on clients' behalf sits close enough to that line to warrant counsel. **[OpenTofu](https://scalr.com/learning-center/what-is-opentofu) removes the question entirely**: MPL-2.0, Linux Foundation, CNCF since April 2025, v1.12.5 as of today, drop-in for the same MPL-licensed provider — and its native state encryption (v1.7) matters if state would contain a client's IAM topology.

The CFT module [`terraform-google-modules/bigquery`](https://github.com/terraform-google-modules/terraform-google-bigquery) (v10.2.1, 2025-10-01) provisions datasets, tables, views, external tables, routines and materialized views, with `authorization`, `data_warehouse`, `scheduled_queries` and `udf` submodules; dataset IAM actually lives in [`terraform-google-iam`](https://github.com/terraform-google-modules/terraform-google-iam/blob/main/modules/bigquery_datasets_iam/README.md). Read it for the resource shapes; don't take the dependency.

### The rest of the field

**Pulumi** is the strongest "IaC in Python" candidate: `pulumi-gcp` and the SDK are Apache 2.0, `gcp.bigquery.DatasetIamPolicy/Binding/Member` mirror Terraform's split, and `preview()` returns a structured diff in-process. Correcting a common assumption: the [Automation API still requires the Pulumi CLI on PATH](https://www.pulumi.com/docs/iac/using-pulumi/automation-api/) — but `PulumiCommand.install()` can download a pinned CLI into `~/.pulumi/versions/`, so your tool bootstraps its own engine rather than making the client install one. Keep it as an escape hatch if scope grows.

**Deployment Manager** is out: [end of support 2026-03-31, new API enablement blocked 2026-06-30, full shutdown 2027-06-30](https://cloud.google.com/deployment-manager/docs/deprecations). Its successor, [Infrastructure Manager](https://cloud.google.com/infrastructure-manager/docs/overview), runs Terraform in ephemeral Cloud Build with Google-managed state and preview — attractive, except it is a GCP service the **client** must enable, which inverts the trust model your tool is trying to simplify. **Config Connector** requires GKE Standard or a paid Config Controller instance; not proportionate.

### The architectural call

**Call the APIs directly.** A dataset plus N IAM members has no dependency graph, so Terraform's diffing engine earns little while its state file costs a lot — something to store, secure, and reconcile against console edits. Direct `google-cloud-bigquery` (v3.42.2) gives you both access models: the legacy dataset ACL via `AccessEntry` (the path that **supports authorized views**) or IAM `get/setIamPolicy` (requires `bigquery.datasets.setIamPolicy`). Re-reading live policy every run makes drift a non-issue by construction.

Satisfy the client-review requirement with a **`--dry-run` diff renderer** — read live policy, compute the change set, render it in plain English, require confirmation. For a five-binding change this is indistinguishable to a reviewer from `terraform plan`. Additionally **emit OpenTofu HCL as an export artifact** for clients who want to own the IaC afterwards. Emitting is cheap; depending is not.

---

## 2. Analytics-engineering scaffolding and the layering convention

**dbt is the standard and is safe to depend on.** Fivetran and dbt Labs [completed their merger 2026-06-01](https://www.fivetran.com/press/fivetran-dbt-labs-complete-merger-to-create-the-data-infrastructure-for-trusted-ai-agents) (announced 2025-10-13). The ELv2 scare has largely resolved: [dbt Core v2.0 brought the Fusion runtime into dbt-core under Apache 2.0](https://docs.getdbt.com/blog/dbt-core-v2-is-here). Nuance: dbt **Core** is Apache 2.0, but the distributed **Fusion binary** still [mixes Apache 2.0, ELv2 and proprietary components](https://github.com/dbt-labs/dbt-fusion/blob/main/LICENSES.md) — invoke it, do not redistribute it. The [`dbt-bigquery` adapter is Apache 2.0](https://github.com/dbt-labs/dbt-adapters/tree/main/dbt-bigquery) and now lives in the `dbt-adapters` monorepo; [the standalone repo is archived](https://github.com/dbt-labs/dbt-bigquery).

### The canonical layering

| dbt layer | Convention | Your name |
|---|---|---|
| Sources (`__sources.yml`) | Declarations only — not a model layer | **raw** |
| [`staging/`](https://docs.getdbt.com/best-practices/how-we-structure/2-staging) | One model per source table, strictly 1:1. Subfolder **per source system** (not per loader, not per business division). Named `stg_[source]__[entity]s.sql` — double underscore, plural. Renaming, casting, light computation only; no joins or aggregations. Materialize as **views**. | **staging** |
| [`intermediate/`](https://docs.getdbt.com/best-practices/how-we-structure/3-intermediate) | `int_` prefix; single-purpose steps (regrain, pivot, fan out, isolate complex logic); not exposed in the production schema. | **clean** |
| [`marts/`](https://docs.getdbt.com/best-practices/how-we-structure/4-marts) | Business-conformed outputs named in plain English by entity (`customers.sql`, `orders.sql`). Table/incremental. Subfolder by department only past ~10 marts. Keep to 4–5 joined concepts. | **analysis** |

Two corrections worth putting in your product docs: the official guide names marts **by entity and does not mandate `fct_`/`dim_` prefixes** (that is community convention); and medallion terminology maps only loosely — bronze/silver/gold ≈ staging/intermediate/marts, but strict "bronze" means raw-as-loaded whereas dbt staging already renames and casts. Expose both vocabularies as labels over one generated structure.

### The scaffolding gap — your opening

[`dbt init`](https://docs.getdbt.com/reference/commands/init) only prompts for a project name and adapter, writes `~/.dbt/profiles.yml`, generates a `.gitignore`, and drops a sample project. **It does not create the staging/intermediate/marts folders.** [`dbt-codegen`](https://github.com/dbt-labs/dbt-codegen) generates source YAML and base-model SQL but **prints to the CLI for copy-paste** rather than writing files; the third-party [`dbt-generator`](https://github.com/tuanchris/dbt-generator) closes that gap in bulk. So "introspect the client's raw tables and write a correctly-structured dbt project to disk" is genuinely unserved by first-party tooling.

### Alternatives

**Dataform** is [a free service — you pay only BigQuery for the queries it runs, plus Cloud Logging](https://cloud.google.com/dataform/pricing). Its [best practices](https://cloud.google.com/dataform/docs/best-practices-repositories) prescribe `definitions/` split into sources (declarations), staging, intermediate and outputs, tagged by stage (`stg`, `int`, `dm`) so a layer runs selectively — structurally identical to dbt. Unlike dbt it is [Terraform-provisionable](https://cloud.google.com/dataform/docs/terraform) via `google_dataform_repository`, and has an [open-source CLI](https://cloud.google.com/dataform/docs/use-dataform-cli). For a BigQuery-only client with no appetite for a Python toolchain, it is the lower-friction target — and materially cheaper than per-client Cloud Composer.

**SQLMesh** is [Apache 2.0 and a Linux Foundation project](https://github.com/TobikoData/sqlmesh), backwards-compatible with dbt projects, offering virtual data environments (pointer-swap dev environments instead of recompute) and pre-run column-level lineage. Because it consumes dbt-shaped projects, supporting it is nearly free once you emit dbt. Tobiko Cloud is contact-sales; **rates could not be verified**.

**Recommendation:** generate a **dbt project** primarily, with **Dataform** as an alternate emitter. Do not invent a layer scheme.

---

## 3. Data ingestion / ETL into BigQuery

**dlt is the right embed for a Python CLI.** It is an [Apache 2.0, always-free library](https://dlthub.com/pricing) — `pip install "dlt[bigquery]"` — with a [first-class BigQuery destination](https://dlthub.com/docs/dlt-ecosystem/destinations/bigquery): service-account, OAuth2 or ADC auth; all write dispositions; GCS staging in Parquet/JSONL; partitioning and multi-column clustering hints via `bigquery_adapter`; and an atomic metadata-preserving replace. Your CLI can generate `pipeline.py` plus `.dlt/secrets.toml` and `.dlt/config.toml` pointed at the client's dataset, at zero marginal cost. The commercial **dltHub** platform [starts at $1,190/month (500 credits, 14-day trial with $30 free usage)](https://dlthub.com/pricing) and gates AI workbench, CDC and Iceberg — irrelevant to you; the OSS library stays Apache 2.0.

**Google-native paths are free and should be the default where they apply.** [BQ Data Transfer Service](https://cloud.google.com/bigquery/docs/dts-introduction) covers Google Ads, GA4, Campaign Manager, DV360, Search Ads 360, Ad Manager, Play, YouTube, Merchant Center, plus third-party Salesforce, ServiceNow, Facebook Ads and HubSpot/Stripe/Shopify (preview), and warehouses/storage including Redshift, Teradata, Oracle, GCS, **Amazon S3** and Azure Blob. [First-party connectors are provided at no cost and all connectors are free during preview; third-party connectors move to consumption-based slot-hour billing as each reaches GA](https://cloud.google.com/blog/products/data-analytics/bigquery-data-transfer-service-enhancements) — **the specific per-slot-hour rate is not published; could not verify**. The [GA4 native export](https://support.google.com/analytics/answer/9358801?hl=en) is free to enable, with daily batch capped at 1M events/day (export pauses if consistently exceeded) and streaming billed at BigQuery streaming rates (~$0.05/GB). Landed data falls under [BigQuery's free tier of 10 GiB storage and 1 TiB queries per month](https://cloud.google.com/bigquery/pricing). Create these via `google-cloud-bigquery-datatransfer`.

**Airbyte** as an optional emitter: [Core self-hosted is free under ELv2, Standard from $10/month, Plus from $500/month on annual terms, with 600+ connectors](https://airbyte.com/pricing). [PyAirbyte](https://github.com/airbytehq/PyAirbyte) packages connectors as a Python library with no server, and [`abctl`](https://docs.airbyte.com/platform/deploying-airbyte/abctl) bootstraps a local install (Docker, 4 CPU / 8 GB recommended, install can take 30 minutes). Third-party sources report Standard credit mechanics of $2.50/credit, ~6 credits per million rows for API sources and 4 credits/GB for DB/file sources ([Integrate.io](https://www.integrate.io/blog/airbyte-cost/)) — **not verifiable on airbyte.com**.

**Fivetran** publishes a genuine free tier: [500,000 MAR/month, 3,500 activation MAR, 5,000 model runs, full 700+ connector library, no base charge](https://www.fivetran.com/pricing), with a $5 base charge per standard connection on paid plans and worked examples such as GA4 at ~$10.99/mo. Since March 2025 [MAR is computed per connector rather than in aggregate](https://fivetran.com/docs/core-concepts/usage-based-pricing), removing bulk discounts. Third-party list rates of ~$500/$667/$1,067 per million MAR by tier ([Weld](https://weld.app/blog/fivetran-pricing)) are **not published by Fivetran; treat as unverified**. Document it as an escape hatch; there is no embeddable OSS surface.

**Meltano** is MIT-licensed and alive ([v4.2.1, 2026-06-16](https://github.com/meltano/meltano)), and its whole config is a generatable `meltano.yml` — but the corporate story churned hard: Meltano Inc. became Arch, [Arch shut down and Matatika acquired the OSS project](https://www.matatika.com/looking-for-arch/). Continuity risk outweighs the benefit when dlt covers the same ground. **Stitch** now sits inside Qlik with sales-gated pricing; the old public $100/month figure circulates in [secondary sources](https://www.integrate.io/blog/stitch-pricing/) but is **not verifiable on the vendor site**. **Datastream** is worth wrapping only for genuine DB CDC ([per-GiB, first 500 GB/month of backfill free](https://cloud.google.com/datastream/pricing)). **Cloud Data Fusion** is the wrong cost shape entirely — instance-hour billing even when idle, and [current 2026 rates could not be verified](https://cloud.google.com/data-fusion/pricing).

---

## 4. GCP provisioning and consultant access to a client project

### The provisioning modules are the wrong altitude

[`terraform-google-project-factory`](https://github.com/terraform-google-modules/terraform-google-project-factory) (v18.3.0, 2026-06-25) creates an opinionated project with Shared VPC, IAM, API enablement and service accounts; its [`project_services` submodule](https://registry.terraform.io/modules/terraform-google-modules/project-factory/google/latest/submodules/project_services) is genuinely useful in isolation if you only need APIs enabled on a project the client already owns. But the [Terraform Example Foundation](https://github.com/terraform-google-modules/terraform-example-foundation) states its audience is "large enterprise organizations with a dedicated platform team," and both it and [Fabric's FAST stages](https://github.com/GoogleCloudPlatform/cloud-foundation-fabric/blob/master/fast/stages/README.md) assume **you own the GCP organization** — which you do not when the data lives in the client's org. Mine Fabric's standalone modules (`bigquery-dataset`, `iam-service-account`, its Dataform repository module); skip the landing zones.

I **could not verify** any Google-published, agency-oriented multi-client onboarding framework for GCP. The multi-client pattern is a convention you build (one module instantiated from per-client YAML), not a product you install.

### How consultants actually get access — codify this

**Least-privilege role pairing.** Per [BigQuery IAM roles](https://cloud.google.com/bigquery/docs/access-control): `roles/bigquery.dataViewer` reads data but **cannot run queries**; `roles/bigquery.jobUser` runs jobs but grants **no** data access. The working combination is **`bigquery.jobUser` at project level + `bigquery.dataViewer`/`dataEditor` scoped to the specific datasets**. This split is the single most common source of confusing "permission denied" errors, and automating it correctly is real value. Avoid `bigquery.admin`, and note that `roles/resourcemanager.projectIamAdmin` (which grants `setIamPolicy`) is effectively a privilege-escalation primitive a consultant should not hold.

**The blocker you will hit on most modern clients.** The org policy constraint [`constraints/iam.allowedPolicyMemberDomains`](https://cloud.google.com/organization-policy/restrict-domains) blocks any IAM binding to a principal outside allowed domains — and **for organizations created on or after 2024-05-03 it is enforced by default with the org's own domain as the only allowed value.** Granting `consultant@your-domain.com` therefore *fails out of the box* at most modern clients until an org admin amends the policy (add your Workspace customer ID, or override at folder/project level). Newer equivalents are the `iam.managed.allowedPolicyMembers` managed constraint and custom policies on `iam.googleapis.com/AllowPolicy`. Your wizard should detect this failure mode and your generated authorization doc should carry the exact remediation. **This single item probably justifies the product.**

**No keys — impersonation.** Google states plainly that service account keys should be avoided where possible, citing non-repudiation: audit logs cannot tell who used a key ([best practices](https://cloud.google.com/iam/docs/best-practices-service-accounts)), and recommends enforcing the `iam.disableServiceAccountKeyCreation` org policy — which many mature clients do, meaning any key-based workflow simply will not onboard. The supported pattern is [service account impersonation](https://cloud.google.com/iam/docs/service-account-impersonation): the client creates a service account in *their* project, grants it the BigQuery roles, and grants your identity **`roles/iam.serviceAccountTokenCreator`** on that service account. Every action then attributes to your human identity. [Workload Identity Federation](https://cloud.google.com/iam/docs/workload-identity-federation) is the keyless equivalent for CI/automation running outside GCP.

**Cross-project service accounts: don't.** `iam.disableCrossProjectServiceAccountUsage` is **enforced by default** and configurable **only at project level**; disabling it also adds a project lien preventing deletion ([restrict service accounts](https://cloud.google.com/organization-policy/restrict-service-accounts)). Put the service account in the client's project and impersonate into it.

**Domain-wide delegation is not this.** DWD grants an app access to **Google Workspace user data** (Gmail, Drive, Calendar) without user consent, configured in the client's Admin console; Google's own guidance is to use it "only when you have a critical business case that requires an app to bypass user consent," citing privilege-escalation and lateral-movement risk ([best practices](https://knowledge.workspace.google.com/admin/apps/domain-wide-delegation-best-practices)). Even where a BigQuery OAuth scope can technically be delegated, Cloud IAM still gates everything, so it buys nothing over a direct grant. Explicitly exclude it from your generated docs — asking a client for DWD to reach BigQuery is both unnecessary and alarming. (Note the one exception in this document: the Looker Studio *API* does require domain-wide delegation, per §5.)

**Partner/reseller status changes who bills, not who can query.** The Partner Sales Console exposes Cloud Reseller Administrator/Viewer roles over customers, subscriptions and offers ([docs](https://support.google.com/channelservices/answer/9805524)); Google **Workspace** resellers do get delegated admin into customer tenants ([docs](https://support.google.com/channelservices/answer/9749959)). I **could not verify** any equivalent delegated-admin path giving a GCP partner technical IAM access to a customer's projects.

**BigQuery-native sharing often beats project IAM** for read-only access: [authorized views](https://cloud.google.com/bigquery/docs/authorized-views) let a view read a source dataset the querying user cannot access (the view must live in a **different dataset** than its source, both in the same regional location); [authorized datasets](https://cloud.google.com/bigquery/docs/authorized-datasets) authorize a whole dataset at once (ACL caps at 2,500 authorized resources); [BigQuery sharing, formerly Analytics Hub](https://cloud.google.com/bigquery/docs/analytics-hub-introduction) creates a read-only *linked dataset* in the subscriber's project — worth it only when publishing to multiple consumers. **Caution:** as noted in §1, Terraform's dataset IAM resources strip authorized-view permissions, which is another argument for the direct-API path.

**Recommended onboarding ask, in order:** (1) client creates a dedicated service account in their project; (2) grants it `bigquery.jobUser` at project + `bigquery.dataViewer`/`dataEditor` on named datasets; (3) grants your identity `roles/iam.serviceAccountTokenCreator` on that SA; (4) confirms domain-restricted sharing permits your domain; (5) WIF for CI. No keys, no owner, no DWD. **This ordered list is the spec for your generated client-facing document.**

I **could not verify** the existence of a dedicated Google "consultant access" runbook; the closest official material is [Manage access to projects, folders, and organizations](https://cloud.google.com/iam/docs/granting-changing-revoking-access) and the Marketplace-oriented [Granting service accounts access to your projects](https://cloud.google.com/marketplace/docs/grant-service-account-access), which does tell customers to check domain restriction and cross-project SA policy before granting a vendor access.

---

## 5. Looker Studio / Looker templating

### The Linking API is the only creation path — and it is URL-only

The [Linking API](https://developers.google.com/looker-studio/integrate/linking-api) constructs `https://lookerstudio.google.com/reporting/create?...`; the user's browser does the work. **No server-side call, no returned report ID, no headless creation** — a signed-in human must land on the URL. Parameters fall into three families: control (`c.reportId` for the template, `c.mode`, `c.pageId`, `c.explain`), report (`r.reportName`, `r.measurementId`), and data source (`ds.connector`, `ds.datasourceName`, `ds.refreshFields`, plus connector keys like `projectId`/`datasetId`). Supported connectors include **BigQuery (TABLE and CUSTOM_QUERY)**, Cloud Spanner, Google Analytics, Sheets, GCS, Search Console, Looker and Community Connectors.

The critical semantic: when `ds.connector` **is set**, the template's data-source configuration is replaced *in its entirety* and every required field must be supplied; when it is **not set**, the template fills the gaps. So parameterized data sources against a template report is exactly the supported use case — "one click, get your own copy pointed at your own BigQuery dataset." Constraints: users need at least view access to the template and to the underlying data; the connector must support Linking API configuration; existing permissions are not altered; and layout, charts, calculated fields and theming can come *only* from the template. Precedent worth copying: Google's own Meridian ships a Python URL generator, [`scenarioplanner.linkingapi.url_generator`](https://developers.google.com/meridian/reference/api/scenarioplanner/linkingapi/url_generator).

### There *is* a Looker Studio API — but not the one you'd want

Correcting a common assumption: a [Looker Studio API](https://developers.google.com/looker-studio/integrate/api) exists, but its [reference](https://developers.google.com/looker-studio/integrate/api/reference) exposes only `assets:search`, `permissions.get`, `permissions.patch`, `permissions:addMembers` and `permissions:revokeAllPermissions` — **no create, update or delete for reports**, and "deeper metadata like filters, sections, and dimensions within a report cannot be retrieved." It is gated to organizations with Google Workspace or Cloud Identity and requires app registration plus admin authorization via domain-wide delegation.

The accurate framing for your product docs: **asset discovery and sharing/permissions can be automated; report content cannot.** That is still useful — your tool can programmatically grant the client access to a freshly created report — but creation routes through the Linking API URL.

**Embedding** is plain iframe (`File → Embed report`), with access governed entirely by sharing settings and **no signed/secure embed with a server-minted token** the way enterprise Looker has ([docs](https://cloud.google.com/looker/docs/studio/embed-a-report)). Fine for logged-in client portals; a dead end for anonymous white-label embedding.

**Manual copy** (`⋮ → Make a copy`) prompts for replacement data sources, and [a copy of the data source itself is not created](https://cloud.google.com/looker/docs/studio/copy-a-report) — mismatched schemas break charts. The discipline this implies matters for your generator: **your generated datasets must present identical field names per template**, or copies break.

### Pricing

Base Looker Studio is free. Pro is widely reported at **$9 per user per month** ([Whatagraph](https://whatagraph.com/blog/articles/google-data-studio-pricing)), but **that figure could not be verified on any Google-owned page** — Google's docs defer to a marketing page. Google *does* confirm the structurally important part: you are [billed monthly for the number of Pro licences whether used or not, and every subscription is associated with one and only one Google Cloud project](https://cloud.google.com/looker/docs/studio/looker-studio-pro-subscription-overview). For a consultant running project-per-client, that per-project binding is the cost landmine — surface it in the generated documentation so the client decides knowingly.

**Looker (enterprise) is a different product.** All three editions — Standard, Enterprise, Embed — are ["call sales," annual commitment, no published price](https://cloud.google.com/looker/pricing), differentiated by API quotas. It has the real API 4.0 and an [MIT-licensed `looker-sdk`](https://pypi.org/project/looker-sdk/), plus Looker Blocks in the [Marketplace](https://cloud.google.com/looker/docs/marketplace). The irony is worth stating: **Looker has the API that Looker Studio lacks**, and is priced out of reach for SMB consulting.

### Open-source templating

**Essentially nothing mature exists** — OSS repos in this space are template *galleries*, not generators. Given the API surface above, a general report-structure builder is not possible; a typed **Linking-API template generator** is, and is a defensible gap.

---

## 6. Directly competing products

The discriminator that matters is **who owns the warehouse.**

**[Weld](https://weld.app/pricing) is the closest thing to a direct competitor** — Basic $99/mo (5M MAR), Premium $389/mo, Business $959/mo, Enterprise custom, with dbt and orchestration from Premium, and it will "set up and manage a new BigQuery Data Warehouse on Google Cloud." It even runs a [partner program for digital agencies and data consultancies](https://weld.app/partners). But its managed BigQuery is deliberately a ramp: free to 1 TB storage / 5 TB queries per month, after which you migrate to your own project, and **[it cannot connect to external BI tools](https://weld.app/docs/destinations/weld-managed-bigquery)** — which disqualifies it for the Looker Studio workflow. Study it hardest; it proves both the demand and the gap.

**[Mozart Data](https://www.mozartdata.com/pricing)** (Free; Concerto $1,200/mo + $1,000 setup; Symphony $3,000; Opera $6,000) is a genuinely turnkey stack with dbt Core — but on **Snowflake, not BigQuery**. **[Keboola](https://www.keboola.com/pricing)** is free at $0 for 60 minutes/month then $0.14/minute, with BigQuery backends on Enterprise only; notably it is [consultant-friendly, allowing multiple free projects for different companies](https://www.keboola.com/pricing). **[Y42](https://www.y42.com/pricing)** ($500/mo Business, ingestion from $15/M rows) runs dbt Core and orchestration on your own BigQuery but provisions nothing and ships no BI. **[Estuary](https://estuary.dev/pricing)** (free 10 GB/mo, then $0.50/GB + $100/mo per connector), **[Paradime](https://www.paradime.io/pricing)** ($20–$84/user/mo IDE), **[Orchestra](https://www.getorchestra.io/pricing)** (free 1 user; $150/user/mo Scale-Up), **[Rivery](https://rivery.io/pricing/)** ($0.90/BDU, [acquired by Boomi Dec 2024](https://boomi.com/resources/resources-library/boomi-acquires-rivery-data-management/)), **[Portable](https://portable.io/pricing)** ($1,800–$4,200/mo) and **[Datacoves](https://datacoves.com/pricing)** (contact sales) are all components to wrap, not competitors. **5X (5x.co) pricing could not be verified** — the pricing page 404'd.

**Two recollections corrected.** "Modern Data Stack in a Box with DuckDB" is **not a dbt Labs post** — it is a guest post on the [DuckDB blog, 2022-10-12](https://duckdb.org/2022/10/12/modern-data-stack-in-a-box), covering DuckDB + Meltano + dbt + Superset, with **no BigQuery**. And a Google **"analytics-as-code" / "data-stack-in-a-box"** repo **does not exist** — an org-scoped GitHub search of GoogleCloudPlatform returns zero results.

What does exist and is worth mining: [terraform-google-dbt-composer-blueprint](https://github.com/GoogleCloudPlatform/terraform-google-dbt-composer-blueprint) — Composer + dbt + BigQuery, and it **ships a Looker Studio dashboard template** (stale since Jan 2024, but the IAM wiring is instructive); [terraform-google-analytics-lakehouse](https://github.com/GoogleCloudPlatform/terraform-google-analytics-lakehouse) (far too heavy); and community portfolio repos such as [tuanchris/modern-data-stack](https://github.com/tuanchris/modern-data-stack) and [Stephen137/end_to_end_data_pipeline](https://github.com/Stephen137/end_to_end_data_pipeline). All are references, none is a parameterized, per-client product, and none concerns itself with consultant access.

**Marketing connectors are complements, not competitors**, and worth naming in your generated documentation as the recommended route for non-Google ad data: [Windsor.ai](https://windsor.ai/pricing/) is the only one with transparent per-client BigQuery math (free tier; $23/$118/$299/$598 monthly, $19/$99/$249/$499 annual, warehouse destinations on **all** tiers); [Supermetrics](https://supermetrics.com/pricing) is $55/$222 per month with [BigQuery gated behind a sales contact](https://supermetrics.com/pricing/bigquery); [Funnel.io](https://funnel.io/pricing) starts at $300/mo with exports only from $600.

### Where nothing comparable exists

Two clear whitespaces. **(1)** No product does agency-native, per-client **BigQuery provisioning in the client's own project** with real dbt + BI that isn't a capped vendor sandbox. **(2)** No one has built programmatic Looker Studio dashboard generation, though the Linking API makes it possible and Google's own Meridian wrapper proves the pattern. Everything else surveyed is a component to wrap.

---

## Confidence and open questions

**High confidence — verified against primary/vendor sources:**
- Deployment Manager's EOS/shutdown dates; Terraform CLI BUSL vs. providers remaining MPL-2.0; OpenTofu's licence, governance and current version; CDKTF's deprecation.
- Terraform BigQuery IAM resource semantics, including the authorized-view stripping caveat.
- dbt's staging/intermediate/marts convention and `dbt init`'s failure to scaffold it; dbt Core v2.0's Apache 2.0 relicensing; the Fivetran/dbt Labs merger.
- Dataform being a free service with the same four-stage convention and Terraform provisioning.
- Looker Studio: the Linking API's parameters and browser-only nature; the existence of an API limited to asset search + permissions; Pro's per-project subscription binding; Looker's contact-sales pricing.
- `iam.allowedPolicyMemberDomains` default-on for orgs created on/after 2024-05-03; Google's key-avoidance and impersonation guidance; `iam.disableCrossProjectServiceAccountUsage` enforced by default; DWD's Workspace-only scope.
- BQ DTS free for first-party connectors; GA4 export free with a 1M events/day daily-batch cap; dlt's Apache 2.0 licence and BigQuery destination features; Fivetran's 500k-MAR free tier; Airbyte's published tiers; Weld/Mozart/Keboola/Y42 published pricing.

**Medium confidence — sourced but from secondary analyses or fast-moving pages; re-verify before quoting to a client:**
- Looker Studio Pro at $9/user/project/month (strong third-party consensus, no Google page).
- Fivetran's per-million-MAR list rates; Airbyte's per-credit mechanics; Stitch's ~$100/mo tier; Dataslayer's tiers (vendor page shows a display inconsistency).
- dbt Cloud's Starter tier at $100/seat/month.
- Meltano's maintenance health under Matatika.

**Could not verify — open questions:**
1. **Third-party BQ Data Transfer Service slot-hour rates** post-GA. Material if you provision non-Google DTS connectors on a client's behalf.
2. **Infrastructure Manager pricing** — the overview page carries none.
3. **Cloud Data Fusion's current 2026 rates** — pricing page did not render.
4. **Tobiko Cloud pricing** and **5X pricing** — contact-sales / page 404.
5. **Any Google Cloud Partner/reseller delegated-admin path for GCP** analogous to the Workspace reseller console. Nothing found; assumed not to exist.
6. **Whether the dbt Fusion binary's mixed licensing constrains a commercial tool that merely shells out to it.** Safe reading: invoking is fine, redistributing is not — but get a proper licence read before any paid distribution.
7. **Whether the CFT `terraform-google-bigquery` module's dormancy since 2025-10-01** reflects stability or lapsed maintenance.
8. **Whether any maintained OSS Looker Studio templating tool exists** beyond galleries. Extensive search found none.
