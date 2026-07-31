# The Environment Blueprint — Dataset Layering Standard

## In one paragraph

A blueprint is the declarative description of what a standard analytics environment looks
like: which dataset layers exist, what each is for, how long data lives in each, what labels
they carry, and who gets access. The shipped `standard` blueprint defines four layers — raw,
staging, intermediate, marts — each a stage in the path from client-supplied source data to
the tables Looker Studio reads. The three transformation names are dbt's, adopted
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

**What must never happen here.** Nothing is edited by hand. No column is renamed, no type is
corrected, no row is deleted, no value is patched. If raw data is wrong, it is reloaded — not
fixed in place. Raw is append-only and is the audit trail: it is what makes it possible to
trace any number on a dashboard back to the file it came from. Nothing but the loader writes
here, and nothing but staging reads from here.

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

### Still open: whether to emit a transformation project

Adopting the **names** is separable from adopting the **toolchain**, and only the names were
adopted. Nothing in `bql` generates a dbt or Dataform project.

That remains a real opportunity — `dbt init` does not create the staging/intermediate/marts
folders, and `dbt-codegen` prints SQL to the terminal for copy-paste rather than writing
files, so "introspect the raw tables and write a correctly-structured project to disk" is
unserved by first-party tooling. It is also a real cost: a toolchain dependency, a
`profiles.yml`, and a second system a client may not want, in a product whose stated v1
workflow is transformation in local Python with loads to BigQuery. Deferred deliberately, and
tracked in [01-product-overview.md](01-product-overview.md).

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
- [`prior-art-landscape.md`](../research/prior-art-landscape.md) — the dbt-standard finding
  in full, plus the buy-vs-build survey behind it.
