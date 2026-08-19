# Driving dbt-core from Python — What Is Actually True

**Research date: 2026-08-19.** Everything below was checked on this date. Findings marked
**verified first-hand** were produced by installing dbt into a throwaway virtualenv on the
development machine and running the code; findings marked **from documentation** were read
rather than executed. Anything that could not be confirmed is marked **unconfirmed** rather
than guessed.

**Question this answers:** can `bql` generate and run a dbt project from Python, in-process,
with no key files — and what does that actually cost? It closes the six open questions in
[`docs/spec/05-dbt-project-generation.md`](../spec/05-dbt-project-generation.md).

---

## Bottom line

- **`dbtRunner` works exactly as specified, and the import path is stable.** `from
  dbt.cli.main import dbtRunner, dbtRunnerResult`, `runner.invoke(["parse", ...])`, result
  fields `success` / `exception` / `result`. Verified first-hand on dbt-core 1.12.2.
- **The dry path is `parse`, not `compile`, and spec 05 has this wrong.** `dbt parse` and
  `dbt ls` succeed with **no credentials at all**. `dbt compile` **fails** with
  `FailedToConnectError` before compiling anything, because the BigQuery adapter opens a
  connection first. The `--offline` story for `bql dbt build` has to be built on `parse` + `ls`,
  and the compiled-SQL preview the spec promises is **not available without credentials**.
- **`--empty` is not a dry run.** It limits refs and sources to zero rows but still executes
  the model SQL against the warehouse. It is a cheap real run, not an offline one.
- **Keyless impersonation is real and supported.** `impersonate_service_account` is a first-class
  field on `BigQueryCredentials`, composes with `method: oauth`, and is implemented with
  `google.auth.impersonated_credentials`. No key file is involved.
- **The licensing worry is obsolete.** The prior-art research warned that the Fusion binary is
  mixed Apache-2.0 / ELv2 / proprietary and must not be redistributed. As of **dbt Core v2.0
  (first alpha 2026-06-01)** the Fusion-derived code lives in the dbt-core repository under
  **Apache-2.0**. dbt-core 1.12.2 and dbt-bigquery 1.12.0 are both Apache-2.0 today. Pin
  whatever is convenient; there is no licence cliff to avoid.
- **The install is the real cost, and it is large.** Adding dbt takes the environment from
  **26 packages / 77 MB** to **106 packages / 821 MB** — a 10× footprint — and pulls in Vertex
  AI, Dataproc, google-genai, pandas, pyarrow and MetricFlow, none of which this product uses.
  This is the strongest argument for the optional-extra decision the spec already makes, and it
  is worth knowing before the extra is offered casually.
- **`+schema:` behaves as spec 05 describes.** Verified first-hand: target dataset `acme` plus
  `+schema: staging` resolves to `acme_staging`, `+schema: marts` to `acme_marts` — exactly the
  dataset ids the blueprint reserves.

---

## 1. Versions and licensing

| Package | Version installed | Licence | Notes |
| --- | --- | --- | --- |
| `dbt-core` | **1.12.2** | `Apache-2.0` (metadata `License-Expression`) | Latest stable. `requires_python >=3.10`. |
| `dbt-bigquery` | **1.12.0** | Apache Software License (classifier) | Repository is `dbt-labs/dbt-adapters`, subdirectory `dbt-bigquery`. The standalone `dbt-labs/dbt-bigquery` repo is archived. |
| `dbt-adapters` | 1.24.5 | — | Pulled transitively. |
| `dbt-common` | 1.39.0 | `Apache-2.0` | Pulled transitively. |

`dbt-core` **2.0.0b2** exists on PyPI but is **pre-release only** — `pip install dbt-core`
resolves to 1.12.2, and `--pre` is required to get 2.x. `dbt-bigquery` has no 2.x line at all;
1.12.0 is the latest. **Pin the 1.x line.**

### The licence question is closed

The [prior-art landscape](prior-art-landscape.md) recorded the Fusion binary as mixed
Apache-2.0 / ELv2 / proprietary and concluded "invoke dbt-core, never redistribute the Fusion
binary." That guidance was right when written and is now obsolete: dbt Labs published the first
alpha of **dbt Core v2.0 on 2026-06-01**, moving the code that previously sat in the
`dbt-fusion` repository under ELv2 into the `dbt-core` repository under **Apache-2.0**, and
relicensing the precompiled Fusion binary more permissively.

