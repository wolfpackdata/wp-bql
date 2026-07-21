"""Identifier construction and validation.

BigQuery's naming rules are strict and the failures are late and ugly — a bad dataset id
surfaces as a 400 partway through provisioning, after earlier datasets already exist. Every
identifier this tool generates is validated here first, before any API call.

Rules encoded (BigQuery dataset ids): letters (a-z, A-Z), numbers, and underscores only;
maximum 1024 characters; case-sensitive. Labels are stricter still: lowercase letters,
numbers, underscores and dashes, maximum 63 characters, and the key must start with a
lowercase letter.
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
