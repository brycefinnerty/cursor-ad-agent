"""Recursive validation for credential-free persisted public data.

The validator intentionally targets credential labels and well-known secret
formats. It does not reject ordinary opaque IDs, UUIDs, URLs, or local paths.
"""

from __future__ import annotations

import math
import re
from typing import Any, Mapping

SENSITIVE_KEY_RE = re.compile(
    r"(?:^|[._-])(?:"
    r"access[_-]?token|refresh[_-]?token|session[_-]?token|id[_-]?token|"
    r"api[_-]?key|authorization|auth[_-]?header|cookie|credential|"
    r"client[_-]?secret|password|passwd|private[_-]?key|secret"
    r")(?:$|[._-])",
    re.IGNORECASE,
)
SENSITIVE_TEXT_RES = (
    re.compile(
        r"(?:authorization\s*:|(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:access[_-]?token|refresh[_-]?token|session[_-]?token|"
        r"id[_-]?token|api[_-]?key|authorization|cookie|"
        r"client[_-]?secret|password|passwd)"
        r"\s*[:=]\s*\S+",
        re.IGNORECASE,
    ),
    re.compile(
        r"--(?:api[-_]?key|access[-_]?token|refresh[-_]?token|"
        r"session[-_]?token|password|client[-_]?secret|authorization)"
        r"(?:=|\s+)\S+",
        re.IGNORECASE,
    ),
    re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."),
    re.compile(
        r"\b(?:"
        r"github_pat_[A-Za-z0-9_]{20,}|"
        r"gh[pousr]_[A-Za-z0-9]{20,}|"
        r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}|"
        r"xox[baprs]-[A-Za-z0-9-]{10,}|"
        r"AKIA[0-9A-Z]{16}|"
        r"EAA[A-Za-z0-9]{30,}"
        r")\b"
    ),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)


class PublicDataError(ValueError):
    """Raised when persisted data contains a credential or non-JSON value."""


def validate_public_data(value: Any, location: str = "data") -> None:
    """Recursively reject credential-like or non-finite persisted values."""

    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            if SENSITIVE_KEY_RE.search(key_text):
                raise PublicDataError(
                    "Sensitive key names are not allowed in {}.".format(location)
                )
            if any(pattern.search(key_text) for pattern in SENSITIVE_TEXT_RES):
                raise PublicDataError(
                    "Credential-like text is not allowed in {}.".format(location)
                )
            validate_public_data(item, "{}.{}".format(location, key_text))
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            validate_public_data(item, "{}[{}]".format(location, index))
        return
    if isinstance(value, str):
        if any(pattern.search(value) for pattern in SENSITIVE_TEXT_RES):
            raise PublicDataError(
                "Credential-like text is not allowed in {}.".format(location)
            )
        return
    if isinstance(value, float) and not math.isfinite(value):
        raise PublicDataError(
            "Non-finite numbers are not allowed in {}.".format(location)
        )
    if value is not None and not isinstance(value, (bool, int, float)):
        raise PublicDataError(
            "Unsupported value type in {}: {}.".format(
                location, type(value).__name__
            )
        )