**What this means for `bql`:** there is no longer a version floor chosen for licensing reasons.
Pick a floor for API stability instead. The recommendation is
`dbt-core>=1.12,<2` and `dbt-bigquery>=1.12,<2` — 2.x is a rebuilt engine still in beta, and
adopting a beta engine for a product that provisions client data is not a trade worth making
today.

*Sources:* PyPI metadata for `dbt-core` and `dbt-bigquery`, read 2026-08-19;
[dbt Core v2 is here](https://docs.getdbt.com/blog/dbt-core-v2-is-here);
[dbt licensing FAQ](https://www.getdbt.com/licenses-faq).

---

## 2. `dbtRunner` — the programmatic entry point

**Verified first-hand** by importing and introspecting on dbt-core 1.12.2:

```python
from dbt.cli.main import dbtRunner, dbtRunnerResult

runner = dbtRunner()
res: dbtRunnerResult = runner.invoke(["parse", "--project-dir", d, "--profiles-dir", d])
```

| Symbol | Actual signature |
| --- | --- |
| `dbtRunner.__init__` | `(self, manifest: Optional[Manifest] = None, callbacks: Optional[List[Callable[[EventMsg], None]]] = None)` |
| `dbtRunner.invoke` | `(self, args: List[str], **kwargs) -> dbtRunnerResult` |

`dbtRunnerResult` is a dataclass with exactly three fields:

| Field | Type | Meaning |
| --- | --- | --- |
| `success` | `bool` | Whether the command succeeded. |
| `exception` | `Optional[BaseException]` | Set when the invocation hits an unhandled error and does not complete. |
| `result` | `Union[bool, CatalogArtifact, List[str], Manifest, None, RunExecutionResult]` | Varies by command. `parse` → `Manifest`; `ls` → `List[str]`; `run`/`build` → `RunExecutionResult`. |

### Three caveats that shape the design

1. **The result objects are not contracted.** dbt's own documentation says objects returned in
   `dbtRunnerResult.result` "are not fully contracted and liable to change," and that anything
   beyond the serialized JSON artifacts should be considered internal. **Read `success` and
   `exception` from the result object; read everything you intend to display from
   `target/run_results.json` and `target/manifest.json`,** which are versioned artifacts. A
   reporting layer built on the in-memory objects will break on a minor dbt upgrade.
2. **No parallel invocation in one process.** dbt-core does not support safe parallel
   invocation in a single process; v2 serializes invocations behind thread locks. If `bql` ever
   runs dbt for several environments at once, that has to be separate processes.
3. **Callback registration on the event manager is not supported in v2.** The `callbacks`
   argument exists on 1.x; do not build a reporting design that depends on it surviving.

*Source:* [Programmatic invocations](https://docs.getdbt.com/reference/programmatic-invocations),
plus first-hand introspection.

---

## 3. The dry path — the finding that changes the spec

**This is the most consequential result, and it contradicts what spec 05 assumes.**

A minimal generated project — `dbt_project.yml` with per-layer `+schema:`, a keyless
`profiles.yml` using `method: oauth` plus `impersonate_service_account`, one source YAML, one
staging model, one mart — was run with **no ADC, no `GOOGLE_APPLICATION_CREDENTIALS`, and an
empty gcloud config directory**:

| Command | Result with no credentials | Returns |
| --- | --- | --- |
| `dbt parse` | ✅ **success** | `Manifest` |
| `dbt ls --resource-type model` | ✅ **success** | `['bql_demo.marts.orders', 'bql_demo.staging.acme.stg_acme__orders']` |
| `dbt compile` | ❌ **fails** — `FailedToConnectError` | — |

`compile` fails before compiling anything:

```
Database Error
  Runtime Error
    Failed to authenticate with supplied credentials
    error:
    Your default credentials were not found.
```

The BigQuery adapter opens a connection during `compile` — it needs the warehouse to resolve
relations — so compilation is **not** an offline operation, however much it looks like one.

### What this means for `bql dbt build`

Spec 05 says the dry path runs "`parse` + `compile`, so the operator sees the compiled SQL and
the DAG without writing tables." **Half of that is wrong.** The correct shape:

| Mode | Commands | Needs credentials | What the operator sees |
| --- | --- | --- | --- |
| `--offline` | `parse`, `ls` | **No** | The DAG, the node list, the resolved dataset per model, every parse-time error |
| Dry (default) | `parse`, `compile` | **Yes** — read-only | All of the above, plus the compiled SQL. Writes nothing. |
| `--no-dry-run` | `build` | Yes | Models and tests actually run |

That is a better design than the spec's anyway, because it matches how the rest of `bql`
already works: `--offline` is the credential-free demonstration path, and dry-by-default is the
safe-but-real path. It just needs three modes rather than two, and the `--offline` mode must
not promise compiled SQL it cannot produce.

The manifest from an offline `parse` is genuinely useful on its own — it carries the resolved
`database`, `schema` and `alias` for every node, which is exactly the "which dataset does this
model land in" check that matters most.

### `--empty` is not an offline mode either

`dbt build --empty` limits refs and sources to zero rows, but the documentation is explicit
that dbt "will still execute the model SQL against the target data warehouse." It avoids
expensive reads; it does not avoid the warehouse. Useful as a **cheap real run** for validating
that models build, not as a dry run. **Unconfirmed:** which dbt version introduced it — the
docs page does not say, and it was not exercised here because it requires credentials.

---

## 4. Keyless auth and impersonation

**Verified first-hand** against `dbt.adapters.bigquery.credentials` in dbt-bigquery 1.12.0.

Valid `method` values: `oauth`, `oauth-secrets`, `service-account`, `service-account-json`,
`external-oauth-wif`.

Relevant fields on `BigQueryCredentials`, all optional and all defaulting to `None`:

| Field | Why it matters to `bql` |
| --- | --- |
| `impersonate_service_account: Optional[str]` | **The one the whole keyless design depends on.** Present, first-class, and independent of `method`. |
| `execution_project: Optional[str]` | Runs jobs (and bills them) in a project other than the one holding the data. Relevant if Wolfpack ever wants query cost on its own project rather than the client's. |
| `quota_project: Optional[str]` | Which project quota and billing attach to for API calls. |
| `maximum_bytes_billed: Optional[int]` | **The cost guardrail spec 05 asks for exists natively.** It is a profile field, not something `bql` has to invent. |
| `priority: Optional[Priority]` | Interactive vs batch. |
| `location`, `job_retries` (default `1`), `job_execution_timeout_seconds` | Standard. |
| `keyfile`, `keyfile_json` | Exist, and the generator must never emit them. |

Impersonation is implemented in `create_google_credentials()`, which routes to
`_create_impersonated_credentials()` and wraps the base credentials in Google's
`ImpersonatedCredentials`. This is the same mechanism
[`gcp/auth.py`](../../src/bqlooker/gcp/auth.py) already uses, so the auth model is
**identical** to the rest of `bql`, not merely similar.

**A `method: oauth` + `impersonate_service_account` profile parses cleanly with no
credentials present** — verified, since `dbt parse` succeeded on exactly such a profile. That
the credentials *resolve* against a real project is not verified here and is part of the QA
task; nothing about the shape is in doubt.

> **Documentation warning.** The current
> [BigQuery setup page](https://docs.getdbt.com/docs/core/connect-data-platform/bigquery-setup)
> documents Fusion's configuration surface and **does not mention `impersonate_service_account`,
> `execution_project`, `maximum_bytes_billed`, or `priority` at all** — it documents only
> `service_account_impersonation_url` under the WIF method. Reading that page alone would lead
> to the conclusion that keyless impersonation is unsupported, which is false. **The adapter
> source is authoritative; the docs page currently is not.**

**No `project` / `execution_project` split is required** for the normal case. `project` (aliased
`database`) names where the data lives; `execution_project` is an optional override for where
jobs run. Leave it unset unless there is a deliberate billing reason.

---

## 5. Installing dbt as an optional extra

**Verified first-hand.** `pip install dbt-core dbt-bigquery` into a clean virtualenv:

| | Packages | Size on disk |
| --- | --- | --- |
| `bqlooker[dev]` as it stands today | **26** | **77 MB** |
| dbt-core + dbt-bigquery alone | **106** | **821 MB** |

What comes along that this product has no use for: `google-cloud-aiplatform` (Vertex AI),
`google-genai`, `google-cloud-dataproc`, `pandas`, `pandas-gbq`, `pyarrow`, `numpy`,
`metricflow`, `snowplow-tracker`, `dbt-core-experimental-parser`. The Vertex AI, GenAI and
Dataproc dependencies come from `dbt-bigquery`'s support for Python models on Dataproc — a
feature `bql` will not use and cannot opt out of.

**No version conflicts with `bqlooker`.** `dbt-bigquery` requires
`google-cloud-bigquery[pandas]<4.0,>=3.0`; the `gcp` extra requires `>=3.25`. Compatible.
`dbt-core` requires Python `>=3.10`; `bqlooker` requires `>=3.11`. Compatible. The one thing
the extra *does* change is that `google-cloud-bigquery` arrives with its `pandas` extra, so a
`bqlooker[gcp,dbt]` install is heavier than `bqlooker[gcp]` plus dbt would suggest.

**Conclusion: the optional-extra decision in spec 05 is correct and should be stated more
strongly.** dbt must stay out of the base install — not as a tidiness preference, but because
it would make a tool that provisions four datasets an 800 MB install that ships Vertex AI. Two
things follow for the build task: the `dbt` extra must be genuinely optional at import time
(the `bqlooker/dbt/` seam must not import dbt at module scope), and `bql dbt` commands must
fail with a clean "install `bqlooker[dbt]`" message rather than an `ImportError`, matching how
the `gcp` extra behaves today (exit code 3).

**Also worth telling a client:** `dbt-core` bundles `snowplow-tracker` and sends anonymous
usage statistics by default. Whatever `bql` generates should set `send_anonymous_usage_stats:
False` in `dbt_project.yml`, because "we installed something that phones home" is not a
sentence anyone wants to say during a security review.

---

## 6. `+schema:` — verified, and the spec's correction holds

The generated project set the target dataset to `acme` and configured `+schema: staging`,
`+schema: intermediate`, `+schema: marts`. The resulting manifest resolved:

```
model.bql_demo.stg_acme__orders : database=bql-demo-project schema=acme_staging  alias=stg_acme__orders
model.bql_demo.orders           : database=bql-demo-project schema=acme_marts    alias=orders
source.bql_demo.acme.orders     : database=bql-demo-project schema=acme_raw
```

This confirms what spec 05 states and the earlier draft had wrong: **`+schema:` is concatenated
onto the target schema by `generate_schema_name`, not used as the dataset name.** Setting the
target schema to the environment slug makes the default macro produce exactly the dataset ids
the blueprint reserves. A generator that emitted bare dataset ids in `+schema:` would write
every model into `<slug>_<slug>_staging`.

**Pin this with a golden-file test on the generated `dbt_project.yml` plus an offline `dbt
parse` asserting the resolved schemas.** It is a silent, total failure if it regresses: every
model lands in a dataset nobody looks at.

### One practical wrinkle for the generator

An empty layer folder produces a warning on every command:

```
[WARNING]: Configuration paths exist in your dbt_project.yml file which do not apply to
any resources. There are 1 unused configuration paths: - models.bql_demo.intermediate
```

A freshly generated project has an empty `intermediate/` folder by definition — there is
nothing to put there until someone models something. Either the generator emits a commented-out
placeholder model, or `bql dbt build` filters this specific warning out of its report. Doing
neither means every operator's first run looks like it went wrong.

---

## Open questions this research did not close

- **Whether the credentials actually resolve against a real client project.** Everything here is
  shape and behaviour; nothing was run against live BigQuery. That is the QA task, and it is the
  only way to confirm that `oauth` + `impersonate_service_account` yields a working connection
  with `roles/iam.serviceAccountTokenCreator` and nothing more.
- **Which dbt version introduced `--empty`.** The documentation does not say.
- **Whether `dbt-core` 2.x changes the `dbtRunner` surface.** 2.0.0b2 was not installed or
  tested. The documentation already flags that manifest injection and event-manager callbacks
  are unsupported in v2, so at least some of the 1.x programmatic surface does not survive.
- **Whether a Dataform emitter is worth building as a second target.** Out of scope here;
  spec 05 recommends picking one emitter for v1.

## Related

- [`docs/spec/05-dbt-project-generation.md`](../spec/05-dbt-project-generation.md) — the design
  this research checks, including the dry-path assumption it corrects.
- [`prior-art-landscape.md`](prior-art-landscape.md) — the adopt-dbt verdict, and the Fusion
  licensing warning this research supersedes.
- [`python-bigquery-capabilities.md`](python-bigquery-capabilities.md) — the keyless auth
  posture dbt-bigquery turns out to share.
