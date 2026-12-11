"""Builders shared by the unit tests."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

from pytest_adbc_replay._cassette_config import CassetteConfig
from pytest_adbc_replay._cassette_io import (
    interaction_file_paths,
    write_arrow_table,
    write_params_json,
    write_sql_file,
)
from pytest_adbc_replay._connection import ReplayConnection
from pytest_adbc_replay._cursor import ReplayCursor
from pytest_adbc_replay._normaliser import normalise_sql

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    import pyarrow as pa

    from pytest_adbc_replay._cassette_state import CassetteState


def populate_cassette(cassette: Path, interactions: Sequence[tuple[str, pa.Table]]) -> None:
    """Write ``(sql, result)`` interactions to a cassette, as recording would, without params."""
    cassette.mkdir(parents=True, exist_ok=True)
    for index, (sql, table) in enumerate(interactions):
        sql_path, arrow_path, params_path = interaction_file_paths(cassette, index)
        write_sql_file(normalise_sql(sql), sql_path)
        write_arrow_table(table, arrow_path)
        write_params_json(None, params_path)


def mock_real_cursor(table: pa.Table) -> MagicMock:
    """A mock driver cursor whose fetch_arrow_table() returns ``table``."""
    mock = MagicMock()
    mock.fetch_arrow_table.return_value = table
    return mock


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


def replay_cursor(tmp_path: Path, table: pa.Table, sql: str = "SELECT 1") -> ReplayCursor:
    """A replay-mode cursor on a cassette holding one recording of ``sql``, not executed yet."""
    cassette = tmp_path / "test"
    populate_cassette(cassette, [(sql, table)])
    return make_cursor(mode="none", cassette_path=cassette)


def executed_cursor(tmp_path: Path, table: pa.Table, sql: str = "SELECT 1") -> ReplayCursor:
    """A replay-mode cursor that has executed ``sql``, so ``table`` is its result."""
    cursor = replay_cursor(tmp_path, table, sql)
    cursor.execute(sql)
    return cursor


def record_cursor_with_mock(tmp_path: Path, mode: str = "once") -> tuple[ReplayCursor, MagicMock]:
    """A record-mode cursor on an empty cassette, backed by a MagicMock driver cursor."""
    mock = MagicMock()
    return make_cursor(mock, mode=mode, cassette_path=tmp_path / "rec"), mock


def replay_connection(tmp_path: Path) -> ReplayConnection:
    """A replay-mode connection; no driver is imported."""
    return make_connection(mode="none", cassette_path=tmp_path / "cass")
