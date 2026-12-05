"""Shared code from ha-integration-kit (github.com/MarZab/ha-integration-kit).

Do not edit: `mise run kit:update` replaces this folder, and tests/kit/test_kit.py fails
when it differs from the template's version (.kit-lock.json). Change it in the template instead.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

DOMAIN = __name__.rsplit(".", 2)[-2]
"""The integration's domain: the kit lives in its package (custom_components/<domain>/_kit)."""


@dataclass(frozen=True)
class Need:
    """What a command, action or tool needs (the grants feature, access.py): `level` on the
    resource it names in its data. Here, so the kit's helpers take it without that feature."""

    domain: str
    level: str
    resource: Callable[[Mapping[str, Any]], str]
