"""ReplayConnection: ADBC connection proxy for record/replay testing."""

from __future__ import annotations

import copy
import importlib
from typing import TYPE_CHECKING, Any

from pytest_adbc_replay._cassette_state import CassetteState
from pytest_adbc_replay._cursor import ReplayCursor

if TYPE_CHECKING:
    from types import TracebackType

    from pytest_adbc_replay._cassette_config import CassetteConfig


class ReplayConnection:
    """
    ADBC connection proxy.

    In replay mode (none): never imports or opens a real ADBC driver, so replay works
    where the driver is not installed. In record modes: imports the driver module and
    opens a real connection.
    """

    def __init__(
        self,
        config: CassetteConfig,
        db_kwargs: dict[str, object] | None = None,
        *,
        connect_fn: Any = None,
        conn_args: tuple[Any, ...] = (),
        cassette_state: CassetteState | None = None,
    ) -> None:
        """
        Open the connection.

        Args:
            config: Record/replay settings; ``config.driver_name`` is the driver module.
            db_kwargs: Keyword arguments for the real driver's ``connect()``.
            connect_fn: Callable to open the real connection with instead of the driver
                module's ``connect`` (the original, when ``connect`` is patched).
            conn_args: Positional arguments for the real ``connect()``.
            cassette_state: State shared with the test's other connections on this
                cassette; a fresh one if None.
        """
        self._config = config
        self._real_conn: Any = None  # adbc_driver_manager.dbapi.Connection or None
        # Shared with clones, and (via ReplaySession) with every other connection
        # the same test opens on this cassette.
        self._cassette_state: CassetteState = (
            cassette_state if cassette_state is not None else CassetteState()
        )
        if config.mode == "none":
            return
        # Record modes: open a real connection. This fails loudly if the driver is not
        # installed, which is expected.
        kwargs = db_kwargs or {}
        if connect_fn is None:
            if config.driver_name is None:
                raise ValueError("A record-mode ReplayConnection needs config.driver_name.")
            connect_fn = importlib.import_module(config.driver_name).connect
        # ADBC drivers expose connect(*args, **db_kwargs); positional args (e.g. the
        # driver path for adbc_driver_manager.dbapi.connect) are forwarded verbatim.
        self._real_conn = connect_fn(*conn_args, **kwargs)

    def adbc_clone(self) -> ReplayConnection:
        """
        Create a cloned connection sharing the same cassette and config.

        Mirrors the ADBC spec: clones share the underlying database handle.
        In record mode, delegates to the real connection's adbc_clone().
        In replay mode, the clone has no real connection either.

        All clones share the same config and cassette state.
        Clone-of-clone is supported.
        """
        clone = copy.copy(self)
        clone._real_conn = self._real_conn.adbc_clone() if self._real_conn is not None else None
        return clone

    def cursor(self) -> ReplayCursor:
        """
        Return a ReplayCursor for this connection.

        In replay mode: returns a cursor with no backing real cursor.
        In record mode: wraps the real cursor.
        """
        real_cursor = self._real_conn.cursor() if self._real_conn is not None else None
        return ReplayCursor(
            real_cursor,
            self._config,
            cassette_state=self._cassette_state,
            connection=self,
        )

    def close(self) -> None:
        """Close the connection."""
        if self._real_conn is not None:
            self._real_conn.close()

    def commit(self) -> None:
        """Commit the current transaction (DBAPI2 compat)."""
        if self._real_conn is not None:
            self._real_conn.commit()

    def rollback(self) -> None:
        """Roll back the current transaction (DBAPI2 compat)."""
        if self._real_conn is not None:
            self._real_conn.rollback()

    def __enter__(self) -> ReplayConnection:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()
