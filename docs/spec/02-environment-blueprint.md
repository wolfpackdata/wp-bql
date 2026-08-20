# The Environment Blueprint — Dataset Layering Standard

## In one paragraph

A blueprint is the declarative description of what a standard analytics environment looks
like: which dataset layers exist, what each is for, how long data lives in each, what labels
they carry, who gets access, and the one Cloud Storage bucket every piece of client data lands
in before BigQuery ever sees it. The shipped `standard` blueprint defines four layers — raw,
staging, intermediate, marts — each a stage in the path from client-supplied source data to
the tables Looker Studio reads, plus a **landing bucket** that is the sole entry point to that
path. The three transformation names are dbt's, adopted
deliberately; the reasoning is recorded at the end of this document. A blueprint says nothing
about a specific project or client; that pairing happens when an environment is created.
Blueprints are YAML, so "what happens when a new BigQuery project is onboarded" is answered by
editing a file rather than editing code.

---

## The blueprint model

A blueprint is loaded and validated by [`blueprint.py`](../../src/bqlooker/blueprint.py) into
a Pydantic model. The shipped one lives at
[`templates/blueprints/standard.yaml`](../../src/bqlooker/templates/blueprints/standard.yaml).
Unknown fields are rejected rather than silently ignored, so a typo in a blueprint fails at
load time with a message rather than producing an environment that quietly differs from what
was intended.

| Field | Meaning |
| --- | --- |
| `name` | Blueprint identifier. Must be a valid slug: lowercase, starting with a letter. |
| `version` | Integer, incremented when the blueprint's meaning changes. |
| `description` | Prose shown by `bql blueprints` and in the wizard's opening panel. |
| `default_location` | The BigQuery location proposed when nothing overrides it. |
| `serving_layer` | The layer BI tools connect to, named rather than assumed. Validated at load: a value that matches no layer key fails immediately. Optional — a blueprint that omits it makes `bql looker` decline to guess. |
| `layers` | At least one. Each has a `key`, `title`, `purpose`, optional `alias`, optional `default_table_expiration_days`, and optional `grants`. |
| `labels` | Applied to every dataset the blueprint produces. |
| `grants` | Applied to every layer, on top of each layer's own grants. Duplicates collapse. |
| `landing_bucket` | The Cloud Storage landing bucket: name suffix, storage class and lifecycle, and the settings that are enforced rather than defaulted. Described in full below. |

A layer's `alias` is the plain-language name for the same thing — `clean` for `intermediate`,
`analysis` for `marts`. It is emitted as the `layer-alias` label so a console dataset list
stays readable to someone who has never used dbt, and it is omitted where the two
vocabularies agree rather than echoing the key back.

`serving_layer` exists because the alternative was a magic string. `bql looker` previously
resolved its target by testing `layer_key == "analysis"`, which meant that renaming a layer —
the documented customisation seam — silently broke the one command that depends on layer
identity. Naming the serving layer in the blueprint makes the dependency declared and
checkable at load time rather than discovered at use time.

A layer's `purpose` is written in audience-neutral language because it appears verbatim in
both the internal runbook and the document the client reads. There is no separate
client-facing wording to drift out of sync.

An environment ([`environment.py`](../../src/bqlooker/environment.py)) binds a blueprint to a
project, a location, a slug, and optionally a client name and a consultant email. Resolving
the two produces a list of concrete `DatasetSpec` objects — one per layer — with the dataset
id, labels, retention and access entries fully computed. Everything downstream, from the plan
to the generated documentation, reads that resolved list, so all three can never disagree
about what the environment contains.

---

## The four layers

Three of the four names are dbt's; `raw` is not, because dbt has no raw layer. The
transformation layers are `staging` → `intermediate` → `marts`, and each section below gives
what belongs there, what must never happen there, and how long data lives.

### `<slug>_raw` — Raw landing

**What belongs here.** The source data exactly as supplied by the client, loaded without
transformation. Files, extracts, API dumps, native exports. One table per source object, with
whatever column names and types the source had.

