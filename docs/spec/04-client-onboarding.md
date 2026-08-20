# Stage Two — Client Onboarding and Authorization

> **NOT YET BUILT.** Everything in this document is design, written in the future tense. No
> command described here exists, and no code in [`src/bqlooker/`](../../src/bqlooker/)
> implements it. The one stage-two artifact that does exist today is the generated
> `client-authorization.md` document, described in
> [03-internal-wizard.md](03-internal-wizard.md) — and even that is written for a client to
> follow by hand, not for a tool to drive.

## In one paragraph

Stage two is the client-facing half: the sequence by which a client authorizes a consultant to
work inside their own Google Cloud project, the way their raw data reaches that project, and
the tooling that makes both sequences short, honest, and reversible. The consultant will never hold administrative rights in the client's
org, so the design is not "automate the grants" — it is "detect precisely what is missing,
explain it in the client's language, hand their admin one script to paste, and verify the
result." The recording asks for exactly this: "send the client instructions or even something
slightly automated they can just run, which walks them through the BigQuery connection and the
permissions that they'll have to update on their side." The hard parts are not the BigQuery
calls; they are billing linkage, organization policy, and OAuth consent — all of which need a
human with rights a contractor will not have.

---

## The premise, restated for stage two

The client owns the project, the data, the transformation logic and the dashboards. The
consultant is a guest. Every grant the consultant receives will be one the client can see in a
single Cloud Console screen and delete without notice, without a support ticket, and without
involving the consultant. The generated documentation exists to make that true in the client's
understanding as well as in the IAM policy.

The prior-art research is blunt about where the value sits: "Consultant access — BUILD; this is
the actual differentiator. No product packages 'grant an outside consultant least-privilege
BigQuery access to a client-owned project, with client-readable paperwork.'" It goes further
about the domain-restricted-sharing policy below: "This single item probably justifies the
product."

---

## The client-side authorization journey

The intended sequence, in the order it will be asked of the client. Steps 1 through 3 are the
client's; steps 4 and 5 are the consultant's; step 6 is shared.

**1. Confirm the project and the location.** The client names an existing Google Cloud project,
or creates one. The consultant confirms the BigQuery location before anything is created,
because a dataset's location is set at creation and cannot be changed afterwards — recovery
means recreate and copy, and copy jobs require co-location. This is the one irreversible
decision in the whole flow, and it will be asked first, in writing, with the answer echoed
back.

**2. Enable the BigQuery API and confirm billing.** Technically scriptable, practically the
client's job on a fresh project: enabling a service needs `roles/serviceusage.serviceUsageAdmin`,
and the Service Usage API must itself already be enabled on the calling project — a
chicken-and-egg normally broken once, by hand or by `gcloud`. Billing linkage is harder still
and is treated separately below. BigQuery has a free tier, but a project with no billing account
attached cannot run queries at all.

**3. Create a service account and grant the consultant permission to impersonate it.** This is
the pivot of the whole design. The client creates a service account in *their own* project,
grants it the BigQuery roles the work needs, grants it `roles/storage.objectAdmin` on the
landing bucket and `roles/iam.serviceAccountTokenCreator` **on itself** (which is what makes
keyless upload-URL signing possible), and grants the consultant's Google identity
`roles/iam.serviceAccountTokenCreator` **on that service account only**. No key is ever
created, nothing is downloaded, and no secret leaves the client's project. Every action the
consultant takes is attributable to both the human identity and the service account in the
client's own audit logs. Revocation is deleting one binding.

The service account will live in the client's project, not the consultant's. Cross-project
service account usage is restricted by an org policy that is **enforced by default** and
configurable only at project level, and disabling it also places a lien on the project
preventing its deletion. Asking a client to relax that is a worse conversation than putting the
service account where it belongs.

