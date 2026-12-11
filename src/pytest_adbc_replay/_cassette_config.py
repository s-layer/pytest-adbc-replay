"""CassetteConfig: the settings one connection and its cursors record and replay with."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path  # noqa: TC003
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from pytest_adbc_replay._params import SerialiserRegistry
    from pytest_adbc_replay._types import Scrubber

RECORD_MODES = ("none", "once", "new_episodes", "all")
"""Every record mode, in the order the docs list them."""


def check_record_mode(mode: str) -> None:
    """
    Raise ``ValueError`` unless ``mode`` is a record mode.

    An unknown mode would match no branch of ``execute()`` and silently return empty results.
    """
    if mode not in RECORD_MODES:
        msg = f"{mode!r} is not a record mode; use one of: {', '.join(RECORD_MODES)}."
        raise ValueError(msg)


@dataclass(frozen=True)
class CassetteConfig:
    """
    Per-connection record/replay settings, shared unchanged by its clones and cursors.

    Attributes:
        mode: Record mode: ``none``, ``once``, ``new_episodes`` or ``all``.
        cassette_path: The cassette directory.
        driver_name: ADBC driver module name; selects per-driver scrub keys.
        dialect: sqlglot dialect for SQL normalisation, or None to auto-detect.
        param_serialisers: User serialisers from ``adbc_param_serialisers``, or None.
        scrub_keys_global: Param keys redacted for every driver.
        scrub_keys_per_driver: Param keys redacted for one driver, by driver name.
        scrub_result_keys_global: Result columns and JSON keys redacted for every driver.
        scrub_result_keys_per_driver: Result keys redacted for one driver, by driver name.
        scrubber: The ``adbc_scrubber`` callable, or None.
    """

    mode: str
    cassette_path: Path
    driver_name: str | None = None
    dialect: str | None = None
    param_serialisers: SerialiserRegistry | None = None
    scrub_keys_global: Sequence[str] = ()
    scrub_keys_per_driver: Mapping[str, Sequence[str]] = field(default_factory=dict)
    scrub_result_keys_global: Sequence[str] = ()
    scrub_result_keys_per_driver: Mapping[str, Sequence[str]] = field(default_factory=dict)
    scrubber: Scrubber | None = None

    def __post_init__(self) -> None:
        """Refuse an unknown record mode."""
        check_record_mode(self.mode)
