"""Identifier construction and validation.

BigQuery's naming rules are strict and the failures are late and ugly — a bad dataset id
surfaces as a 400 partway through provisioning, after earlier datasets already exist. Every
identifier this tool generates is validated here first, before any API call.

Rules encoded (BigQuery dataset ids): letters (a-z, A-Z), numbers, and underscores only;
maximum 1024 characters; case-sensitive. Labels are stricter still: lowercase letters,
numbers, underscores and dashes, maximum 63 characters, and the key must start with a
lowercase letter. Cloud Storage bucket names are stricter again, and live in a namespace
shared with every other Google Cloud customer — see the bottom of this module.
"""

from __future__ import annotations

import re
import unicodedata

from .errors import NamingError

DATASET_ID_PATTERN = re.compile(r"^[A-Za-z0-9_]+$")
DATASET_ID_MAX_LENGTH = 1024

LABEL_PATTERN = re.compile(r"^[a-z0-9_-]*$")
LABEL_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_-]*$")
LABEL_MAX_LENGTH = 63

# A slug is what we derive an environment prefix from. It is deliberately narrower than
# BigQuery allows: lowercase only, so that dataset ids stay predictable and case-collisions
# are impossible for a human to create by accident.
SLUG_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


def slugify(value: str) -> str:
    """Turn a free-text name into a safe lowercase slug.

    ``"Acme Corp. — Q3 Analysis"`` becomes ``"acme_corp_q3_analysis"``. Accented characters
    are folded to ASCII rather than dropped, so ``"Café"`` becomes ``"cafe"`` and not ``"caf"``.
    """
    normalized = unicodedata.normalize("NFKD", value)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    lowered = ascii_only.lower()
    collapsed = re.sub(r"[^a-z0-9]+", "_", lowered).strip("_")
    collapsed = re.sub(r"_{2,}", "_", collapsed)
    if not collapsed:
        raise NamingError(f"{value!r} contains no characters usable in an identifier.")
    if collapsed[0].isdigit():
        collapsed = f"e_{collapsed}"
    return collapsed


def validate_slug(slug: str) -> str:
    """Validate an environment slug, returning it unchanged when it is acceptable."""
    if not SLUG_PATTERN.match(slug):
        raise NamingError(
            f"{slug!r} is not a valid environment slug. Use lowercase letters, digits and "
            "underscores, starting with a letter."
        )
    return slug


def dataset_id(prefix: str, layer: str) -> str:
    """Compose and validate the dataset id for one layer of one environment."""
    candidate = f"{prefix}_{layer}" if prefix else layer
    return validate_dataset_id(candidate)


def validate_dataset_id(candidate: str) -> str:
    """Validate a BigQuery dataset id, returning it unchanged when it is acceptable."""
    if not candidate:
        raise NamingError("A dataset id cannot be empty.")
    if len(candidate) > DATASET_ID_MAX_LENGTH:
        raise NamingError(
            f"Dataset id {candidate!r} is {len(candidate)} characters; BigQuery allows at "
            f"most {DATASET_ID_MAX_LENGTH}."
        )
    if not DATASET_ID_PATTERN.match(candidate):
        raise NamingError(
            f"Dataset id {candidate!r} is invalid. BigQuery dataset ids may contain only "
            "letters, numbers and underscores."
        )
    return candidate


def normalize_label_value(value: str) -> str:
    """Coerce a value into something BigQuery will accept as a label value."""
    coerced = re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-")
    return coerced[:LABEL_MAX_LENGTH]


def validate_labels(labels: dict[str, str]) -> dict[str, str]:
    """Validate a full label map, returning it unchanged when it is acceptable."""
    for key, value in labels.items():
        if not LABEL_KEY_PATTERN.match(key) or len(key) > LABEL_MAX_LENGTH:
            raise NamingError(
                f"Label key {key!r} is invalid. Keys must start with a lowercase letter and "
                f"contain only lowercase letters, numbers, underscores and dashes "
                f"(max {LABEL_MAX_LENGTH} characters)."
            )
        if not LABEL_PATTERN.match(value) or len(value) > LABEL_MAX_LENGTH:
            raise NamingError(
                f"Label value {value!r} (for key {key!r}) is invalid. Values may contain only "
                f"lowercase letters, numbers, underscores and dashes "
                f"(max {LABEL_MAX_LENGTH} characters)."
            )
    return labels


# ---- Cloud Storage bucket names -------------------------------------------------------
#
# Bucket names live in one flat namespace shared by every Google Cloud customer, so unlike a
# dataset id they can collide with a stranger's bucket. That is why the composed name leads
# with the project id, which is itself globally unique: `acme-landing` is almost certainly
# taken, `acme-analytics-4821-acme-landing` cannot be.
#
# Rules encoded: 3-63 characters, lowercase letters, digits and hyphens only, starting and
# ending with a letter or digit. Dots and underscores are legal in a bucket name but are
# deliberately rejected here — a name containing a dot is treated as a domain and requires
# domain-ownership verification, and underscores read as dataset ids to anyone skimming.
BUCKET_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")
BUCKET_NAME_MIN_LENGTH = 3
BUCKET_NAME_MAX_LENGTH = 63

# Google reserves these. A bucket whose name starts with "goog" or contains "google" (or a
# close misspelling) is rejected by the API, and the error arrives at create time.
BUCKET_RESERVED_PREFIX = "goog"
BUCKET_RESERVED_SUBSTRINGS = ("google", "g00gle", "go0gle", "goog1e")


def bucket_name(project_id: str, slug: str, suffix: str) -> str:
    """Compose and validate the landing bucket's name for one environment.

    Underscores in the slug become hyphens, because a slug is shaped for BigQuery dataset
    ids (where hyphens are illegal) and a bucket name is the opposite case.
    """
    parts = [part.replace("_", "-") for part in (project_id, slug, suffix) if part]
    return validate_bucket_name("-".join(parts))


def validate_bucket_name(candidate: str) -> str:
    """Validate a Cloud Storage bucket name, returning it unchanged when acceptable."""
    if len(candidate) < BUCKET_NAME_MIN_LENGTH or len(candidate) > BUCKET_NAME_MAX_LENGTH:
        raise NamingError(
            f"Bucket name {candidate!r} is {len(candidate)} characters; Cloud Storage requires "
            f"{BUCKET_NAME_MIN_LENGTH}-{BUCKET_NAME_MAX_LENGTH}. Shorten the environment slug "
            "or the blueprint's bucket name suffix — the project id is part of the name so "
            "that it cannot collide with another customer's bucket."
        )
    if not BUCKET_NAME_PATTERN.match(candidate):
        raise NamingError(
            f"Bucket name {candidate!r} is invalid. Use lowercase letters, digits and hyphens, "
            "starting and ending with a letter or digit."
        )
    if candidate.startswith(BUCKET_RESERVED_PREFIX):
        raise NamingError(
            f"Bucket name {candidate!r} starts with {BUCKET_RESERVED_PREFIX!r}, which Google "
            "reserves."
        )
    for reserved in BUCKET_RESERVED_SUBSTRINGS:
        if reserved in candidate:
            raise NamingError(
                f"Bucket name {candidate!r} contains {reserved!r}, which Google reserves along "
                "with its close misspellings."
            )
    return candidate
