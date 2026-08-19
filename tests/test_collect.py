"""Collecting raw from a client-hosted FTP/SFTP server.

Most of what matters here is refusal: a transport we cannot trust, a credential written
somewhere it should never be, and a second collection run that quietly duplicates the first.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from bqlooker.collect import (
    RemoteFile,
    TransferSource,
    collected_path,
    matching_files,
    plan_collection,
)
from bqlooker.errors import ConfigError, PreflightError
from bqlooker.gcp.secrets import InMemorySecretGateway

SECRET = "projects/acme-analytics-4821/secrets/bql-acme-sftp/versions/latest"
WHEN = datetime(2026, 8, 19, 21, 4, tzinfo=UTC)


def _source(**overrides: object) -> TransferSource:
    defaults: dict[str, object] = {
        "name": "shopify",
        "host": "sftp.acme.example",
        "username": "wolfpack",
        "credential_secret": SECRET,
        "host_key_fingerprint": "SHA256:abcdef",
    }
    return TransferSource(**{**defaults, **overrides})


def _file(name: str, size: int = 1024, when: datetime = WHEN) -> RemoteFile:
    return RemoteFile(path=f"/outbound/{name}", size_bytes=size, modified_at=when)


# ---- refusing what cannot be trusted ---------------------------------------------------


def test_plain_ftp_is_refused_unless_explicitly_opted_into() -> None:
    """Not a stylistic objection: plain FTP puts the client's credential and their data on the
    wire in the clear. Opting in has to be a recorded decision, not a default."""
    with pytest.raises(ConfigError) as caught:
        _source(protocol="ftp").check_usable()
    assert "unencrypted" in str(caught.value)
    assert "allow_plaintext" in str(caught.value)


def test_plain_ftp_is_allowed_once_the_decision_is_recorded() -> None:
    _source(protocol="ftp", allow_plaintext=True).check_usable()  # does not raise


def test_sftp_without_a_pinned_host_key_is_refused() -> None:
    """SFTP with no pinned key is not meaningfully safer than FTP — the first connection
    trusts whoever answers, and hands them the password."""
    with pytest.raises(ConfigError) as caught:
        _source(host_key_fingerprint="").check_usable()
    assert "ssh-keyscan" in str(caught.value)


def test_ftps_needs_no_host_key_but_is_still_encrypted() -> None:
    source = _source(protocol="ftps", host_key_fingerprint="")
    source.check_usable()  # does not raise
    assert source.is_encrypted


def test_a_password_pasted_where_a_secret_reference_belongs_is_rejected() -> None:
    """The failure this prevents: the credential gets written into the environment JSON and,
    sooner or later, committed."""
    with pytest.raises(ValidationError) as caught:
        _source(credential_secret="hunter2")
    assert "must never be written here" in str(caught.value)


@pytest.mark.parametrize(
    "reference",
    [
        "projects/p/secrets/s/versions/latest",
        "projects/p/secrets/s/versions/7",
    ],
)
def test_valid_secret_references_are_accepted(reference: str) -> None:
    assert _source(credential_secret=reference).credential_secret == reference


def test_the_offline_secret_gateway_refuses_to_invent_a_credential() -> None:
    """A test that passed because the fake handed out a plausible password would be testing
    nothing at all."""
    with pytest.raises(PreflightError, match="No secret seeded"):
        InMemorySecretGateway().access(SECRET)


# ---- selecting and placing --------------------------------------------------------------


def test_the_pattern_selects_which_files_are_ours() -> None:
    files = [_file("orders-2026-08.csv"), _file("readme.txt"), _file("orders-2026-07.csv")]
    selected = matching_files(files, _source(pattern="orders-*.csv"))
    assert [f.name for f in selected] == ["orders-2026-07.csv", "orders-2026-08.csv"]


def test_the_object_path_is_dated_by_the_files_own_timestamp() -> None:
    """Not by when we collected it. Dating by collection time would produce a fresh copy of
    the same file every night and make idempotency impossible."""
    path = collected_path("Acme Corp", _source(), _file("orders.csv"))
    assert path == "acme-corp/shopify/2026/08/19/orders.csv"


# ---- idempotency ------------------------------------------------------------------------


def test_a_file_already_collected_is_skipped() -> None:
    source = _source()
    remote = _file("orders.csv", size=2048)
    existing = {collected_path("acme", source, remote): 2048}

    items = plan_collection([remote], source, "acme", existing)
    assert [i.already_collected for i in items] == [True]
    assert items[0].reason == "already collected"


def test_a_file_changed_on_the_server_is_collected_again() -> None:
    """The case a path-only check misses: a client replaces a file in place, same name, same
    timestamp, different contents. Versioning means the earlier copy survives."""
    source = _source()
    remote = _file("orders.csv", size=4096)
    existing = {collected_path("acme", source, remote): 2048}

    items = plan_collection([remote], source, "acme", existing)
    assert items[0].already_collected is False
    assert "changed on the server" in items[0].reason


def test_a_new_file_is_collected() -> None:
    items = plan_collection([_file("orders.csv")], _source(), "acme", {})
    assert items[0].already_collected is False
    assert items[0].reason == "not collected yet"


def test_collecting_twice_does_not_produce_two_copies() -> None:
    """The property the whole module exists for, stated end to end against the fake bucket."""
    from bqlooker.gcp.gateway import BucketState
    from bqlooker.gcp.memory import InMemoryStorageGateway

    bucket = "acme-analytics-4821-acme-landing"
    storage = InMemoryStorageGateway("p", buckets={bucket: BucketState(name=bucket, location="US")})
    source = _source()
    remote = _file("orders.csv", size=11)

    for _ in range(2):
        existing = storage.list_object_sizes(bucket, "acme/shopify/")
        for item in plan_collection([remote], source, "acme", existing):
            if not item.already_collected:
                storage.upload_object(bucket, item.object_path, b"hello world")

    assert len(storage.list_object_sizes(bucket, "acme/")) == 1


# ---- ports and defaults -----------------------------------------------------------------


@pytest.mark.parametrize(("protocol", "port"), [("sftp", 22), ("ftps", 21), ("ftp", 21)])
def test_default_ports_match_the_protocol(protocol: str, port: int) -> None:
    source = _source(protocol=protocol, allow_plaintext=True, host_key_fingerprint="x")
    assert source.resolved_port == port


def test_an_explicit_port_wins() -> None:
    assert _source(port=2222).resolved_port == 2222


def test_a_source_name_that_would_break_an_object_path_is_rejected() -> None:
    with pytest.raises(ValidationError, match="not usable in an object path"):
        _source(name="Shopify Prod")