**4. Consultant verifies.** `bql doctor` against the client project, extended for stage two
(see the gap-handling section), confirms the identity in use, the permissions actually held, the
APIs enabled, the billing state, and whether the chosen location is permitted. It will report a
checklist, not a stack trace. Anything missing is named with the exact remediation.

**5. Consultant provisions.** `bql plan`, reviewed, then `bql apply --no-dry-run`. Additive
only: no dataset the tool did not create is deleted, no access entry it did not add is removed.
The plan output doubles as the change review the client may reasonably ask for before granting
access to their data.

**6. Looker Studio.** The consultant sends a Linking API URL. The client (or the consultant, if
they have been given access) opens it, lands on an unsaved report bound to the analysis
datasets, and clicks "Edit and share" once to own a copy. There is no way to skip that click.

---

## How the client's raw data reaches the project

**Every piece of client data lands in a Cloud Storage bucket in the client's own project, and
BigQuery is loaded from that bucket. The client is never asked to load into BigQuery.** The
bucket, its enforced settings, and the reasoning are specified in
[02-environment-blueprint.md](02-environment-blueprint.md#the-landing-bucket); what follows is
only what stage two asks of the client.

Three paths, offered in this order. The consultant picks one per engagement rather than
presenting a menu — being asked to choose a file-transfer mechanism is not a good first
impression of a data engagement.

**1. A link we send you.** A short-lived signed upload URL bound to one path in the bucket.
The client needs no Google Cloud account, no login, and no permission at all — which makes
this the only path that works when the person holding the data is not the person who
administers the cloud project. It is also the path with the least to explain.

*The mechanism, decided 2026-08-19.* A signed PUT URL is not something a non-technical person
can use by clicking it, so the link a client receives is **a page on their own subdomain** —
`c555.wolfstrategyllc.com` — which carries the signed URL and gives them a file picker. Client
codes rather than client names keep the hostname from disclosing who the client is.

The page carries a **signed POST policy** and a plain HTML form — not the signed `PUT` URL the
CLI issues today. The two are different artifacts, and the difference is the whole point: a
`PUT` URL is not clickable (clicking issues a `GET`, and the signature is bound to `PUT`), and
uploading to one from a browser needs JavaScript, which in turn needs **CORS configured on the
bucket**. A cross-origin form post has always been permitted without CORS, so the policy form
needs no bucket configuration at all. *If the form is ever replaced with a `fetch`-based
uploader to gain a progress bar, CORS returns — that is the trade.*

Pages are hosted per client behind **Cloudflare**, at a subdomain keyed by an opaque client
code rather than the client's name, so a hostname never discloses who a client is.

**Not built yet**, and until it is, "we send you a link" holds only for a client comfortable at
a terminal; `bql upload-url` prints the `curl` invocation alongside the URL for that case.

One constraint shapes the build and is worth stating because it is easy to discover late: a
signed policy cannot outlive **seven days**. Rather than answer that with a backend that mints
one on demand, the page is **regenerated per delivery** — which costs little, since links are
already single-purpose and short-lived by design and a delivery already involves a request to
us. A signing service remains available as a later upgrade.

**The page URL is itself a credential.** It carries upload authority for one path, so it wants
the same handling the raw link did: one recipient, short-lived, never indexed.

**2. Your own FTP/SFTP server.** For clients whose IT or security policy dictates how data
leaves their systems. They host the files and issue us credentials; we collect. Nothing is
pushed to us and we host nothing, which is usually the reassurance their security team is
actually asking for. We ask for a dedicated account scoped to one directory, read-only where
their server supports it, and never a reused administrator login. Their credentials are stored
in Google Secret Manager **in their own project** and referenced at runtime — never written to
disk, never in a repo, never in Notion, never in email.

**3. Upload to the bucket yourself.** For clients who already have Cloud Storage access and
prefer to self-serve. Console uploads are capped per file and have no wildcard support, so
this suits occasional small deliveries rather than a recurring bulk feed.

Whichever path is used, the delivered object is kept byte for byte under its original name,
and the raw table records which object and which generation it was loaded from. That link is
what makes "we can trace this number back to the file you sent" a demonstrable claim rather
than a reassuring one.

---

## Which roles the consultant needs, and why

Two levels, and conflating them is the single most common source of confusing "permission
denied" errors.

### Project level

| Role | Why |
| --- | --- |
| `roles/bigquery.jobUser` | Runs queries and load jobs. It grants **no data access at all** — but without it, no query can execute, including a read-only one. This must be at project level; there is no dataset-scoped equivalent. |
| `roles/bigquery.metadataViewer` | Lists datasets and tables and reads their schemas, so the tooling can see what exists before changing anything. Pre-flight and plan both depend on it. |
| `roles/iam.serviceAccountTokenCreator` **on the one service account** | Lets the consultant impersonate the client-created service account. Scoped to that single service account, never granted at project level. |

### Dataset level, on the named datasets only

| Role | Why |
| --- | --- |
| `roles/bigquery.dataEditor` | Creates and loads the tables that hold the client's data and updates them as the analysis develops. Scoped to the environment's own datasets. |
| `roles/bigquery.dataViewer` | The read-only alternative, for engagements that start read-only. The consultant will not be able to create the datasets, so the client creates them or widens access later. |

### Bucket level, on the landing bucket only

| Role | Granted to | Why |
| --- | --- | --- |
| `roles/storage.objectAdmin` | The engagement service account | Writes collected files into the bucket and reads them back to load them. Scoped to the one bucket, never at project level. |
| `roles/storage.objectViewer` | The consultant's own identity | Sees what arrived and diagnoses a failed load, without being able to alter the audit trail. |
| `roles/iam.serviceAccountTokenCreator` | The engagement service account, **on itself** | The one non-obvious grant in the whole bootstrap. Keyless V4 URL signing goes through the IAM `signBlob` API, which requires the service account to be able to mint tokens for itself. Without it the only way to sign is a downloaded key file, which this product does not do. |

`roles/storage.admin` is not asked for: it carries `setIamPolicy` on the bucket, which is a
privilege-escalation primitive for the same reason `roles/resourcemanager.projectIamAdmin` is
at project level.

The working combination is **`jobUser` at project level plus `dataViewer`/`dataEditor` scoped
to specific datasets, plus `objectAdmin` scoped to the one bucket**. Automating that split correctly is real value; getting it wrong produces
a consultant who can see the data but not query it, or query but see nothing.

### Roles the consultant will explicitly not ask for

`roles/bigquery.admin` is more than the work needs. `roles/resourcemanager.projectIamAdmin`
carries `setIamPolicy` and is effectively a privilege-escalation primitive — a consultant who
holds it can grant themselves anything, which defeats the point of the arrangement. Domain-wide
delegation will be explicitly excluded and explicitly named as excluded in the generated
document: it grants an app access to Workspace user data (Gmail, Drive, Calendar) without user
consent, Cloud IAM still gates BigQuery regardless, and asking a client for it to reach BigQuery
is both unnecessary and alarming. Owner and Editor are not on the table.

*(One narrow exception the research flags: the Looker Studio **API** — asset search and
permissions, not report creation — does require domain-wide delegation. Any future use of it
would be a separate, separately-justified ask, not part of this journey.)*

---

## The generated client documentation

Today, `bql docs` produces a static `client-authorization.md` describing a console-driven
grant of three project-level roles. Stage two will restructure it around the impersonation
model above and add three things it does not have:

- **A named remediation for each detected blocker**, filled in from the pre-flight result
  rather than listed generically — so a client whose org restricts locations reads about their
  restriction, not about all possible restrictions.
- **A copy-paste `gcloud` bootstrap script** for their admin (below), emitted alongside the
  prose rather than embedded in it.
- **A revocation section that names the exact bindings created**, by principal and resource, so
  removing access is a checklist rather than an audit.

What will not change: the document stays audience-first. Plain language, no internal
references, every role paired with an honest reason, revocation instructions present and not
buried. The current template already enforces this — a test pins that the client document
carries no internal references, and templates render with `StrictUndefined` so an unfilled
placeholder fails the render rather than shipping a blank to a client.

A second generated artifact is worth considering: a short **engagement summary** the client can
keep, recording what was provisioned, where, in which location, under which identity, and on
what date.

---

## Handling the gaps

The capability research
([`python-bigquery-capabilities.md` §3](../research/python-bigquery-capabilities.md))
catalogues twelve places where Python cannot act. Every one of them fails at *runtime* with a
403 unless it is detected up front. Stage two's job is to convert each from a mid-provision
failure into a handoff step.

| Gap | What stage two will do |
| --- | --- |
| **Billing account linkage (G1)** | Never attempt it silently. Detect an unlinked project by reading the project's billing info and finding an empty billing account name, then stop with a named instruction: which console page, which role their admin needs. Linking requires `billing.resourceAssociations.create` **on the billing account** plus `resourcemanager.projects.createBillingAssignment` on the project, and a contractor is essentially never a Billing Account User in a client org. For the consultant's own projects, an optional flag may attempt the link and degrade gracefully on 403. *Caveat carried forward: the research could not confirm whether `google-cloud-billing` 1.20.0 exposes `updateProjectBillingInfo` in its hand-written surface — the API method exists, the Python method name is unverified.* |
| **Project creation (G2)** | Not required, ever. The flow takes an existing project id. Creating one is offered only in the consultant's own org, where the parent resource is known — and note that service accounts cannot create projects outside an organization at all, and soft-deleted projects keep counting against quota for 30 days. |
| **Organization policy generally (G3)** | Cannot be worked around, only detected. Pre-flight will attempt a dry-run dataset create in the chosen location and translate a location-restriction error into plain English: "your organization restricts resources to region X." |
| **Domain-restricted sharing** | See the dedicated section below — the most likely blocker of all. |
| **OAuth consent screen and app verification (G4)** | Avoided rather than solved. ADC plus impersonation needs no OAuth client of the consultant's at all. If an installed-app flow is ever added, one OAuth client will be registered under the consultancy's own project with the consent screen set to **Internal**, which skips verification for sensitive scopes. Note that the IAP OAuth Admin APIs — the one programmatic brand-creation path that existed — were shut down in March 2026, so consent-screen setup is a console workflow done once, by hand. |
| **A user consenting to scopes (G5)** | Interactive by definition. It cannot be headless and will not be presented as though it could. |
| **Looker Studio report creation (G6)** | No API exists. Ship a curated template report, emit a Linking API URL, and tell the user they will click "Edit and share" once. Also emit the raw parameter set so the consultant can rebuild the link by hand. Product copy will not promise dashboard automation. |
| **Looker (Google Cloud core) (G7)** | Out of scope. It requires a completed annual contract with Google Cloud Sales, per-edition project quota, and roughly an hour to provision; the edition cannot be changed after creation. If a client already owns an instance, integrate against it via `looker-sdk` rather than provisioning one. |
| **Granting access on a project you don't administer (G8)** | The consultant will not hold `resourcemanager.projects.setIamPolicy`, and no amount of Python substitutes for it. This is exactly what the bootstrap script is for. |
| **Enabling APIs on a fresh project (G9)** | Scriptable with `roles/serviceusage.serviceUsageAdmin`, but the Service Usage API must itself already be enabled on the calling project. Treated as a client-admin bootstrap step, included in the script. Batch enable is capped at 20 services per call, which this product will never approach. |
| **Quota increases (G10)** | Treated as an asynchronous human process. Detect the specific `quotaExceeded` reason, name the quota, link the console page, and never retry-loop — requests go to human review with an emailed decision. |
| **Dataset location (G11)** | Not a permission gap but an impossibility. Already handled in stage one: an explicit wizard prompt, the choice recorded in the environment JSON, and both pre-flight and the planner refusing to emit an update that would certainly fail. |
| **Workspace-level admin (G12)** | Out of reach for a contractor and not requested. Creating users, groups or domain-wide delegation requires the Admin SDK, separate consent, and super-admin rights. |

### The domain-restricted-sharing policy

The org policy constraint `constraints/iam.allowedPolicyMemberDomains` blocks any IAM binding
to a principal outside the allowed domains — and **for organizations created on or after
2024-05-03 it is enforced by default, with the org's own domain as the only allowed value.**

The practical consequence: granting `consultant@wolfstrategyllc.com` any role in such a client's
project **fails out of the box**, no matter how modest the role, until one of their org admins
amends the policy — adding the consultant's Workspace customer ID to the allowed values, or
overriding the constraint at the folder or project level. Newer equivalents exist as the
`iam.managed.allowedPolicyMembers` managed constraint and as custom policies on
`iam.googleapis.com/AllowPolicy`.

Stage two will detect this failure mode specifically — the 403 shape is distinctive — and the
generated client document will carry the exact remediation, naming the constraint, the customer
ID to add, and the level at which the override can be scoped. A consultant who has to discover
this live, on a call, looks unprepared; a document that anticipates it looks like someone who
has done this before.

---

## The gcloud bootstrap script

The single highest-leverage feature for client-project mode, per the capability research: one
copy-paste for the client's admin, one revoke command at the end.

`bql` will emit a shell script, parameterized from the environment definition, that the client's
admin reviews and runs. It will:

1. Enable the required APIs on the project: `bigquery.googleapis.com`,
   `storage.googleapis.com` for the landing bucket, and `iamcredentials.googleapis.com` for
   keyless URL signing.
2. Create a dedicated service account in the client's project, named for the engagement.
3. Add project-level IAM bindings to that service account for `roles/bigquery.jobUser` and
   `roles/bigquery.metadataViewer`.
4. Create the landing bucket, co-located with the datasets, with uniform bucket-level access
   on, public access prevention enforced, and object versioning on.
5. Grant the service account `roles/storage.objectAdmin` **on that bucket**, and the
   consultant's identity `roles/storage.objectViewer` on the same bucket.
6. Grant the service account `roles/iam.serviceAccountTokenCreator` **on itself**, with a
   comment explaining that this is what allows upload URLs to be signed without a key file.
7. Grant the consultant's identity `roles/iam.serviceAccountTokenCreator` on that service
   account — and nothing else, at no other scope.
8. Print the service account email for the consultant to set as
   `BQL_IMPERSONATE_SERVICE_ACCOUNT`, and the bucket name.
9. End with the commented-out revoke commands, so the offboarding path ships in the same file
   as the onboarding path.

Steps 4 through 6 are the ones a cautious admin will pause on, so the script's comments carry
the reason for each rather than just the effect — particularly the self-impersonation grant in
step 6, which looks stranger than it is.

Design constraints on the script. It will be **readable by a cautious admin** — one command per
line, a comment above each explaining what it does and why, no cleverness, no pipes into shells,
no downloads. It will be **idempotent**, so a re-run after a partial failure is safe. It will
**never create a service account key**, and it will say in a comment that it deliberately does
not. It will be **shown, not executed**: the tool prints or writes the file for a human to run.
Shelling out to `gcloud` invisibly is what makes an audit story murky; printing the command the
user runs themselves keeps it clean and works when `gcloud` is not installed.

One thing to say in the script's own header, because it surprises people: `gcloud`'s own
authentication is separate from ADC. An admin may need both `gcloud auth login` and
`gcloud auth application-default login` depending on what else they are doing.

---

## How access is revoked

Revocation must be something the client can do alone, in under a minute, without asking.

**The primary path — one binding.** Delete the `roles/iam.serviceAccountTokenCreator` grant on
the engagement's service account. The consultant can no longer mint tokens as that service
account, and every path into the project closes at once. The service account itself, the
datasets, the tables and the transformation logic all remain — they are the client's.

**The thorough path.** Delete the service account entirely, which additionally stops anything
that was running as it, and remove any dataset-level ACL entries and bucket IAM bindings
naming the consultant's own address. The generated document will list these by principal and resource so the client can
verify rather than trust.

**What revocation does not touch.** Data, tables, views, labels, dashboards, the Looker Studio
reports the client owns, and every original file ever delivered — the landing bucket and its
contents are in the client's project and stay there. Nothing was ever copied out; there is
nothing to claw back and nothing to migrate off.

**What the consultant should do on their side.** Unset `BQL_IMPERSONATE_SERVICE_ACCOUNT`,
archive the environment JSON and its generated documents, and — for a genuinely clean
offboarding — hand the client the internal runbook too, since by then it contains nothing they
are not entitled to know.

`bql` will not perform revocation. Removing access is a decision a human should make in the
console, with the audit trail that carries, and the tool's additive-only reconciliation model
already forbids it from removing an access entry it did not add.

---

## Open risks

**Unverified Google behavior carried forward from the research.** The Linking API host is
documented as the legacy `datastudio.google.com` while `lookerstudio.google.com` is the current
product hostname and is believed to work — both forms must be tested against a real report
before any generated URL is sent to a client. Whether `google-cloud-billing` exposes
`updateProjectBillingInfo` in its Python surface is unconfirmed. Whether
`datastudio.googleapis.com` publishes a discovery document usable by `google-api-python-client`
is assumed, not verified. Several BigQuery quota figures are second-hand because the canonical
quotas page would not render for automated fetching, and must be confirmed by a human before
any of them is hard-coded.

**Third-party Data Transfer Service pricing is unpublished.** First-party connectors are free;
third-party connectors move to consumption-based slot-hour billing as each reaches GA, and the
per-slot-hour rate is not published. Provisioning a third-party DTS connector on a client's
behalf therefore commits them to a cost the consultant cannot quote. Do not do it without an
explicit, written client decision.

**Looker Studio Pro's per-project licence binding.** Google confirms that a Pro subscription is
associated with one and only one Google Cloud project, and that licences are billed monthly
whether used or not. For a consultant running project-per-client, that multiplies. The widely
reported $9/user/month figure could not be confirmed on any Google-owned page. Surface the
structure in the generated documentation and let the client decide knowingly.

**Template report fragility.** A Looker Studio copy does not create a copy of the data source,
and mismatched schemas break charts. Any curated template therefore imposes a contract: the
generated analysis datasets must present identical field names per template, or every copy
breaks on arrival. Nothing in the tool enforces that today.

**Org policy is a client decision the consultant cannot influence.** If a client's org admin
declines to amend domain-restricted sharing, the engagement cannot proceed on this model at
all. The fallback — the client creating a user account in their own domain for the consultant —
changes the trust story materially and should be discussed openly rather than improvised.

**Scale of the trust ask.** Even a minimal, well-explained ask is still "add an outside person
to our cloud account." The generated document is the mitigation, and its honesty is the product.
Any drift between what the document says the consultant can do and what the bindings actually
permit is the failure that would matter most.

---

## Related

- [01-product-overview.md](01-product-overview.md) — the premise and the decision log.
- [02-environment-blueprint.md](02-environment-blueprint.md) — what gets provisioned.
- [03-internal-wizard.md](03-internal-wizard.md) — stage one, which is built.
- [`python-bigquery-capabilities.md`](../research/python-bigquery-capabilities.md) — the twelve
  gaps, the authentication ranking, and the workarounds in full.
- [`prior-art-landscape.md`](../research/prior-art-landscape.md) — the consultant-access section
  and the domain-restricted-sharing finding.
