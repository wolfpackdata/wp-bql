"""The real Cloud Storage gateway.

``google.cloud.storage`` is imported lazily inside the constructor, exactly as the BigQuery
gateway does, so the package imports cleanly without the ``gcp`` extra and the failure, when
it comes, is an instruction rather than an ImportError traceback.

The landing bucket holds the only copy of a client's original files, so this module is
written to be incapable of destroying them: there is no delete method, `update_bucket` never
removes an IAM binding or a label it did not add, and it never turns versioning off.
"""

from __future__ import annotations

from typing import Any

from ..errors import BqlError, GoogleCloudUnavailable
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
