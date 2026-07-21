# Python against Google Cloud / BigQuery — Capabilities, Gaps, and Workarounds

Research note for the **BigQuery-Looker Analytics Workflow** product.
Researched **2026-07-21**. All library versions are the latest published on PyPI as of that date.

---

## Bottom line

- **Everything inside a project is scriptable from Python.** Datasets, tables, views, routines, load jobs, IAM bindings on projects/datasets/tables, API enablement, and BigQuery Data Transfer configs all have first-party Python clients. The wizard can do the whole BigQuery layer without shelling out.
- **Everything *around* a project is where the gaps are.** Project creation is possible but constrained; **billing-account linking, organization policy, OAuth consent-screen configuration, and quota increases are the hard edges** — they need a human with rights the consultant usually will not have in a client org.
- **Looker Studio is effectively not provisionable from Python.** There is no API to create a report or a data source. The only supported programmatic path is the **[Linking API](https://developers.google.com/looker-studio/integrate/linking-api)** — a *URL* the user clicks, which opens a pre-configured copy of a template report. Design the product around emitting that URL, not around an API call.
- **Looker (Google Cloud core) is a different, paid product** requiring an annual contract and per-edition quota; instance creation is console/gcloud/Terraform and takes ~60 minutes. Treat it as out of scope unless a client already owns one.
- **Do not ship service-account key files.** Google's own ranking puts SA keys *last* and says "avoid using service account keys whenever possible" ([IAM best practices](https://docs.cloud.google.com/iam/docs/best-practices-service-accounts)). Use **ADC via user OAuth** for the consultant's own laptop and **service-account impersonation** for client-owned projects.
- **Dataset location is immutable** — "After a dataset is created, its location cannot be changed" ([datasets docs](https://docs.cloud.google.com/bigquery/docs/datasets)). Location is a one-shot wizard decision; getting it wrong means recreate + copy.
- **Batch load jobs are free and the right default** for a local-ETL-then-load workflow; the binding constraint is **1,500 loads per table per day** ([batch loading](https://docs.cloud.google.com/bigquery/docs/batch-loading-data)), which no realistic consulting workload approaches.
- **Build a pre-flight permission check as a first-class feature.** Every gap below fails at *runtime* with a 403. Probing `testIamPermissions` and the enabled-services list up front, then emitting a copy-paste `gcloud` script for the client admin, converts most gaps from blockers into a handoff step.

---

## 1. Client libraries — which package for what

All are first-party Google packages published under the `gcloudpypi` account. Versions verified against PyPI on 2026-07-21.

| Concern | PyPI package | Version (2026-07-21) | Import root | Notes |
|---|---|---|---|---|
| BigQuery datasets / tables / views / routines / jobs | `google-cloud-bigquery` | **3.42.2** (2026-07-08) ([PyPI](https://pypi.org/project/google-cloud-bigquery/)) | `google.cloud.bigquery` | The workhorse. Python >= 3.10. |
| GCP projects, folders, org (Cloud Resource Manager v3) | `google-cloud-resource-manager` | **1.18.0** (2026-06-22) ([PyPI](https://pypi.org/project/google-cloud-resource-manager/)) | `google.cloud.resourcemanager_v3` | Project create/get/list + project-level IAM policy. |
| Enabling / disabling APIs (Service Usage) | `google-cloud-service-usage` | **1.17.0** (2026-06-03) ([PyPI](https://pypi.org/project/google-cloud-service-usage/)) | `google.cloud.service_usage_v1` | `services.enable`, `services.batchEnable`. |
| Billing accounts & project↔billing linkage | `google-cloud-billing` | **1.20.0** ([PyPI](https://pypi.org/pypi/google-cloud-billing/json)) | `google.cloud.billing_v1` | The API exists; the *permissions* are the gap (§3). |
| BigQuery Data Transfer Service / scheduled queries | `google-cloud-bigquery-datatransfer` | **3.23.0** (2026-06-03) ([PyPI](https://pypi.org/pypi/google-cloud-bigquery-datatransfer/json)) | `google.cloud.bigquery_datatransfer_v1` | `DataTransferServiceClient.create_transfer_config`. |
| BigQuery Storage Read + Write API | `google-cloud-bigquery-storage` | **2.39.0** ([PyPI](https://pypi.org/pypi/google-cloud-bigquery-storage/json)) | `google.cloud.bigquery_storage_v1` | Low-level gRPC wrapper; see §5. |
| IAM service accounts, roles, WIF pools | `google-cloud-iam` | **2.24.0** ([PyPI](https://pypi.org/pypi/google-cloud-iam/json)) | `google.cloud.iam_admin_v1` | Managing SAs/custom roles — **not** the same as binding a role to a resource. |
| Staging files for loads | `google-cloud-storage` | **3.13.0** ([PyPI](https://pypi.org/pypi/google-cloud-storage/json)) | `google.cloud.storage` | Needed for >100 MB loads (§5). |
| Auth primitives (ADC, impersonation, WIF) | `google-auth` | **2.56.0** ([PyPI](https://pypi.org/pypi/google-auth/json)) | `google.auth` | Transitive dep of everything above. |
| Installed-app / user OAuth flow | `google-auth-oauthlib` | **1.4.0** ([PyPI](https://pypi.org/pypi/google-auth-oauthlib/json)) | `google_auth_oauthlib.flow` | `InstalledAppFlow` for the desktop consent flow. |
| Any API with no hand-written client (e.g. Looker Studio assets, Looker Core admin) | `google-api-python-client` | **2.198.0** ([PyPI](https://pypi.org/pypi/google-api-python-client/json)) | `googleapiclient.discovery` | Discovery-based fallback. Officially **"in maintenance mode"** — critical bugs/security only. |
| pandas dtype bridge for BigQuery types | `db-dtypes` | **1.7.1** ([PyPI](https://pypi.org/pypi/db-dtypes/json)) | `db_dtypes` | Required by the `pandas` extra. |

### Important distinction: two different "IAM" surfaces

These are constantly confused and it matters for the design:

- **`google-cloud-iam`** manages *identities* — creating service accounts, keys, custom roles, WIF pools.
- **Binding a role to a resource** is done on the **resource's own client**, not on an IAM client:
  - Project-level → `resourcemanager_v3.ProjectsClient.get_iam_policy` / `set_iam_policy`
  - BigQuery dataset-level → `bigquery.Dataset.access_entries` (a list of `AccessEntry`, set via `Client.update_dataset`) — this is a *BigQuery-native* ACL model, not the generic IAM policy shape
  - BigQuery table/view-level → `bigquery.Client.get_iam_policy` / `set_iam_policy` on a `Table`

The generic pattern is **read-modify-write with an etag**: "IAM compares the `etag` value in the request with the existing `etag`, and only writes the allow policy if the values match," and you must **not** strip the etag, because "setting a new allow policy permanently overwrites the existing allow policy on the resource" ([granting/changing/revoking access](https://docs.cloud.google.com/iam/docs/granting-changing-revoking-access)). Granting project roles needs `roles/resourcemanager.projectIamAdmin` or `roles/iam.securityAdmin`.

### BigQuery client — confirmed surface

The [3.42.2 reference](https://docs.cloud.google.com/python/docs/reference/bigquery/latest) confirms `Client.create_dataset`, `create_table`, `create_routine`, `load_table_from_dataframe`, and the `Dataset` / `Table` / `Routine` / `AccessEntry` / `LoadJob` / `QueryJob` classes. **Views are created as a `Table` with `view_query` set** — there is no separate `create_view`. Materialized views likewise use `Table.mview_query`. Stored procedures and UDFs are `Routine` objects.

Install extras matter: `pip install "google-cloud-bigquery[pandas,bqstorage]"` — the `pandas` extra pulls `db-dtypes`; `bqstorage` enables fast `to_dataframe()` reads.

### Enabling APIs

`serviceusage.services.enable` permission, in `roles/serviceusage.serviceUsageAdmin`. **Batch enable is capped at 20 services per call** ([enable/disable services](https://docs.cloud.google.com/service-usage/docs/enable-disable)). The Service Usage API must itself be enabled on the *calling* project first — a chicken-and-egg that is normally resolved by `gcloud services enable` once, by hand.

---

## 2. Authentication from Python

Google's own ordering, most to least secure ([authentication overview](https://docs.cloud.google.com/docs/authentication)):

1. Attached user-managed service account + ADC (on-GCP workloads)
2. **Service account impersonation**
3. **Workload Identity Federation**
4. Default service account
5. **Service account keys** — last, and explicitly discouraged

| Method | How, in Python | Fit for this product |
|---|---|---|
| **ADC via user credentials** | `gcloud auth application-default login`, then `google.auth.default()`. Client libraries pick it up with no code. | ✅ **Primary for (a) the consultant's own project.** Zero secrets on disk beyond the ADC file; acts as the consultant, so audit logs name a human. |
| **Installed-app OAuth** | `google_auth_oauthlib.flow.InstalledAppFlow.run_local_server()` with your own OAuth client ID. | ✅ Use **if you don't want to require gcloud**. Cost: you must own and configure an OAuth client + consent screen (§3), and BigQuery/CRM scopes are *sensitive*, so a public app needs verification. For a consultant-internal tool, keep the consent screen **Internal** to the Workspace org and skip verification. |
| **Service account + JSON key** | `service_account.Credentials.from_service_account_file()` | ❌ **Avoid.** "We recommend that you avoid using service account keys whenever possible." Key auth creates a **non-repudiation** problem: "if the service account is authenticated with a service account key, there is no reliable way to tell who used the key." Org policy blocks key creation **by default for organizations created after 2024-05-03** ([best practices](https://docs.cloud.google.com/iam/docs/best-practices-service-accounts)) — a client org may simply refuse to issue one. |
| **Service account impersonation** | `gcloud auth application-default login --impersonate-service-account SA_EMAIL`, or in-process `google.auth.impersonated_credentials.Credentials(source_credentials=..., target_principal=...)`. Requires `roles/iam.serviceAccountTokenCreator` on the target SA. ([impersonation docs](https://docs.cloud.google.com/docs/authentication/use-service-account-impersonation)) | ✅ **Primary for (b) client-owned projects.** The client creates one SA with exactly the roles the tool needs, grants the consultant Token Creator on it, and revokes that one grant at engagement end. Audit logs record *both* the human and the SA. No secret ever leaves the client's project. |
| **Workload Identity Federation** | `google.auth.identity_pool` / `external_account` creds from a JSON config; no key file. | ⚠️ Right answer for **CI or a hosted runner** (GitHub Actions, another cloud). Overkill for an interactive laptop wizard — WIF exists to replace keys for *workloads*, not for a human at a terminal. Keep it as a documented option for a future scheduled-run mode. |

### Recommended posture

- **(a) Consultant's own project:** ADC user credentials. Wizard detects missing ADC and prints the exact `gcloud auth application-default login` command rather than failing.
- **(b) Client-owned project:** impersonation of a client-created SA. Ship a **client-admin bootstrap script** (§6) that creates the SA, grants it the needed project roles, and grants the consultant Token Creator — one copy-paste, one revoke at the end.

### Two traps to handle explicitly

- **Quota project / billing for API calls.** User ADC credentials need a quota project set (`gcloud auth application-default set-quota-project`) or some APIs return a `USER_PROJECT_DENIED`-class error. Detect and instruct.
- **gcloud's own auth is separate from ADC.** "The gcloud CLI itself doesn't use ADC to access Google Cloud resources" ([ADC setup](https://docs.cloud.google.com/docs/authentication/provide-credentials-adc)). If the product shells out to gcloud for any gap, the user needs *both* `gcloud auth login` and `gcloud auth application-default login`. This surprises people; say it in the README.

---

## 3. Gaps — what Python cannot do

| # | Gap | Reality | Who must act |
|---|---|---|---|
| G1 | **Linking a billing account to a project** | The Billing API *has* `updateBillingInfo`, and project creation explicitly "doesn't associate it automatically with a billing account" ([project docs](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects)). The blocker is permission: you need `billing.resourceAssociations.create` **on the billing account** (Billing Account User/Admin) *plus* `resourcemanager.projects.createBillingAssignment` on the project ([modify project billing](https://docs.cloud.google.com/billing/docs/how-to/modify-project)). A contractor is essentially never a Billing Account User in a client org. | Client billing admin |
| G2 | **Creating a project** | Possible via Resource Manager, but: needs `roles/resourcemanager.projectCreator`; **"Service accounts are not allowed to create projects outside of an organization resource and must specify the parent resource"**; and project count is quota-limited, with soft-deleted projects still counting for 30 days ([project docs](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects)). | Consultant (own org) ✅ / client admin ❌ |
| G3 | **Organization policy** | Set at org/folder/project by an org policy administrator ([org policy overview](https://docs.cloud.google.com/resource-manager/docs/organization-policy/overview)). An API exists, but a contractor will not hold the role. Relevant because a client org policy may block SA key creation, restrict resource locations (breaking your dataset-location choice), or restrict domain sharing (breaking the Looker Studio share step). | Client org admin |
| G4 | **OAuth consent screen configuration & app verification** | Not meaningfully automatable. Consent-screen setup is a console workflow ([configure OAuth consent](https://developers.google.com/workspace/guides/configure-oauth-consent)); app verification for sensitive scopes is a **manual Google review** ([verification](https://support.google.com/cloud/answer/13461325)). The IAP OAuth Admin APIs — the one programmatic brand-creation path that existed — **were shut down in March 2026** ([IAP programmatic OAuth clients](https://docs.cloud.google.com/iap/docs/programmatic-oauth-clients)). | Consultant, once, by hand |
| G5 | **A user consenting to OAuth scopes** | By definition interactive. `InstalledAppFlow` opens a browser; it cannot be headless. | End user |
| G6 | **Looker Studio report / data source creation** | **No API.** The Looker Studio API only supports `assets:search` for finding and managing *existing* assets and cannot create reports or data sources ([Looker Studio API](https://developers.google.com/looker-studio/integrate/api)). See §4. | User, via a Linking API URL |
| G7 | **Looker (Google Cloud core) instance creation** | Requires "a completed annual contract with Google Cloud Sales," per-edition project quota, and ~60 minutes to provision; console/gcloud/Terraform ([create a Looker Core instance](https://docs.cloud.google.com/looker/docs/looker-core-instance-create)). Editions cannot be changed after creation. | Client procurement + admin |
| G8 | **Granting a principal access to a project you don't administer** | Requires `resourcemanager.projects.setIamPolicy` — i.e. Project IAM Admin ([IAM docs](https://docs.cloud.google.com/iam/docs/granting-changing-revoking-access)). If the consultant only holds BigQuery roles, no amount of Python helps. | Client project admin |
| G9 | **Enabling the BigQuery API on a fresh project** | Technically scriptable (`services.enable`), but needs `roles/serviceusage.serviceUsageAdmin`, and the **Service Usage API itself must already be enabled** on the calling project ([enable/disable](https://docs.cloud.google.com/service-usage/docs/enable-disable)). On a brand-new project this is the first bootstrap step and is usually done by hand or by gcloud. Batch capped at 20 services. | Consultant or client admin, once |
| G10 | **Quota increases** | Console, `gcloud beta quotas preferences`, or the **Cloud Quotas API** — so partly programmatic — but needs `roles/servicemanagement.quotaAdmin`, is mostly project-level only, and **requests go to human review with an email decision** ([request an increase](https://docs.cloud.google.com/docs/quotas/help/request_increase)). Never assume synchronous success. | Client admin + Google review |
| G11 | **Changing a dataset's location** | Not a permission gap — an outright impossibility. "After a dataset is created, its location cannot be changed" ([datasets](https://docs.cloud.google.com/bigquery/docs/datasets)). Copy jobs also require source and destination to be co-located. | Nobody — recreate |
| G12 | **Workspace-level admin** (creating users, groups, domain-wide delegation) | Admin SDK, separate consent, super-admin only. Out of reach for a contractor. | Client Workspace super admin |

---

## 4. Looker Studio vs Looker (Google Cloud core)

These share a brand and nothing else. Getting this wrong will mis-scope the product.

| | **Looker Studio** | **Looker (Google Cloud core)** |
|---|---|---|
| What it is | Free, self-serve dashboarding, associated with a Google account / Workspace | Enterprise BI platform with LookML semantic modeling, deployed as a GCP-managed instance |
| Cost | Free (Pro tier exists) | **Annual contract with Google Cloud Sales**, per-edition (Standard / Enterprise / Embed) |
| Provisioning | Nothing to provision | ~60 min instance creation; needs project quota per edition; **edition is fixed at creation** ([docs](https://docs.cloud.google.com/looker/docs/looker-core-instance-create)) |
| Management API | `datastudio.googleapis.com` — **search/manage existing assets only** ([docs](https://developers.google.com/looker-studio/integrate/api)) | Looker REST API 4.0 (dashboards, looks, users, connections) — full CRUD |
| Python client | **None official.** Use `google-api-python-client` discovery against `datastudio.googleapis.com/v1`. | **`looker-sdk` 26.12.0** ([PyPI](https://pypi.org/pypi/looker-sdk/json)) — `looker_sdk.init40()` |
| Instance-provisioning Python client | n/a | **No `google-cloud-looker` package exists on PyPI** (verified 404, 2026-07-21). Use discovery against `looker.googleapis.com`, gcloud, or Terraform. |

### What actually exists for Looker Studio automation

**The Linking API is the whole story.** It is a **URL format, not a REST API** — the [official docs](https://developers.google.com/looker-studio/integrate/linking-api) confirm there is no REST interface for it. Shape:

```
https://lookerstudio.google.com/reporting/create?<params>
```

Parameter families:

- **Control** — `c.reportId` (the template report to copy; omit for blank), `c.pageId`, `c.mode` (`view`/`edit`), `c.explain` (debug dialog)
- **Report** — `r.reportName`, `r.measurementId`, `r.keepMeasurementId`
- **Data source** — `ds.<alias>.datasourceName`, `ds.<alias>.connector`, `ds.<alias>.connectorParameters`, `ds.<alias>.refreshFields`. For BigQuery: `ds.<alias>.projectId`, `ds.<alias>.datasetId`, `ds.<alias>.tableId`, `ds.<alias>.type` (`TABLE` or `CUSTOM_QUERY`)

Two behaviors worth designing around:

- If you **set `ds.<alias>.connector`**, the data source config is *replaced* wholesale and you must supply every required connector parameter. If you **omit it**, the template's config is kept and you override only what you name. Omitting is the safer default for a template-driven product.
- The link **"doesn't alter existing data access, sharing settings or the original report template and data source configurations."** The user lands on an unsaved report and must click **"Edit and share"** to own a copy.

Requirements: the user needs **at minimum view access to the template report** and access to the underlying BigQuery data. Add `/embed/` to the path for iframe embedding.

**Design implication for BQL:** the product should ship a **curated template report** (owned by the consultancy, shared appropriately), and the wizard's final step should emit a Linking API URL pointed at the freshly-created `analysis` dataset — plus a note that the client must click "Edit and share" once. This is the maximum automation available; there is no path to "create the dashboard for them."

---

## 5. BigQuery limits and quotas relevant to provision-then-load

⚠️ **The canonical [Quotas and limits page](https://docs.cloud.google.com/bigquery/quotas) would not render for automated fetching during this research.** Figures below come from adjacent official pages where possible; anything not directly confirmed is flagged in §7 and **must be re-checked against that page before it becomes a hard-coded assumption in code.**

### Structural limits

| Item | Value | Source |
|---|---|---|
| Dataset name | Up to **1,024 characters**; letters, numbers, underscores only; **no hyphens, spaces, `&`, `@`, `%`**; case-sensitive; unique per project | [datasets](https://docs.cloud.google.com/bigquery/docs/datasets) |
| Dataset location | **Set at creation, immutable thereafter** | [datasets](https://docs.cloud.google.com/bigquery/docs/datasets) |
| Cross-location | Every dataset in a job must match the job location; a single-region does **not** match the multi-region containing it; mismatches become "global queries" | [locations](https://docs.cloud.google.com/bigquery/docs/locations) |
| Table copy | Source and destination datasets must be **in the same location** | [datasets](https://docs.cloud.google.com/bigquery/docs/datasets) |
| Tables per dataset | No documented hard cap, but **API enumeration slows near 50,000 tables** and the console **displays at most 50,000 per dataset** | [tables intro](https://docs.cloud.google.com/bigquery/docs/tables-intro) |
| Labels | **64 per resource**; key 1–63 chars, value 0–63 chars; lowercase letters, digits, `_`, `-` only; key must start with a lowercase/international letter; supported on **datasets, tables, views, reservations** | [labels intro](https://docs.cloud.google.com/bigquery/docs/labels-intro) |
| Labels + Storage Write API | **You cannot apply BigQuery labels when ingesting via the Storage Write API** | [labels intro](https://docs.cloud.google.com/bigquery/docs/labels-intro) |

**Naming consequence for the product:** a four-layer convention must use underscores — `acme_raw`, `acme_staging`, `acme_clean`, `acme_analysis`. Hyphens are legal in *project* IDs and illegal in *dataset* IDs; a wizard that derives dataset names from a project ID or client name **must sanitize hyphens to underscores** or it will fail at create time.

### Load quotas

| Limit | Value | Source |
|---|---|---|
| Load jobs per **table** per day | **1,500** (failures count); **cannot be raised** | [batch loading](https://docs.cloud.google.com/bigquery/docs/batch-loading-data), [optimize load jobs](https://docs.cloud.google.com/bigquery/docs/optimize-load-jobs) |
| Load jobs per **project** per day | **100,000** (failures count), refilling over a rolling 24h | [optimize load jobs](https://docs.cloud.google.com/bigquery/docs/optimize-load-jobs) |
| Max size per load job | **15 TB** across all input files | [quotas](https://docs.cloud.google.com/bigquery/quotas) *(via search snippet — re-verify)* |
| Max source URIs per job | 10,000 | *(same — re-verify)* |
| **Local file upload cap** | **100 MB** — "Files loaded from a local data source cannot exceed 100 MB" | [batch loading](https://docs.cloud.google.com/bigquery/docs/batch-loading-data) |
| Local file wildcards | **Not supported** — files must be loaded individually | [batch loading](https://docs.cloud.google.com/bigquery/docs/batch-loading-data) |
| Cost | **Batch loading is free** on the shared slot pool | [batch loading](https://docs.cloud.google.com/bigquery/docs/batch-loading-data) |
| Partitioned tables | A separate, **higher** limit applies to partition modifications, replacing the standard per-table limit | [optimize load jobs](https://docs.cloud.google.com/bigquery/docs/optimize-load-jobs) |

**The 100 MB local cap is the single most important number for a local-ETL product.** Above it, the wizard *must* stage through Cloud Storage — which means GCS bucket creation and `google-cloud-storage` become mandatory dependencies, not optional ones. Plan for that from day one rather than discovering it on the first real client dataset.

### Choosing an ingestion path

| Path | When | Notes |
|---|---|---|
| **`load_table_from_dataframe`** | Default for the local-ETL workflow, under 100 MB | Serializes the DataFrame to **Parquet via `pyarrow`**, then runs a normal load job. Known rough edges: STRUCT/ARRAY support is weak; **all-NaN columns get inferred as FLOAT/INTEGER instead of STRING**; Parquet has poorer TIME/DATE/DATETIME fidelity than CSV; the whole frame is held in memory ([issue #383](https://github.com/googleapis/python-bigquery/issues/383), [issue #9024](https://github.com/googleapis/google-cloud-python/issues/9024)). **Always pass an explicit `LoadJobConfig(schema=...)`** rather than trusting inference. |
| **`load_table_from_file` / `_from_uri`** | Larger data, or non-pandas sources | `_from_uri` reads from GCS and dodges the 100 MB local cap. |
| **Storage Write API (pending stream)** | Atomic batch commits, an "alternative to BigQuery load jobs" | `google-cloud-bigquery-storage`; the Python client is "a lower-level client that wraps the gRPC API" needing protocol buffers (or the Apache Arrow ingestion format) ([Write API](https://docs.cloud.google.com/bigquery/docs/write-api)). Meaningful implementation cost. |
| **Storage Write API (default stream)** | Streaming / freshness-critical | At-least-once; **first 2 TiB/month free**; "significantly lower cost than the older `insertAll` streaming API". |
| **Legacy `insertAll` streaming** | Never, for new work | Superseded by the Storage Write API. |

**Recommendation:** `load_table_from_dataframe` with an explicit schema for v1; GCS-staged `load_table_from_uri` as the automatic escape hatch above ~90 MB. Defer the Storage Write API — it buys freshness this product does not need and costs real protobuf work.

### BigQuery Data Transfer Service

`google-cloud-bigquery-datatransfer` 3.23.0, `DataTransferServiceClient.create_transfer_config`. Relevant to a provisioning wizard mainly for **scheduled queries** (staging→clean→analysis refreshes), which are implemented as DTS transfer configs with a cron-like `schedule` string such as `every 6 hours` or `every mon 23:30` ([scheduling queries](https://docs.cloud.google.com/bigquery/docs/scheduling-queries)). Minimum interval between recurring transfers is **source-dependent** — 15 minutes for several connectors ([Salesforce transfer](https://docs.cloud.google.com/bigquery/docs/salesforce-transfer)); do not assume it globally. Requires the `bigquerydatatransfer.googleapis.com` API to be enabled, which folds into the §3-G9 bootstrap.

---

## 6. Workarounds

| Gap | Workaround |
|---|---|
| **G1 billing linkage** | Never attempt silently. Detect an unlinked project (Billing API `getProjectBillingInfo` → empty `billingAccountName`) and **stop with a named instruction**: which console page, which role the client needs. For the consultant's own projects, allow an optional `--billing-account` flag that calls `updateProjectBillingInfo` and degrades gracefully on 403. |
| **G2 project creation** | Support two modes: *create-new* (consultant's own org, with `parent` always set) and *use-existing* (client engagements, the common case). Never make project creation a required step. |
| **G3 org policy** | Cannot be worked around — only *detected*. Pre-flight: attempt a dry-run dataset create in the chosen location and surface a location-restriction error as a plain-English "your org restricts resources to region X." |
| **G4/G5 OAuth** | Register **one** OAuth client under the consultancy's own project, consent screen set to **Internal**, and ship the client ID with the tool. For client-owned projects prefer ADC + impersonation so no OAuth client is needed at all. Document that headless/CI use requires a pre-seeded ADC file or WIF. |
| **G6 Looker Studio** | Ship a template report; emit a Linking API URL; instruct "click Edit and share." Additionally emit the raw parameter set so the consultant can rebuild the link by hand. Do not promise dashboard automation in product copy. |
| **G7 Looker Core** | Explicitly out of scope for v1. If a client has an instance, integrate via `looker-sdk` against the existing instance rather than provisioning one. |
| **G8/G9 permissions on client projects** | **Generate a copy-paste `gcloud` bootstrap script** for the client admin — create SA, `add-iam-policy-binding` for each needed role, `services enable` for the needed APIs, grant the consultant `roles/iam.serviceAccountTokenCreator`. One script, one paste, one revoke command at the end. This is the single highest-leverage feature for the client-project mode. |
| **G10 quota increases** | Treat as an async human process. Detect the specific `quotaExceeded` reason, name the quota, and link the console page. Do not retry-loop. |
| **G11 dataset location** | Force an explicit location choice in the wizard, echo it back for confirmation, and **write it into a project manifest file** so subsequent runs cannot drift. Provide a documented "recreate + copy" recovery path. |
| **Generic: shelling out to gcloud** | Acceptable and often correct, but make it *optional and visible*: prefer printing the command for the user to run over executing it invisibly. It keeps the audit story clean and works when gcloud isn't installed. |
| **Generic: pre-flight checks** | Build a `bql doctor` command that, before any mutation, checks: ADC present and identity; quota project set; required APIs enabled (Service Usage `services.list`); required permissions via **`testIamPermissions`** on the project, and on each dataset; billing linked; chosen location allowed. Fail fast with a checklist, not a stack trace. `testIamPermissions` is the correct probe because it answers "can *I* do this" without needing permission to *read the policy*. |

---

## 7. Confidence and open questions

**High confidence** (verified against official docs, cited above): all PyPI package names and versions; the authentication ranking and the SA-key discouragement; dataset naming rules and location immutability; label limits; the 100 MB local-file cap; batch loading being free; the Linking API's parameter families and its lack of a REST interface; the Looker Studio API being search-only; Looker Core requiring an annual contract; the Service Usage 20-service batch cap; the IAM etag read-modify-write pattern; billing-link permission requirements; `roles/iam.serviceAccountTokenCreator` for impersonation.

**Could not verify directly — re-check before relying on:**

1. **The BigQuery Quotas and limits page itself.** `https://docs.cloud.google.com/bigquery/quotas` returned only navigation chrome to every automated fetch attempted (multiple URL variants). Every number sourced from it below is second-hand and must be confirmed by a human opening that page.
2. **Maximum datasets per project.** One search result asserted "unlimited"; not confirmed on a primary page. **Do not encode any assumption.**
3. **Maximum tables per dataset.** Only the 50,000 *enumeration/display* threshold is confirmed; whether a hard creation cap exists is unknown.
4. **Max load job size (15 TB), max source URIs (10,000), max files per job (10M), individual file ≤15 GB, gzip ≤4 GB.** All from search snippets attributed to the quotas page, not read directly.
5. **The "1,500 per table per day" figure.** Confirmed as *load jobs per table per day* by [batch loading](https://docs.cloud.google.com/bigquery/docs/batch-loading-data). Separately, sources describe a 1,500/day limit on *table modifications* (load + copy + query-append combined). Whether these are one quota or two adjacent ones was **not** resolved. Assume the stricter reading (all destination-writing operations share the budget) until confirmed.
6. **Maximum columns per table** and per-table row-size limits — not retrieved.
7. **Table ID naming rules.** The 1,024-character figure appeared only in search results; the tables-intro page states only "unique per dataset." Note that table IDs are *more* permissive than dataset IDs (they allow additional characters), so **do not assume the dataset rules apply to tables** — verify before writing a shared validator.
8. **Whether `google-cloud-billing` 1.20.0 exposes `updateProjectBillingInfo`** in the hand-written surface — the API method exists; the specific Python method name was not confirmed against the reference.
9. **Whether `datastudio.googleapis.com` has a published discovery document** usable by `google-api-python-client`. The REST endpoint `GET https://datastudio.googleapis.com/v1/assets:search` is documented; discovery-client compatibility is assumed, not verified.
10. **Whether the Linking API host is `datastudio.google.com` or `lookerstudio.google.com`.** The official docs page still shows the legacy `datastudio.google.com/reporting/create` path. `lookerstudio.google.com` is the current product hostname and is believed to work, but the *documented* form is the legacy one — **test both** before shipping generated URLs.
11. **DTS minimum scheduling interval for BigQuery scheduled queries specifically** (as opposed to third-party connectors). Confirmed 15 minutes for Salesforce; the scheduled-query minimum was not confirmed.
12. **Cloud Quotas API Python client** — a `google-cloud-quotas` package was not checked on PyPI. The API is documented; the Python client's existence and version are unverified.
