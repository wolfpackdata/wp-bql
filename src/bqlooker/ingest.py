"""Getting a client's files into the landing bucket.

The recommended delivery path is a **short-lived, V4-signed upload URL bound to a single
object path**. The client needs no Google Cloud account, no login, and no permission of any
kind — which makes it the only path that works when the person holding the data is not the
person who administers the cloud project.

Signing is keyless. That is not a preference: org policy blocks service-account key creation
by default for organizations created on or after 2024-05-03, so a key-based workflow simply
would not onboard at many clients. Keyless V4 signing goes through the IAM ``signBlob`` API
instead, which is why the engagement service account has to hold
``roles/iam.serviceAccountTokenCreator`` **on itself** — see the bootstrap script in
``docs/spec/04-client-onboarding.md``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .environment import Environment
from .errors import ConfigError
from .naming import normalize_label_value

# Google caps a V4 signed URL at seven days. Asking for more is not a smaller mistake than
# asking for a URL that never expires, so it is rejected rather than silently clamped.
MAX_EXPIRY = timedelta(days=7)
DEFAULT_EXPIRY = timedelta(hours=24)

# A delivery is one PUT to one path. No read, no listing, no access to anything else in the
# bucket — the URL cannot express those.
UPLOAD_METHOD = "PUT"

# Object names may contain almost anything, which is exactly the problem: a delivered file
# called `../../etc/passwd` is harmless in Cloud Storage and deeply confusing everywhere the
# name is later echoed. Keep them boring.
FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
FILENAME_MAX_LENGTH = 200


@dataclass(frozen=True)
class SignedUpload:
    """One signed upload URL, plus everything a human needs to use or explain it."""

    url: str
    bucket: str
    object_path: str
    method: str
    expires_at: datetime
    signed_by: str

    @property
    def gcs_uri(self) -> str:
        """The ``gs://`` URI the file will land at, for the load step and the manifest."""
        return f"gs://{self.bucket}/{self.object_path}"

    def curl_command(self) -> str:
        """The invocation that actually uploads a file to this URL.

        Printed rather than assumed, because a bare signed PUT URL is not something a client
        can use by clicking it — see the note in ``docs/spec/04-client-onboarding.md``.
        """
        return f'curl -X {self.method} --upload-file YOUR_FILE "{self.url}"'


def object_path(
    environment: Environment,
    filename: str,
    source: str = "manual",
    when: datetime | None = None,
) -> str:
    """Where a delivered file lands in the bucket.

    ``<client>/<source>/<YYYY>/<MM>/<DD>/<filename>``. Organising on arrival rather than
    sorting it out later is the difference between an audit trail and a pile: with two
    deliveries of ``export.csv`` a month apart, the path is what tells them apart before
    anyone has to look at object generations.
    """
    stamp = (when or datetime.now(UTC)).astimezone(UTC)
    client = normalize_label_value(environment.client_name or environment.slug) or environment.slug
    return "/".join(
        [
            client,
            _validate_segment(source, "source"),
            f"{stamp.year:04d}",
            f"{stamp.month:02d}",
            f"{stamp.day:02d}",
            _validate_filename(filename),
        ]
    )


def resolve_expiry(minutes: int | None) -> timedelta:
    """Turn a requested expiry in minutes into a validated ``timedelta``."""
    if minutes is None:
        return DEFAULT_EXPIRY
    if minutes < 1:
        raise ConfigError("An upload URL has to be valid for at least one minute.")
    expiry = timedelta(minutes=minutes)
    if expiry > MAX_EXPIRY:
        raise ConfigError(
            f"{minutes} minutes is longer than the seven days Google allows for a V4 signed "
            "URL. Issue a shorter one and re-issue it if the client needs longer — a link "
            "that outlives the conversation it was sent in is the thing to avoid."
        )
    return expiry


def _validate_filename(filename: str) -> str:
    if not filename:
        raise ConfigError("A filename is required.")
    if len(filename) > FILENAME_MAX_LENGTH:
        raise ConfigError(
            f"Filename {filename!r} is {len(filename)} characters; keep it under "
            f"{FILENAME_MAX_LENGTH}."
        )
    if not FILENAME_PATTERN.match(filename):
        raise ConfigError(
            f"Filename {filename!r} is not usable as an object name. Use letters, digits, "
            "dots, dashes and underscores, starting with a letter or digit. Rename the file "
            "before sending it rather than letting an odd name propagate into every table "
            "label and manifest row that later references it."
        )
    return filename


def _validate_segment(value: str, label: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", value):
        raise ConfigError(
            f"{label} {value!r} is not usable in an object path. Use lowercase letters, "
            "digits and hyphens, starting with a letter or digit."
        )
    return value