**How it gets here.** From the landing bucket, and from nowhere else. The client delivers a
file into the bucket; `bql` loads it from there into `<slug>_raw` and records which object it
came from. No client is asked to load into BigQuery, and no path bypasses the bucket — see
[The landing bucket](#the-landing-bucket) below.

**What must never happen here.** Nothing is edited by hand. No column is renamed, no type is
corrected, no row is deleted, no value is patched. If raw data is wrong, it is reloaded — not
fixed in place. Raw is append-only and is the audit trail: it is what makes it possible to
trace any number on a dashboard back to the file it came from — and with the landing bucket in
front of it, "the file it came from" is a real object that still exists, not a description of
one. Nothing but the loader writes here, and nothing but staging reads from here.

**Its relationship to dbt.** dbt has no raw *layer*. It declares **sources** — YAML
declarations pointing at tables some other process already loaded — and it never creates
them. `<slug>_raw` is exactly that landing target, which is why the tool creates it: this is
the gap dbt leaves open by design. A dbt project layered on top would declare its sources
against this dataset and own nothing in it.

**Retention.** None. Tables persist until deleted deliberately. Expiring the audit trail
would defeat its purpose.

### `<slug>_staging` — Staging

**What belongs here.** Type-cast, deduplicated, renamed. One staging view per raw table,
strictly one to one. This is where a timestamp stored as a string becomes a TIMESTAMP, where
`cust_id_1` becomes `customer_id`, and where duplicate rows from an overlapping export are
collapsed. It is also where data-quality problems surface, because it is the first place the
data is asked to conform to a type.

**What must never happen here.** No joins across sources. No aggregation. No business logic.
A staging model that joins two raw tables has silently become a modelling layer, and the
one-to-one property that makes staging debuggable is gone.

**Model naming, if a dbt or Dataform project is layered on top.** `stg_<source>__<entity>s`
— double underscore between source system and entity, plural entity, one subfolder per source
system. This is dbt's convention and nothing here enforces it; it is recorded so that a
project built against these datasets does not invent a third scheme.

**Retention.** 90 days by default, with a caveat worth stating plainly: dbt materialises
staging as **views**, which have no storage and for which a default table expiration is
inert. The setting survives because nothing here forces that materialisation — if staging is
landed as tables, it is derived and cheap to rebuild from raw, so it should expire.

### `<slug>_intermediate` — Intermediate (alias: `clean`)

**What belongs here.** The modelling work between staging and the finished tables. Staging is
strictly one-to-one with raw and forbids joins, so **the first join across sources lands
here**, along with regraining, fan-out, pivots, and any calculation worth building up in
readable steps rather than burying inside a single large query. This is where the shape of the
data stops being a property of the source systems and starts being a property of the business.

**What must never happen here.** Nothing outside the project reads from intermediate, and no
dashboard points at it. It is the workshop for the marts layer, not a published surface.

**How full this layer gets is not something the blueprint predicts.** An earlier draft of this
document described `intermediate` as "frequently empty, and that is the expected state." That
was wrong, and it was actively harmful advice: a layer described as expected-empty invites
pushing its work into marts, which is precisely the coupling the split exists to prevent. The
volume of intermediate models is a property of the engagement, not of the standard.

**Retention.** None.

### `<slug>_marts` — Marts (alias: `analysis`)

**What belongs here.** The finished, business-ready output, and it carries two things that
the previous `clean`/`analysis` split kept apart: the conformed entities at an agreed grain —
the single definition of "a customer," "an order," "a session" that the rest of the project
trusts — **and** the curated, wide, pre-joined shapes a particular dashboard needs.

dbt subdivides marts by **business domain** (`marts/finance/`, `marts/marketing/`), not by
"conformed versus report-shaped," and explicitly does not mandate `fct_`/`dim_` prefixes —
that is community convention rather than the standard. Entities are named in plain English:
`customers`, `orders`.

**What must never happen here.** Nothing upstream reads from marts. It is a leaf. A staging
or intermediate model that reads from a mart has inverted the dependency and will break when
someone reshapes a dashboard.

**Retention.** None.

**This is the only layer Looker Studio connects to.** Pointing a dashboard at an upstream
layer couples it to a schema that is expected to churn, and the breakage surfaces as a broken
chart in front of a client rather than as a failing build. `bql looker` resolves whichever
layer the blueprint's `serving_layer` names, and declines to guess when a blueprint names
none — see [03-internal-wizard.md](03-internal-wizard.md).

---

## The landing bucket

A blueprint describes one resource that is not a dataset: **the Cloud Storage bucket every
piece of client raw data passes through on its way into BigQuery.** Client data lands in the
bucket first, and `bql` loads BigQuery from the bucket. Nothing loads into BigQuery directly,
and no client is ever asked to.

### Why the bucket is the only ingestion path

| Reason | What it buys |
| --- | --- |
| **Cost** | Preparing raw data against objects in a bucket costs nothing on BigQuery's query meter. If raw exists only as a BigQuery table, preparing it externally means querying or extracting it — paying BigQuery to hand back data that was put there only to be stored. The saving scales with file size. |
| **Traceability** | The delivered file is kept byte for byte, under its original name, with its arrival time and its generation number. A load into a table destroys the original artifact. |
| **Reloadability** | A botched load re-runs from the same object, instead of requiring a fresh copy from the client. |
| **Cheaper archive** | Nearline, Coldline and Archive storage classes go below BigQuery long-term storage for data kept for audit but rarely read. |
| **One path** | One ingestion path to build, test, document and support, rather than two that drift apart. |

The product's central claim — that any number on a dashboard traces back to the file it came
from — is only literally true with the bucket in place. Without it, "the file it came from" is
a table loaded from something nobody kept.

### Settings that are enforced, not defaulted

Four bucket settings are not configurable in a blueprint, because getting any of them wrong is
how client data leaks or becomes unrecoverable. `bql` sets them at creation, and pre-flight
reports an existing bucket that violates them.

| Setting | Value | Why it is not a choice |
| --- | --- | --- |
| Uniform bucket-level access | **On** | Per-object ACLs are a second, invisible permission system layered under IAM. With them off, a bucket whose IAM policy looks correct can still expose an object. |
| Public access prevention | **Enforced** | A publicly readable bucket is the classic way client data leaks, and `enforced` makes it impossible to make one public by accident later. |
| Object versioning | **On** | An overwritten delivery is otherwise gone. Versioning is what makes "we keep your original file" survive a client re-uploading the same filename with different contents. |
| Soft delete | **Left at the project default, never disabled** | The retention window is the last line of defence against a mistaken delete, and it costs nothing until something is deleted. |

Everything else is a blueprint choice: the bucket's name suffix, its storage class, and its
lifecycle rules — when a delivered object moves to Nearline, Coldline or Archive, and whether
it is ever deleted at all. The shipped blueprint tiers to Nearline at 90 days and Coldline at
365, and declares **no delete rule**; a blueprint that adds one is allowed but is named in the
plan as deleting client files, because the bucket holds the only copy of what was sent.

**The tiering curve is settled, and two things about it were decided rather than defaulted**
(2026-08-19):

- **Archive is deliberately not in the ladder.** At the volumes engagements are expected to
  run at — below roughly 100 GB per client — the saving over Coldline is cents a month, while
  Archive carries the highest retrieval fee of any class. The landing bucket is the one
  resource in the environment that exists precisely so it *can* be re-read, so making a full
  reload materially more expensive to save cents is the wrong trade at this size. Tracked as a
  future enhancement, to revisit when a bucket passes a few hundred GB of data older than two
  years.
- **The 90/365 thresholds trip no minimum-duration charges.** Objects sit in Nearline for 275
  days against a 30-day minimum, and in Coldline indefinitely. A more aggressive curve —
  Nearline at 10 days, say — would incur early-transition charges and could cost *more* than
  no tiering at all. Anyone editing these numbers should check that property still holds.

**Noncurrent versions are kept indefinitely, by the same reasoning.** Versioning is enforced,
so an overwritten delivery leaves a prior version behind, and the `age` conditions above tier
those down alongside live objects but never remove them. That is unbounded growth in
principle; at the volumes above it is not worth a rule, and a client who overwrites the same
filename nightly is the case that would change the answer.

### The name, and the namespace it lives in

The bucket is `<project-id>-<slug>-<name_suffix>`, and the project id leads for a reason worth
stating plainly: **bucket names occupy one flat namespace shared with every other Google Cloud
customer.** A dataset id only has to be unique within a project; a bucket name has to be unique
in the world. `acme-landing` is long gone. A project id is itself globally unique, so leading
with it makes a collision impossible rather than merely unlikely — and it means a 403 reading
the bucket is far more likely to be a missing permission than someone else's bucket, which is
a much better error to have to diagnose.

Two consequences: the composed name is validated against Cloud Storage's rules — 3 to 63
characters, lowercase letters, digits and hyphens, no `goog` prefix, no `google` substring —
before any API call; and an environment slug long enough to push the name past 63 characters
fails at validation with an instruction, not at create time with a 400.

The bucket carries **the same labels as the datasets** — `managed-by`, `blueprint`,
`environment`, and `client` where the environment has one — so a billing export attributes
storage to the same engagement the query cost is attributed to. Storage and query cost showing
up under different labels is how a per-client cost figure quietly becomes wrong.

### Location is irreversible, and it is a *second* irreversible decision

A bucket's location is fixed at creation, exactly as a dataset's is — and the two must be
compatible, or every load job from the bucket into `<slug>_raw` fails. There is no in-place fix
for either; the only recovery is to create a co-located replacement and copy.

This means the wizard's location prompt now pins two resources rather than one, and pre-flight
must check compatibility **before either resource exists**. A bucket in `EU` with datasets in
`US` is not a warning — it is an environment that can never ingest anything.

The safe default, and what the shipped blueprint does, is to give the bucket the same location
as the datasets. A US multi-region bucket loads into a US multi-region dataset; `europe-west2`
loads into `europe-west2`. Where a client's org policy forces the two apart, that is a blocker
to surface during onboarding, not a configuration to accommodate.

### How a client's data actually arrives

Three delivery paths, in order of preference. All three end in the same place, so everything
downstream of the bucket is one code path regardless of how the file got there.

**1. Signed upload URL — the recommended default.** A short-lived, V4-signed URL bound to a
single object path. The client needs no Google Cloud account, no login, and no permission of
any kind. Signing is keyless: it goes through the IAM `signBlob` API, which requires the
engagement service account to hold `roles/iam.serviceAccountTokenCreator` **on itself** — a
grant that belongs in the client bootstrap script. Downloading a service-account key to sign
is not an acceptable fallback, and the generator refuses it.

**2. Client-hosted FTP/SFTP — for clients whose IT policy dictates how data leaves.** The
client hosts the files on their own server and issues credentials; `bql` collects from it into
the landing bucket. Nothing is pushed to us and we host nothing. Credentials live in Google
Secret Manager in the client's own project, referenced at runtime and never written to disk.
SFTP or FTPS is preferred; plain FTP sends credentials and payload in the clear, and using it
is a deliberate, visible decision where a client can offer nothing else.

**3. Console upload to the bucket — for clients who already have Cloud Storage access** and
would rather self-serve. Worth knowing before recommending it: browser uploads through the
Cloud Console are capped per file and offer no wildcard, which is why this is third rather
than first.

A fourth path — a Wolfpack-hosted drop that clients push *to* — is tracked separately and is
only needed for clients who have no server of their own.

### Access to the bucket

Bucket access follows the same shape as dataset access: scoped to the one resource, never
granted at project level.

| Principal | Role | Scope |
| --- | --- | --- |
| The engagement service account | `roles/storage.objectAdmin` | The one bucket. It writes collected files and reads them back for loading. |
| The consultant's own identity | `roles/storage.objectViewer` | The one bucket, on client work. Enough to see what arrived and diagnose a load; not enough to alter the audit trail. |
| The client | Whatever they already hold as project owner | Untouched. It is their bucket, in their project. |

`roles/storage.admin` is not asked for. It carries `setIamPolicy` on the bucket, which is a
privilege-escalation primitive for the same reason `roles/resourcemanager.projectIamAdmin` is
at project level.

### Reconciliation

The additive-only invariant applies to the bucket exactly as it does to datasets, and it
matters more here, because the bucket holds the only copy of the client's original files.
`bql` will create a bucket that does not exist and update the settings it manages. It will
**never** delete a bucket, never delete an object, never remove an IAM binding it did not add,
and never turn versioning off. A lifecycle rule the client added in the console survives an
apply, the same way a `cost-center` label on a dataset does.

### Required APIs

The bucket adds two services to the list a project must have enabled: `storage.googleapis.com`
for the bucket itself, and `iamcredentials.googleapis.com` for keyless URL signing. Both join
`bigquery.googleapis.com` in pre-flight and in the client bootstrap script.

---

## Naming rules

BigQuery's dataset naming rules are strict and the failures are late and ugly: a bad dataset
id surfaces as a 400 partway through provisioning, after earlier datasets already exist. Every
identifier the tool generates is therefore validated before any API call, in
[`naming.py`](../../src/bqlooker/naming.py).

| Rule | Value | Why |
| --- | --- | --- |
| Dataset id characters | Letters, digits and underscores only | BigQuery's documented rule. Hyphens are legal in *project* ids and illegal in *dataset* ids — a common and confusing failure. |
| Dataset id maximum length | 1,024 characters | BigQuery's documented cap. |
| Dataset id shape | `<slug>_<layer_key>` | Composed and validated by `dataset_id()`. |
| Environment slug | Lowercase letters, digits and underscores, starting with a letter | Deliberately narrower than BigQuery allows. Dataset ids are case-sensitive, so restricting slugs to lowercase makes case-collisions impossible to create by accident. |
| Layer key | Same slug rule | Validated on the blueprint model. |
| Slugification | Unicode normalized to ASCII, non-alphanumerics collapsed to `_`, leading digits prefixed with `e_` | `"Acme Corp. — Q3 Analysis"` becomes `acme_corp_q3_analysis`; `"Café"` becomes `cafe`, not `caf`. |

The consequence worth stating explicitly: a wizard that derives dataset names from a project
id or a client name **must** sanitize hyphens to underscores, or it will fail at create time.
`slugify()` does this.

---

## Labels

Every dataset carries the blueprint's own labels plus three derived ones. Labels are how a
BigQuery project full of datasets from several environments stays navigable, and how cost
attribution works when a project hosts more than one engagement.

| Label | Source | Example |
| --- | --- | --- |
| `managed-by` | Blueprint (`standard.yaml`) | `bqlooker` |
| `blueprint` | Blueprint | `standard` |
| `environment` | The environment slug | `acme` |
| `layer` | The layer key | `marts` |
| `layer-alias` | The layer's plain-language alias, where it differs from the key | `analysis` |
| `client` | The client name, if the environment has one | `acme-corp` |

`layer-alias` carries the second vocabulary. The keys are dbt's, which is the point — they are
standard, and standard is what an incoming analyst recognises — but `marts` and `intermediate`
are not self-explanatory to someone who has never used dbt, and a client browsing their own
project in the console is exactly that person. The alias is emitted only where the two
vocabularies differ (`intermediate`→`clean`, `marts`→`analysis`); `raw` and `staging` carry no
alias rather than echoing their own key back as noise on every dataset.

Label values are normalized before validation: lowercased, with illegal characters replaced by
hyphens and the result truncated to 63 characters. Keys must start with a lowercase letter and
contain only lowercase letters, digits, underscores and hyphens, to a maximum of 63
characters. BigQuery allows 64 labels per resource; a blueprint that approached that would be
doing something unusual, and nothing enforces the ceiling today.

Labels the tool did not set are preserved on update — see the additive-reconciliation
invariant in [03-internal-wizard.md](03-internal-wizard.md). A `cost-center` label a client's
finance team added in the console survives an apply.

---

## Retention

Retention is expressed per layer as `default_table_expiration_days` and converted to the
milliseconds the BigQuery API expects when the spec is resolved. It sets the dataset's
*default* table expiration, which applies to tables created afterwards; it does not
retroactively expire existing tables, and a table created with an explicit expiration
overrides it.

Only staging carries a default expiration in the shipped blueprint, at 90 days. The reasoning
is that staging is the one layer that is both derived (rebuildable from raw) and voluminous
(one object per source object, in full). Raw is the audit trail and must not expire;
intermediate and marts hold the expensive logic and the client-visible outputs.

One consequence of the dbt alignment is worth stating so it does not look like an oversight:
dbt materialises staging as **views**, and a view has no storage and no meaningful table
expiration. Under a strict dbt build the 90-day setting is therefore inert. It is kept because
nothing in `bql` forces that materialisation — the stated v1 workflow transforms in local
Python and loads tables — and a materialised staging layer is precisely the case the setting
is right for.

---

## Location

A dataset's location is chosen once, at creation, and **cannot be changed afterwards**. This
is not a permission gap; it is an outright impossibility, and copy jobs additionally require
source and destination to be co-located. The design responds in three places: the wizard makes
the location an explicit prompt labelled as immutable rather than burying it in a default; the
environment JSON records it so subsequent runs cannot drift; and both pre-flight and the
planner detect a mismatch between an existing dataset's location and the blueprint's and
refuse to emit an update that is guaranteed to fail.

The default is the `US` multi-region. Multi-regions are the right default for a prototyping
warehouse, and the wizard offers `US`, `EU`, and four single-region examples.

---

## The decision: dbt's vocabulary, dbt's names only

**Resolved.** The layer vocabulary follows dbt's de-facto standard. The dataset ids changed
from `raw`/`staging`/`clean`/`analysis` to `raw`/`staging`/`intermediate`/`marts`, and the
plain-language names survive as the `layer-alias` label rather than as identifiers.

The prior-art research
([`prior-art-landscape.md` §2](../research/prior-art-landscape.md)) put the case plainly:
"There is an unambiguous de-facto standard: dbt's `staging/` → `intermediate/` → `marts/`...
Map your four names onto the standard; a bespoke scheme forfeits dbt's tests, docs, lineage,
packages and hiring pool for nothing." Google's own Dataform repository best practices
prescribe the same shape — declarations, staging, intermediate, outputs — so this is not one
vendor's house style.

### Why it was decided now

Dataset ids cannot be renamed in BigQuery. Recovering from the wrong choice means creating new
datasets and running copy jobs, which additionally require co-location. At the time of the
decision no environment had been provisioned, so the migration cost was zero; it becomes real
the moment the first environment exists. A vocabulary question with a rising, irreversible
cost is not a question to leave open.

### The mapping between the two vocabularies

| dbt / Dataform | `bql` layer | Fit |
| --- | --- | --- |
| Sources (`__sources.yml` declarations) | `raw` | **Not equivalent, and kept anyway.** dbt sources are *declarations* pointing at tables that already exist; they are not a model layer and dbt does not create them. `<slug>_raw` is the real dataset those declarations would point at. The tool creates it precisely because dbt will not. |
| `staging/` | `staging` | **Exact.** One model per source table, strictly one to one, renaming and casting only, no joins, materialised as views. dbt adds a model-naming rule recorded above: `stg_<source>__<entity>s`, one subfolder per source system. |
| `intermediate/` | `intermediate` (was `clean`) | **Renamed and redefined.** The old `clean` was described as the conformed business model that everything downstream reads from — which is dbt's *marts*, not its intermediate. dbt's intermediate is the modelling work between staging and the published outputs — joins across sources, regraining, isolated complex logic — and is not exposed. So the definition moved up into marts, and `intermediate` became a genuinely new layer carrying the work that the old `clean` and `analysis` layers had split between them. |
| `marts/` | `marts` (was `analysis`) | **Renamed, and it absorbed `clean`'s definition.** Business-conformed outputs *and* the report-shaped tables the old `analysis` layer held. dbt subdivides marts by business domain, not by conformed-versus-report-shaped, and names entities in plain English (`customers`, `orders`) without mandating `fct_`/`dim_` prefixes. |
| bronze / silver / gold (medallion) | raw / staging+intermediate / marts | **Loose only.** Strict "bronze" means raw-as-loaded, whereas dbt staging already renames and casts. Do not treat medallion terms as synonyms. |

### The two findings that settled it

**`clean` was never `intermediate`.** An earlier draft of this document called them "the same
role, different emphasis," which was too generous and would have produced a mislabelled layer.
Reading the two definitions side by side — "the conformed business model everything downstream
reads from" against "single-purpose steps not exposed in the production schema" — shows that
`clean` was marts. Adopting the vocabulary honestly therefore meant moving a definition rather
than renaming a key, which leaves `intermediate` as a genuinely new layer: the modelling work
between staging and the published outputs, which the old two-layer split had nowhere
particular to put.

**`analysis` collided with dbt outright.** dbt reserves an `analyses/` directory
(`analysis-paths` in `dbt_project.yml`) for SQL that is compiled but never materialised into
the warehouse. A `<slug>_analysis` dataset sitting beside a dbt project would mean two
unrelated things by the same name. This alone justified the rename independently of the rest.

### What was given up, and what mitigates it

The strongest argument for the old names was client readability: `clean` and `analysis` need
no gloss in the generated authorization document, where `intermediate` and `marts` do. Three
things carry that load instead — each layer's `title` is written in plain language ("Marts
(finished tables)"), the `purpose` prose that renders verbatim into the client document is
kept free of jargon, and the `layer-alias` label preserves the old vocabulary on the datasets
themselves. The client document also gained a "Stage" column so the plain-language name sits
beside every dataset id.

### Settled: the toolchain was adopted too

Adopting the **names** was separable from adopting the **toolchain**, and for a while only the
names were. That is no longer the case: `bql dbt init` generates a dbt project bound to these
layers and `bql dbt build` runs it, decided and built 2026-08-19 (D16 in
[01-product-overview.md](01-product-overview.md)).

The gap was real and first-party tooling still leaves it open — `dbt init` does not create the
staging/intermediate/marts folders, and `dbt-codegen` prints SQL to the terminal rather than
writing files — so "introspect the raw tables and write a correctly-structured project to disk"
had no off-the-shelf answer. The cost was equally real: a toolchain dependency, a
`profiles.yml`, and a second system a client may not want. It is carried as an **optional
extra**, so nothing about a plain `bql` install changes.

**The mapping was settled first, and separately.** If a transformation project is ever generated, the
layers above bind to dbt's structure exactly one way, and
[05-dbt-project-generation.md](05-dbt-project-generation.md) pins it: `raw` is a *source*
declaration and dbt never writes to it; `staging` is `stg_<source>__<entity>s` as views;
`intermediate` is `int_<entity>__<verb>`; `marts` are named by plain entity noun, subdivided by
business domain, with no `fct_`/`dim_` prefixes. Settling that separately means the vocabulary
decision made here does not have to be re-argued alongside the toolchain one.

### Migrating an environment provisioned under the old names

No environment existed when this landed, so nothing needed migrating. If one turns up:
BigQuery cannot rename a dataset, so the path is to create the new datasets, copy tables
across (source and destination must be co-located), repoint Looker Studio data sources by
hand, and delete the old datasets manually. `bql` will not do the last step — additive-only
reconciliation forbids it from deleting a dataset, including one it created.

---

## Customising a blueprint

The built-in blueprint is a starting point, not a constraint. Copy it, edit it, and point at
the copy:

```bash
python -c "import bqlooker.templates.blueprints as b, pathlib; print(pathlib.Path(b.__file__).parent)"
# copy standard.yaml out of that directory, edit it, then:
bql new --blueprint ./my-blueprint.yaml
```

Layers can be added, removed, renamed or reordered; retention and labels are per-layer;
grants can be blueprint-wide or layer-specific and are collapsed if listed in both places.

One thing the shipped blueprint deliberately does **not** contain is a real email address in
its `grants` list. That file is checked into a repository, and a blueprint shipping with a
live address is one copy-paste away from granting the wrong person access to a client's data.
Grants come from the wizard, which writes them into the saved environment config instead. A
test pins this
(`test_standard_blueprint_ships_with_no_hardcoded_grants` in
[`tests/test_blueprint.py`](../../tests/test_blueprint.py)).

---

## Related

- [01-product-overview.md](01-product-overview.md) — why the product exists and the decision log.
- [03-internal-wizard.md](03-internal-wizard.md) — how a blueprint becomes real datasets.
- [04-client-onboarding.md](04-client-onboarding.md) — the stage-two client journey.
- [05-dbt-project-generation.md](05-dbt-project-generation.md) — how these layers bind to a
  generated dbt project.
- [`prior-art-landscape.md`](../research/prior-art-landscape.md) — the dbt-standard finding
  in full, plus the buy-vs-build survey behind it.
