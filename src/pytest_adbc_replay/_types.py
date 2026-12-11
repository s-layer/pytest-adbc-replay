"""Types shared across the plugin's modules."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeAlias

Scrubber: TypeAlias = Callable[[Any, str | None], Any]
"""
The ``adbc_scrubber`` callable: ``scrub(params, driver_name) -> params | None``.

It receives the serialised params after ``adbc_scrub_keys`` has been applied. A return of
``None`` keeps those params; anything else replaces them.
"""
