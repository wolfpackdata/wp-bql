"""The real Cloud Storage gateway.

``google.cloud.storage`` is imported lazily inside the constructor, exactly as the BigQuery
gateway does, so the package imports cleanly without the ``gcp`` extra and the failure, when
it comes, is an instruction rather than an ImportError traceback.

The landing bucket holds the only copy of a client's original files, so this module is
written to be incapable of destroying them: there is no delete method, `update_bucket` never
removes an IAM binding or a label it did not add, and it never turns versioning off.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from ..errors import BqlError, GoogleCloudUnavailable, PreflightError
from ..loading import ObjectInfo
from .auth import DEFAULT_SCOPES, resolve_credentials
from .gateway import (
    ENFORCED_PUBLIC_ACCESS_PREVENTION,
    ENFORCED_UNIFORM_BUCKET_LEVEL_ACCESS,
    ENFORCED_VERSIONING,
    BucketState,
)

# The permissions an apply needs on Cloud Storage. Probed as a set so `bql doctor` names
# every gap in one pass rather than one failed run at a time.
REQUIRED_STORAGE_PERMISSIONS = [
    "storage.buckets.create",
    "storage.buckets.get",
    "storage.buckets.update",
    "storage.buckets.getIamPolicy",
    "storage.buckets.setIamPolicy",
]


class StorageGateway:
    """Talks to real Cloud Storage in one project."""

    def __init__(self, project_id: str, impersonate_service_account: str | None = None) -> None:
        try:
            from google.cloud import storage
        except ImportError as exc:  # pragma: no cover - exercised only without the gcp extra
            raise GoogleCloudUnavailable(str(exc)) from exc

        resolved = resolve_credentials(impersonate_service_account, DEFAULT_SCOPES)
        self._storage = storage
        self._project_id = project_id
        self.credential_source = resolved.source
        self._client = storage.Client(project=project_id, credentials=resolved.credentials)

    @property
    def project_id(self) -> str:
        return self._project_id

    # ---- reads -----------------------------------------------------------------------

    def get_bucket(self, name: str) -> BucketState | None:
        from google.api_core import exceptions as api_exceptions

        try:
            bucket = self._client.get_bucket(name)
        except api_exceptions.NotFound:
            return None
        except api_exceptions.Forbidden as exc:
            # A bucket name is globally unique, so a 403 here often means the name belongs to
            # somebody else entirely rather than that permissions are missing. Say both.
            raise BqlError(
                f"Not permitted to read bucket {name!r}. Either the caller lacks "
                f"storage.buckets.get in project {self._project_id!r}, or the name is already "
                f"taken by another Google Cloud customer — bucket names are globally unique. "
                f"({exc.message})"
            ) from exc

        return BucketState(
            name=bucket.name,
            location=bucket.location or "",
            storage_class=bucket.storage_class or "STANDARD",
            labels=dict(bucket.labels or {}),
            uniform_bucket_level_access=bool(
                bucket.iam_configuration.uniform_bucket_level_access_enabled
            ),
            public_access_prevention=str(
                bucket.iam_configuration.public_access_prevention or "inherited"
            ),
            versioning_enabled=bool(bucket.versioning_enabled),
            lifecycle_rules=list(bucket.lifecycle_rules or []),
            iam_bindings=self._read_iam(bucket),
        )

    def _read_iam(self, bucket: Any) -> dict[str, list[str]]:
        from google.api_core import exceptions as api_exceptions

        try:
            policy = bucket.get_iam_policy(requested_policy_version=3)
        except api_exceptions.Forbidden:
            # Reading the policy is a separate permission from reading the bucket. Returning
            # an empty map rather than raising keeps `bql plan` usable for someone who can
            # see the bucket but not its policy; the plan then proposes bindings that already
            # exist, which is additive and therefore harmless.
            return {}
        return {binding["role"]: sorted(binding["members"]) for binding in policy.bindings}

    # ---- writes ----------------------------------------------------------------------

    def create_bucket(self, state: BucketState) -> None:
        bucket = self._client.bucket(state.name)
        self._apply_managed_fields(bucket, state)
        self._client.create_bucket(bucket, location=state.location)
        self._merge_iam(state)

    def update_bucket(self, state: BucketState) -> None:
        bucket = self._client.get_bucket(state.name)
        self._apply_managed_fields(bucket, state)
        bucket.patch()
        self._merge_iam(state)

    def _apply_managed_fields(self, bucket: Any, state: BucketState) -> None:
        """Set the fields this tool manages, with the three protections non-negotiable.

        The enforced values are written from the module constants rather than from ``state``,
        so no caller — including a future one that builds a ``BucketState`` by hand — can
        provision a bucket without them.
        """
        bucket.storage_class = state.storage_class
        bucket.labels = dict(state.labels)
        bucket.versioning_enabled = ENFORCED_VERSIONING
        bucket.iam_configuration.uniform_bucket_level_access_enabled = (
            ENFORCED_UNIFORM_BUCKET_LEVEL_ACCESS
        )
        bucket.iam_configuration.public_access_prevention = ENFORCED_PUBLIC_ACCESS_PREVENTION
        if state.lifecycle_rules:
            bucket.lifecycle_rules = list(state.lifecycle_rules)

    def _merge_iam(self, state: BucketState) -> None:
        """Add the desired bindings without removing anything already there.

        Read-modify-write on the whole policy is the only shape the API offers, which makes
        it uncomfortably easy to delete a binding by omission. Nothing here removes a role or
        a member: the observed policy is the base, and the desired members are added to it.
        """
        if not state.iam_bindings:
            return

        bucket = self._client.bucket(state.name)
        policy = bucket.get_iam_policy(requested_policy_version=3)
        existing = {binding["role"]: binding for binding in policy.bindings}

        changed = False
        for role, members in state.iam_bindings.items():
            binding = existing.get(role)
            if binding is None:
                policy.bindings.append({"role": role, "members": set(members)})
                changed = True
                continue
            for member in members:
                if member not in binding["members"]:
                    binding["members"].add(member)
                    changed = True

        if changed:
            bucket.set_iam_policy(policy)

    # ---- permissions -----------------------------------------------------------------

    def check_permissions(self, permissions: list[str]) -> set[str]:
        """Which of these the caller holds on the project, via Cloud Resource Manager.

        Project-level rather than bucket-level on purpose: the bucket usually does not exist
        yet when pre-flight runs, and ``storage.buckets.create`` is a project permission in
        any case.
        """
        try:
            from google.cloud import resourcemanager_v3
        except ImportError as exc:  # pragma: no cover - exercised only without the gcp extra
            raise GoogleCloudUnavailable(str(exc)) from exc

        from google.iam.v1 import iam_policy_pb2

        client = resourcemanager_v3.ProjectsClient()
        request = iam_policy_pb2.TestIamPermissionsRequest(
            resource=f"projects/{self._project_id}", permissions=permissions
        )
        response = client.test_iam_permissions(request=request)
        return set(response.permissions)

    def get_object(self, bucket: str, object_path: str) -> ObjectInfo | None:
        """What Cloud Storage knows about one delivered object.

        ``reload()`` rather than trusting the lazily-constructed blob, because the fields the
        manifest needs — generation, size, update time — are only populated by a real GET.
        """
        from google.api_core import exceptions as api_exceptions

        blob = self._client.bucket(bucket).blob(object_path)
        try:
            blob.reload()
        except api_exceptions.NotFound:
            return None

        return ObjectInfo(
            uri=f"gs://{bucket}/{object_path}",
            # Stringified deliberately: a generation is a 19-digit integer that survives a
            # round trip through JSON and a spreadsheet intact only as text.
            generation=str(blob.generation or ""),
            size_bytes=int(blob.size or 0),
            updated_at=blob.updated or datetime.now(UTC),
            content_type=blob.content_type or "",
        )

    def list_object_sizes(self, bucket: str, prefix: str) -> dict[str, int]:
        return {
            blob.name: int(blob.size or 0)
            for blob in self._client.list_blobs(bucket, prefix=prefix)
        }

    def upload_object(
        self, bucket: str, object_path: str, data: bytes, content_type: str = ""
    ) -> ObjectInfo:
        """Write bytes to the landing bucket.

        ``if_generation_match=None`` is *not* passed: an overwrite is allowed, because
        versioning is enforced on this bucket, so the previous object still exists and the
        replacement gets a new generation. Blocking the overwrite instead would leave a
        changed file uncollectable.
        """
        blob = self._client.bucket(bucket).blob(object_path)
        blob.upload_from_string(data, content_type=content_type or None)
        blob.reload()
        return ObjectInfo(
            uri=f"gs://{bucket}/{object_path}",
            generation=str(blob.generation or ""),
            size_bytes=int(blob.size or 0),
            updated_at=blob.updated or datetime.now(UTC),
            content_type=blob.content_type or "",
        )

    # ---- signing ---------------------------------------------------------------------

    def sign_upload_url(
        self, bucket: str, object_path: str, expires_in: timedelta, method: str = "PUT"
    ) -> tuple[str, str]:
        """Sign a V4 upload URL without a key file, via the IAM ``signBlob`` API.

        Signing needs a private key. There are exactly two ways to get one, and this method
        supports only the second:

        * **A downloaded service-account key.** Refused outright below. Google's own ranking
          puts downloaded keys last on non-repudiation grounds — an audit log cannot tell who
          used a key — and org policy blocks their creation by default for organizations
          created on or after 2024-05-03, so a key-based flow would not onboard at many
          clients anyway.
        * **Impersonation.** ``google.auth.impersonated_credentials`` implements
          ``sign_bytes`` by calling IAM ``signBlob``, so Google holds the key and the call is
          attributable to both the human and the service account. This is what
          ``BQL_IMPERSONATE_SERVICE_ACCOUNT`` is for.

        The consequence worth stating plainly: **plain user ADC cannot sign.** A user
        credential has no ``signer_email`` and no ``sign_bytes``, so there is nothing to sign
        with. That is not a gap in this implementation — it is why the bootstrap script
        grants the engagement service account ``roles/iam.serviceAccountTokenCreator`` on
        itself.
        """
        self._refuse_to_sign_with_a_key_file()

        credentials = self._client._credentials
        if not hasattr(credentials, "signer_email") or not hasattr(credentials, "sign_bytes"):
            raise PreflightError(
                "These credentials cannot sign a URL. Signing requires a service account, and "
                "a signed-in user account is not one.\n"
                "  Set BQL_IMPERSONATE_SERVICE_ACCOUNT to the engagement service account, and "
                "make sure it holds roles/iam.serviceAccountTokenCreator ON ITSELF — that "
                "self-grant is what lets Google sign on its behalf without a key file. It is "
                "step 6 of the bootstrap script in docs/spec/04-client-onboarding.md."
            )

        blob = self._client.bucket(bucket).blob(object_path)
        url = blob.generate_signed_url(
            version="v4",
            expiration=expires_in,
            method=method,
            credentials=credentials,
        )
        return url, str(credentials.signer_email)

    def _refuse_to_sign_with_a_key_file(self) -> None:
        """Fail rather than sign with a downloaded key, even when one is available.

        Succeeding here would be worse than failing: the URL would work, so nobody would
        notice that the product's stated auth posture had been quietly abandoned.
        """
        try:
            from google.oauth2 import service_account
        except ImportError:  # pragma: no cover - exercised only without the gcp extra
            return

        if isinstance(self._client._credentials, service_account.Credentials):
            raise PreflightError(
                "Refusing to sign an upload URL with a downloaded service-account key.\n"
                "  These credentials carry a private key, which means an audit log cannot "
                "show who used it. `bql` signs through the IAM signBlob API instead.\n"
                "  Unset GOOGLE_APPLICATION_CREDENTIALS, run `gcloud auth "
                "application-default login`, and set BQL_IMPERSONATE_SERVICE_ACCOUNT to the "
                "engagement service account."
            )
