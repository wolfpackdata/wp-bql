# The Environment Blueprint — Dataset Layering Standard

## In one paragraph

A blueprint is the declarative description of what a standard analytics environment looks
like: which dataset layers exist, what each is for, how long data lives in each, what labels
they carry, and who gets access. The shipped `standard` blueprint defines four layers — raw,
staging, clean, analysis — each a stage in the path from client-supplied source data to the
tables Looker Studio reads. A blueprint says nothing about a specific project or client; that
pairing happens when an environment is created. Blueprints are YAML, so "what happens when a
new BigQuery project is onboarded" is answered by editing a file rather than editing code.
One question about the layer vocabulary is deliberately left open at the end of this document.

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
| `layers` | At least one. Each has a `key`, `title`, `purpose`, optional `default_table_expiration_days`, and optional `grants`. |
| `labels` | Applied to every dataset the blueprint produces. |
| `grants` | Applied to every layer, on top of each layer's own grants. Duplicates collapse. |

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

### `<slug>_raw` — Raw landing

**What belongs here.** The source data exactly as supplied by the client, loaded without
transformation. Files, extracts, API dumps, native exports. One table per source object, with
whatever column names and types the source had.

**What must never happen here.** Nothing is edited by hand. No column is renamed, no type is
corrected, no row is deleted, no value is patched. If raw data is wrong, it is reloaded — not
fixed in place. Raw is append-only and is the audit trail: it is what makes it possible to
trace any number on a dashboard back to the file it came from. Nothing but the loader writes
here, and nothing but staging reads from here.

**Retention.** None. Tables persist until deleted deliberately. Expiring the audit trail
would defeat its purpose.

### `<slug>_staging` — Staging

**What belongs here.** Type-cast, deduplicated, renamed. One staging view or table per raw
table, strictly one to one. This is where a timestamp stored as a string becomes a TIMESTAMP,
where `cust_id_1` becomes `customer_id`, and where duplicate rows from an overlapping export
are collapsed. It is also where data-quality problems surface, because it is the first place
the data is asked to conform to a type.

**What must never happen here.** No joins across sources. No aggregation. No business logic.
A staging model that joins two raw tables has silently become a modelling layer, and the
one-to-one property that makes staging debuggable is gone.

**Retention.** 90 days by default. Staging is derived and cheap to rebuild from raw, so
letting it expire keeps storage from accumulating without limit. Change this in the blueprint
when a client's rebuild cost makes it the wrong trade.

### `<slug>_clean` — Clean / modelled

**What belongs here.** The conformed business model. Joined, deduplicated entities at an
agreed grain with agreed names — the single definition of "a customer," "an order," "a
session" that the rest of the project trusts. Everything downstream reads from here rather
than from staging.

**What must never happen here.** No report-shaped tables. A table that exists to answer one
question, or to feed one chart, belongs in analysis. Clean is where the shared definitions
live; the moment it starts carrying question-specific aggregates, every dashboard becomes
coupled to it and it stops being safe to change.

**Retention.** None. This is the layer with the most expensive logic in it.

### `<slug>_analysis` — Analysis / serving

**What belongs here.** Curated, aggregated tables and views shaped for a specific question or
dashboard. Wide, denormalized, pre-joined — whatever makes the chart fast and the field list
comprehensible to someone who is not an engineer.

**What must never happen here.** Nothing else reads from analysis. It is a leaf. A clean-layer
model that reads from an analysis table has inverted the dependency and will break when
someone reshapes a dashboard.

**Retention.** None.

**This is the only layer Looker Studio connects to.** Pointing a dashboard at clean or staging
couples the dashboard to a schema that is expected to churn, and the breakage surfaces as a
broken chart in front of a client rather than as a failing build. `bql looker` resolves the
analysis layer specifically and refuses to guess if a blueprint has no layer with that key —
see [03-internal-wizard.md](03-internal-wizard.md).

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
| `layer` | The layer key | `raw` |
| `client` | The client name, if the environment has one | `acme-corp` |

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
(one object per source object, in full). Raw is the audit trail and must not expire; clean and
analysis hold the expensive logic and the client-visible outputs.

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

## The open question: this vocabulary versus dbt's

