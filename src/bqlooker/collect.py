"""Collecting raw from a client-hosted FTP/SFTP server.

The delivery path for clients whose IT or security policy dictates how data leaves their
systems: **the client hosts the files on their own server and issues us credentials; we
collect.** Nothing is pushed to us and we host nothing, which is usually the reassurance
their security team is actually asking for.

This is the *client-hosted* direction. Standing up a Wolfpack-hosted drop that clients push
*to* is separate work and is only needed for clients who have no server of their own.

Three properties this module exists to guarantee:

* **Credentials are never on disk.** They live in Google Secret Manager in the client's own
  project and are resolved at collection time. Never in the repo, never in Notion, never in
  an environment JSON, never in email.
* **The transport is verified.** SFTP without a pinned host key is not meaningfully safer
  than plain FTP: an attacker who can answer on the client's hostname gets the password on
  the first connection. So a pinned fingerprint is required, and obtaining one is an explicit,
  one-time act rather than a silent accept.
* **Collecting twice is not loading twice.** A file already collected is skipped, keyed on
  what the remote server can actually tell us about it.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .errors import ConfigError
from .naming import normalize_label_value

# Ordered by how much of the transport they protect. The order is the recommendation.
Protocol = Literal["sftp", "ftps", "ftp"]

ENCRYPTED_PROTOCOLS = ("sftp", "ftps")

# A Secret Manager secret version, e.g.
# projects/acme-analytics-4821/secrets/bql-acme-sftp/versions/latest
SECRET_PATTERN = re.compile(r"^projects/[^/]+/secrets/[A-Za-z0-9_-]+/versions/(latest|\d+)$")

DEFAULT_PORTS: dict[str, int] = {"sftp": 22, "ftps": 21, "ftp": 21}


@dataclass(frozen=True)
class RemoteFile:
    """One file on the client's server, as far as their server will tell us."""

    path: str
    size_bytes: int
    modified_at: datetime

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


class TransferSource(BaseModel):
    """One client-hosted FTP/SFTP location we collect from."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, description="Short identifier; also the object-path folder.")
    protocol: Protocol = "sftp"
    host: str = Field(min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str = Field(min_length=1)
    directory: str = Field(default="/", description="Remote directory to list.")
    pattern: str = Field(default="*", description="Glob the filenames must match.")
    credential_secret: str = Field(
        min_length=1,
        description=(
            "Secret Manager version holding the password or private key, in the client's own "
            "project. The credential itself is never stored here."
        ),
    )
    host_key_fingerprint: str = Field(
        default="",
        description=(
            "SHA256 fingerprint of the server's host key, pinned. Required for SFTP: without "
            "it the first connection trusts whoever answers."
        ),
    )
    allow_plaintext: bool = Field(
        default=False,
        description=(
            "Required to use plain FTP, which sends the credential and the payload in the "
            "clear. Exists so that choosing it is a deliberate, recorded act."
        ),
    )

    @field_validator("name")
    @classmethod
    def _name_is_path_safe(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", value):
            raise ValueError(
                f"{value!r} is not usable in an object path: use lowercase letters, digits and "
                "hyphens, starting with a letter or digit"
            )
        return value

    @field_validator("credential_secret")
    @classmethod
    def _secret_is_a_secret_manager_reference(cls, value: str) -> str:
        """Reject anything that is not a Secret Manager reference.

        The failure this prevents is someone pasting the password itself into the field, which
        would then be written to the environment JSON and, sooner or later, committed.
        """
        if not SECRET_PATTERN.match(value):
            raise ValueError(
                f"{value!r} is not a Secret Manager version. Expected "
                "projects/<project>/secrets/<name>/versions/<latest|N>. The credential itself "
                "must never be written here — put it in Secret Manager and reference it."
            )
        return value

    @property
    def resolved_port(self) -> int:
        return self.port if self.port is not None else DEFAULT_PORTS[self.protocol]

    @property
    def is_encrypted(self) -> bool:
        return self.protocol in ENCRYPTED_PROTOCOLS

    def check_usable(self) -> None:
        """Refuse a configuration whose transport cannot be trusted.

        Called before any connection is attempted, so the refusal happens before a credential
        is fetched rather than after it has already been sent somewhere.
        """
        if self.protocol == "ftp" and not self.allow_plaintext:
            raise ConfigError(
                f"Source {self.name!r} uses plain FTP, which sends the credential and the "
                "client's data unencrypted over the network.\n"
                "  Ask the client for SFTP or FTPS first — most servers already offer one.\n"
                "  If plain FTP is genuinely the only option, set allow_plaintext: true on the "
                "source so the choice is recorded rather than accidental, and tell the client "
                "what it means."
            )
        if self.protocol == "sftp" and not self.host_key_fingerprint:
            raise ConfigError(
                f"Source {self.name!r} has no pinned host key. SFTP without one is not "
                "meaningfully safer than FTP: the first connection trusts whoever answers on "
                f"{self.host}, and hands them the credential.\n"
                "  Get the fingerprint from the client out of band, or run "
                f"`ssh-keyscan -p {self.resolved_port} {self.host}` from a network you trust, "
                "and set host_key_fingerprint."
            )


def matching_files(files: list[RemoteFile], source: TransferSource) -> list[RemoteFile]:
    """The remote files this source's pattern selects, in a stable order."""
    return sorted(
        (f for f in files if fnmatch.fnmatch(f.name, source.pattern)), key=lambda f: f.path
    )


def collected_path(client_or_slug: str, source: TransferSource, remote: RemoteFile) -> str:
    """Where a collected file lands in the landing bucket.

    Dated by the file's **own modification time**, not by when we happened to collect it. That
    is what makes collection idempotent: re-running maps the same remote file to the same
    object path, so the second run can see it is already there. Dating by collection time
    would produce a fresh copy every night.
    """
    stamp = remote.modified_at
    return "/".join(
        [
            normalize_label_value(client_or_slug) or client_or_slug,
            source.name,
            f"{stamp.year:04d}",
            f"{stamp.month:02d}",
            f"{stamp.day:02d}",
            remote.name,
        ]
    )


@dataclass
class CollectionItem:
    """One remote file, and what collecting it would do."""

    remote: RemoteFile
    object_path: str
    already_collected: bool
    reason: str


def plan_collection(
    files: list[RemoteFile],
    source: TransferSource,
    client_or_slug: str,
    existing_sizes: dict[str, int],
) -> list[CollectionItem]:
    """Decide, per matching file, whether it still needs collecting.

    ``existing_sizes`` maps an object path already in the bucket to its size. A file is
    treated as already collected when an object exists at its path **and the sizes agree** —
    the size is the one property both a remote listing and a Cloud Storage object reliably
    report, and it catches the case that matters: a client replacing a file in place with
    different content but the same name and timestamp.
    """
    items: list[CollectionItem] = []
    for remote in matching_files(files, source):
        path = collected_path(client_or_slug, source, remote)
        existing = existing_sizes.get(path)
        if existing is None:
            items.append(CollectionItem(remote, path, False, "not collected yet"))
        elif existing != remote.size_bytes:
            items.append(
                CollectionItem(
                    remote,
                    path,
                    False,
                    f"changed on the server: {existing:,} bytes here, "
                    f"{remote.size_bytes:,} bytes there",
                )
            )
        else:
            items.append(CollectionItem(remote, path, True, "already collected"))
    return items
