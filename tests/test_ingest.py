"""Signed upload URLs — the recommended way a client delivers raw data.

The property worth pinning hardest is the negative one: `bql` must refuse to sign with a
downloaded service-account key even when one is available, because succeeding would be worse
than failing — the URL would work, so nobody would notice the auth posture had been quietly
abandoned.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from bqlooker.blueprint import Blueprint
from bqlooker.environment import Environment
from bqlooker.errors import BqlError, ConfigError, PreflightError
from bqlooker.gcp.gateway import BucketState
from bqlooker.gcp.memory import InMemoryStorageGateway
from bqlooker.ingest import (
    DEFAULT_EXPIRY,
    MAX_EXPIRY,
    SignedUpload,
    object_path,
    resolve_expiry,
)

WHEN = datetime(2026, 8, 19, 21, 4, tzinfo=UTC)


# ---- object paths ---------------------------------------------------------------------


def test_the_object_path_organises_deliveries_on_arrival(environment: Environment) -> None:
    """Two deliveries of `export.csv` a month apart have to be distinguishable before anyone
    resorts to comparing object generations."""
    assert (
        object_path(environment, "export.csv", source="shopify", when=WHEN)
        == "acme-corp/shopify/2026/08/19/export.csv"
    )


def test_the_path_falls_back_to_the_slug_for_internal_environments() -> None:
    internal = Environment(slug="wolfpack", display_name="Wolfpack", project_id="wolf-proj-1")
    assert object_path(internal, "a.csv", when=WHEN).startswith("wolfpack/manual/")


@pytest.mark.parametrize(
    "filename",
    [
        "",
        "../../etc/passwd",
        "with space.csv",
        "-leading-dash.csv",
        "sub/dir/file.csv",
        "a" * 201,
    ],
)
def test_odd_filenames_are_rejected_rather_than_propagated(
    environment: Environment, filename: str
) -> None:
    """An object name is echoed into table labels and manifest rows later. Letting a strange
    one through means fixing it in three places instead of one."""
    with pytest.raises(ConfigError):
        object_path(environment, filename, when=WHEN)


def test_an_odd_source_is_rejected_too(environment: Environment) -> None:
    with pytest.raises(ConfigError, match="not usable in an object path"):
        object_path(environment, "a.csv", source="Shopify Prod", when=WHEN)


# ---- expiry ---------------------------------------------------------------------------


def test_the_default_expiry_is_a_day() -> None:
    assert resolve_expiry(None) == DEFAULT_EXPIRY


def test_an_expiry_beyond_googles_seven_day_cap_is_rejected_not_clamped() -> None:
    """Silently shortening a link the operator told a client would last a fortnight is a
    support call. Refusing is a conversation before the link is sent."""
    with pytest.raises(ConfigError, match="seven days"):
        resolve_expiry(int(MAX_EXPIRY.total_seconds() // 60) + 1)


def test_a_zero_or_negative_expiry_is_rejected() -> None:
    with pytest.raises(ConfigError):
        resolve_expiry(0)


# ---- signing --------------------------------------------------------------------------


def test_the_offline_signer_is_obviously_not_a_real_signature() -> None:
    """The offline path exists to show the operator what the command does, not to hand them
    something that looks live and silently is not."""
    storage = InMemoryStorageGateway("p", buckets={"b": BucketState(name="b", location="US")})
    url, signer = storage.sign_upload_url("b", "a/b.csv", timedelta(hours=1))

    assert "OFFLINE-NOT-A-REAL-SIGNATURE" in url
    assert "offline" in signer


def test_signing_into_a_bucket_that_does_not_exist_says_to_apply_first() -> None:
    storage = InMemoryStorageGateway("p")
    with pytest.raises(BqlError, match="Run `bql apply` first"):
        storage.sign_upload_url("missing", "a/b.csv", timedelta(hours=1))


def test_user_credentials_cannot_sign_and_the_error_names_the_self_grant() -> None:
    """Plain user ADC has no signer_email and no sign_bytes, so there is nothing to sign
    with. That is not a gap in the implementation — it is the reason the bootstrap script
    grants the service account serviceAccountTokenCreator on itself, and the error has to
    say so or the operator has no way to work it out."""
    from bqlooker.gcp.storage import StorageGateway as RealStorageGateway

    gateway = object.__new__(RealStorageGateway)

    class _UserCredentials:
        """What `gcloud auth application-default login` leaves behind: no signing ability."""

    class _Client:
        _credentials = _UserCredentials()

    gateway._client = _Client()

    with pytest.raises(PreflightError) as caught:
        gateway.sign_upload_url("bucket", "a/b.csv", timedelta(hours=1))

    message = str(caught.value)
    assert "roles/iam.serviceAccountTokenCreator ON ITSELF" in message
    assert "BQL_IMPERSONATE_SERVICE_ACCOUNT" in message


def test_the_storage_gateway_never_reads_a_key_file_to_sign() -> None:
    """Structural: the signing path must go through the key-file refusal before it does
    anything else, so a future edit cannot reorder its way past the policy."""
    import inspect

    from bqlooker.gcp.storage import StorageGateway as RealStorageGateway

    body = inspect.getsource(RealStorageGateway.sign_upload_url)
    first_statement = next(
        line.strip()
        for line in body.split('"""')[-1].splitlines()
        if line.strip() and not line.strip().startswith("#")
    )
    assert first_statement == "self._refuse_to_sign_with_a_key_file()"


# ---- the whole artifact ---------------------------------------------------------------


def test_a_signed_upload_carries_everything_needed_to_use_and_explain_it() -> None:
    upload = SignedUpload(
        url="https://example.invalid/signed",
        bucket="proj-acme-landing",
        object_path="acme-corp/shopify/2026/08/19/export.csv",
        method="PUT",
        expires_at=WHEN,
        signed_by="bql-acme@proj.iam.gserviceaccount.com",
    )

    assert upload.gcs_uri == ("gs://proj-acme-landing/acme-corp/shopify/2026/08/19/export.csv")
    # A bare signed PUT URL is not clickable, so the command that actually uploads is part
    # of the artifact rather than something the operator has to know.
    assert upload.curl_command().startswith("curl -X PUT --upload-file YOUR_FILE")
    assert upload.url in upload.curl_command()


def test_a_blueprint_with_no_landing_bucket_has_nowhere_to_upload_to(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    bare = standard_blueprint.model_copy(update={"landing_bucket": None})
    assert environment.desired_bucket(bare) is None