**This is not resolved, and this document does not resolve it.** It is an open decision for
the owner, tracked as an open question in Notion.

The prior-art research
([`prior-art-landscape.md` §2](../research/prior-art-landscape.md)) reaches a clear
recommendation that the current implementation does not follow. Its finding, quoted: "There is
an unambiguous de-facto standard: dbt's `staging/` → `intermediate/` → `marts/`... Map your
four names onto the standard and **generate a real dbt project**; a bespoke scheme forfeits
dbt's tests, docs, lineage, packages and hiring pool for nothing." Google's own Dataform
repository best practices prescribe the same shape — declarations, staging, intermediate,
outputs — so this is not a single vendor's convention.

### The mapping between the two vocabularies

| dbt / Dataform | `bql` layer | Fit |
| --- | --- | --- |
| Sources (`__sources.yml` declarations) | `raw` | **Not equivalent.** dbt sources are *declarations* pointing at tables that already exist; they are not a model layer and dbt does not create them. `raw` is a real dataset that the tool creates and the loader writes to. The two coincide in practice — a dbt project's sources would point at `<slug>_raw` — but they are different kinds of thing. |
| `staging/` | `staging` | **Close to exact.** One model per source table, strictly one to one, renaming and casting only, no joins, materialized as views. dbt's convention adds a naming rule this spec does not: `stg_[source]__[entity]s.sql`, with a subfolder per source system. |
| `intermediate/` | `clean` | **Same role, different emphasis.** dbt's intermediate layer is explicitly a set of single-purpose steps — regrain, pivot, fan out, isolate complex logic — and is not exposed in the production schema. `clean` is described as the conformed business model, which is a slightly more finished thing. |
| `marts/` | `analysis` | **Close.** Business-conformed outputs. Note that dbt's official guide names marts by entity in plain English (`customers.sql`, `orders.sql`) and **does not** mandate `fct_`/`dim_` prefixes — that is community convention, not the standard. |
| bronze / silver / gold (medallion) | raw / staging+clean / analysis | **Loose only.** Strict "bronze" means raw-as-loaded, whereas dbt staging already renames and casts. Do not treat medallion terms as synonyms. |

### The tradeoff

**Arguments for adopting dbt's vocabulary and generating a dbt project.** The layering is
already the standard, so a new analyst or a subcontractor recognizes the structure without a
briefing. Generating a real dbt project brings tests, generated docs, lineage graphs, and the
package ecosystem for free — none of which a bespoke scheme gets. It is also a genuine
scaffolding gap: `dbt init` does *not* create the staging/intermediate/marts folders, and
`dbt-codegen` prints SQL to the terminal for copy-paste rather than writing files, so
"introspect the client's raw tables and write a correctly-structured dbt project to disk" is
unserved by first-party tooling. And a client who later hires an in-house analytics engineer
inherits something standard rather than something proprietary.

**Arguments for keeping raw / staging / clean / analysis.** The four names are the ones in the
recorded product description, and they are self-explanatory to a client reading the generated
authorization document — "clean" and "analysis" need no gloss, where "intermediate" and
"marts" do. The layers here are *datasets*, not model folders: dbt's names describe directory
structure in a repository, and mapping them onto BigQuery dataset ids is a choice, not an
inheritance. Adopting dbt fully also means taking on a dependency, a `profiles.yml`, and a
second toolchain the client may not want, in a product whose stated first workflow is
transformation in local Python with loads to BigQuery — which is not a dbt shape at all.
Finally, the two are not mutually exclusive: the research itself suggests exposing both
vocabularies as labels over one generated structure.

**What a decision would need to settle.** Whether the dataset ids themselves change; whether
`bql` gains a dbt-project emitter and, if so, whether it is the primary artifact or an
optional one; whether Dataform is offered as a second emitter for BigQuery-only clients with
no appetite for a Python toolchain; and how the generated client documentation describes the
layers under either scheme.

**Until it is decided, the implementation stands as documented above.** The layer keys are a
blueprint field, so a change of vocabulary is a YAML edit plus a migration decision for
already-provisioned environments — not a rewrite.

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
- [`prior-art-landscape.md`](../research/prior-art-landscape.md) — the dbt-standard finding
  in full, plus the buy-vs-build survey behind it.
