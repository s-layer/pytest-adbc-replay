"""Builders shared by the unit tests."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pytest_adbc_replay._cassette_config import CassetteConfig
from pytest_adbc_replay._connection import ReplayConnection
from pytest_adbc_replay._cursor import ReplayCursor

if TYPE_CHECKING:
    from pytest_adbc_replay._cassette_state import CassetteState


def make_cursor(
    real_cursor: Any = None,
    *,
    cassette_state: CassetteState | None = None,
    connection: ReplayConnection | None = None,
    **config: Any,
) -> ReplayCursor:
    """Build a ReplayCursor; ``config`` takes the fields of CassetteConfig."""
    return ReplayCursor(
        real_cursor,
        CassetteConfig(**config),
        cassette_state=cassette_state,
        connection=connection,
    )


def make_connection(
    *,
    driver_module_name: str = "adbc_driver_test",
    db_kwargs: dict[str, object] | None = None,
    connect_fn: Any = None,
    conn_args: tuple[Any, ...] = (),
    cassette_state: CassetteState | None = None,
    **config: Any,
) -> ReplayConnection:
    """Build a ReplayConnection; ``config`` takes the other fields of CassetteConfig."""
    return ReplayConnection(
        CassetteConfig(driver_name=driver_module_name, **config),
        db_kwargs,
        connect_fn=connect_fn,
        conn_args=conn_args,
        cassette_state=cassette_state,
    )
