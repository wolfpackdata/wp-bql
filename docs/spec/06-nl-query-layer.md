# Spec 06 — natural-language query layer (skill + BigQuery MCP over the analysis layer)

**Status: future / exploratory.** This is a stage-three idea, downstream of provisioning
(stage one) and the dbt transformation workstream ([spec 05](05-dbt-project-generation.md)).
Nothing here is committed or built; it captures the design so it isn't lost, and marks the
decisions that would need making before it becomes real work.

## The idea

A client asks, in plain English — *"what were trailing-30-day sales for SKU XYZ?"* — of a
Claude project, and gets the real number, because the assistant knows which dataset to query,
what the metric means, and how to write the SQL safely against **their own** curated data.

This is the consumption layer the whole stack has been building toward. `bql` provisions the
four datasets (stage one) and generates the dbt project that fills the `analysis`/marts layer
with clean, documented outputs (spec 05). Spec 06 puts a natural-language front door on that
`analysis` layer. It is the answer to a ceiling the research already found: the
[prior-art landscape](../research/prior-art-landscape.md) shows Looker Studio can only ever
get a human to a pre-filled dashboard URL — it cannot *answer a question*. A NL query layer
can.

## Two parts: the brain and the hands

The word "skill" blurs two things that are both required:

- **The skill (brain).** Packaged instructions + knowledge: which dataset, what each mart
  table means, how each metric is defined, example question→SQL pairs, and the guardrails.
  This is text — it decides *what* to ask for. It cannot, by itself, reach BigQuery.
- **The query tool (hands).** The thing that actually executes SQL against BigQuery with
  scoped credentials and network access.

The product is the two combined: a semantic-model skill plus a BigQuery query tool, so a
plain-English question becomes a real, cost-bounded, read-only query against the client's
`analysis` layer.

## Runtime options for the hands

| Runtime | How it queries BQ | Fit |
|---|---|---|
| **BigQuery MCP server** (Google's *MCP Toolbox for Databases*, or a thin custom one) | Exposes a `run_query` tool the model calls | **Primary target** for a client-facing Claude project — connect once, the client just chats |
| **Anthropic API agent** (Wolfpack-hosted app) | App defines a `run_bigquery_query` tool; Claude decides to call it | For embedding the assistant inside a Wolfpack-owned client portal |
| **Claude Code / Agent SDK + skill** | Skill script uses the BQ Python client / `bq` | Internal / consultant use, ad-hoc analysis |

The recommended client-facing shape is **BigQuery MCP connector + a generated semantic
skill**. The other two are the same brain over different hands.

## Knowing the *right* dataset and writing *right* SQL — the dbt payoff

Reliability does not come from a smarter model; it comes from constraining and documenting the
surface. The dbt project (spec 05) is the source of truth that makes this tractable:

1. **Scope to the curated `analysis`/marts layer only** — never `raw`/`staging`. Clean names
   and descriptions are what make text-to-SQL dependable.
2. **Generate the skill's knowledge from the dbt project** — `schema.yml` column
   descriptions, model docs, and the compiled `manifest.json`. The metric catalog and the
   warehouse cannot drift because one is generated from the other.
3. **Define metrics explicitly.** "Trailing-30-day sales" hides decisions — which date
   column, gross vs. net, returns in or out, timezone. These live in the skill (or in dbt
   metrics / a semantic layer), so every answer is consistent rather than reinvented.
4. **Prefer known-good queries over free-form for common asks.** Ship the frequent questions
   as **parameterized views or table functions** in the `analysis` layer
   (e.g. `sales_trailing_30d(sku STRING)`), and have the skill call those with parameters.
   That is more reliable, cheaper, and auditable than authoring arbitrary SQL each time.
   Reserve free-form text-to-SQL for the long tail, behind the same cost/read-only guards.

## The non-negotiable contract — safety, cost, isolation

Because a **client** drives this, every one of these is required, not optional:

- **Read-only, per-client, least-privilege identity.** The query tool runs as a principal with
  `roles/bigquery.dataViewer` on *that client's* `analysis` dataset **only**, plus
  `roles/bigquery.jobUser` to run jobs — obtained by impersonating the client-created service
  account, exactly the keyless IAM model in
  [`python-bigquery-capabilities.md`](../research/python-bigquery-capabilities.md). A client
  literally cannot reach another client's data because the credential cannot.
- **Statement allowlist.** Only `SELECT` (and `CALL` of the curated table functions) is
  permitted; DML/DDL is rejected. No prompt can mutate or delete data.
- **Cost caps.** Every issued query sets `maximum_bytes_billed`; the project carries a
  bytes/day custom quota and a billing budget alert. A vague or adversarial question cannot
  trigger an expensive scan.
- **No cross-tenant surface.** One MCP config / tool identity per client environment; the
  assistant for client A is never wired to client B's project.

These four turn "let a client run SQL by talking" from a liability into a bounded, auditable
feature.

## How `bql` would generate it

`bql` already holds the environment's datasets and (per spec 05) the dbt project, so it is
positioned to emit, per client:

1. a **semantic catalog** derived from the dbt marts + `schema.yml` (+ `manifest.json`);
2. a **BigQuery MCP config** scoped to the client's `analysis` dataset, using the read-only
   impersonated identity and the cost caps above;
3. a **starter skill** carrying the metric definitions and example question→SQL pairs;
4. optionally, the **parameterized "common question" views/table functions** in the
   `analysis` layer that the skill prefers to call.

A plausible command shape, dry-by-default like the rest of the CLI:
`bql assistant init <slug>` — generate (1)–(4) for a saved environment.

## Open questions to resolve before this becomes work

1. **Which BigQuery MCP server** — Google's MCP Toolbox for Databases vs. a thin
   Wolfpack-owned one — and its auth story for per-client impersonation.
2. **Where the assistant is surfaced to the client** — a claude.ai Project with a connector,
   vs. a Wolfpack-hosted app on the Anthropic API. Determines who holds the credentials and
   the trust boundary.
3. **Metric semantics home** — plain skill text, dbt metrics, or a full semantic layer
   (SQLMesh/dbt Semantic Layer). Start with skill text + curated views; graduate only if the
   metric set grows.
4. **Evaluation** — a per-client set of question→expected-answer pairs to regression-test the
   assistant's accuracy, since text-to-SQL correctness is the product's whole value.
5. **Conversation/audit logging** — what the client asked and what SQL ran, for trust and
   debugging, without capturing sensitive result rows.

## Relationship to the rest of the plan

- **Depends on spec 05** for a documented `analysis` layer — this layer is unusable as a NL
  target without clean, described marts.
- **Complements the Looker Studio path** (spec research): dashboards for the standing
  questions, the NL assistant for the ad-hoc ones. They read the same `analysis` layer.
- **Reuses the stage-one IAM model** wholesale — read-only impersonation, no keys.
