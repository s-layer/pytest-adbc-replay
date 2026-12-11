"""ReplaySession: session-scoped plugin state and .wrap() factory."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from pytest_adbc_replay._cassette_config import CassetteConfig, check_record_mode
from pytest_adbc_replay._cassette_path import node_id_to_cassette_path
from pytest_adbc_replay._cassette_state import CassetteState

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from pytest_adbc_replay._connection import ReplayConnection
    from pytest_adbc_replay._params import SerialiserRegistry
    from pytest_adbc_replay._types import Scrubber


_DEFAULT_CASSETTE_DIR = Path("tests/cassettes")


class ReplaySession:
    """
    Session-scoped plugin state.

    Holds configuration (mode, cassette dir). Per-test cassette state
    is created via .wrap(), called from function-scoped user fixtures.

    Raises:
        ValueError: If ``mode`` is not ``none``, ``once``, ``new_episodes`` or ``all``.
    """

    def __init__(
        self,
        mode: str,
        cassette_dir: Path = _DEFAULT_CASSETTE_DIR,
        param_serialisers: SerialiserRegistry | None = None,
        scrubber: Scrubber | None = None,
        dialect_global: str | None = None,
        dialect_per_driver: dict[str, str] | None = None,
        scrub_keys_global: list[str] | None = None,
        scrub_keys_per_driver: dict[str, list[str]] | None = None,
        scrub_result_keys_global: list[str] | None = None,
        scrub_result_keys_per_driver: dict[str, list[str]] | None = None,
        differentiator_keys_default: tuple[str, ...] = ("driver",),
    ) -> None:
        check_record_mode(mode)
        self.mode = mode
        self.cassette_dir = cassette_dir
        self.param_serialisers = param_serialisers
        self.scrubber = scrubber
        self.dialect_global = dialect_global  # global dialect fallback from ini config
        self.dialect_per_driver: dict[str, str] = dialect_per_driver or {}
        self.scrub_keys_global: list[str] = scrub_keys_global or []
        self.scrub_keys_per_driver: dict[str, list[str]] = scrub_keys_per_driver or {}
        self.scrub_result_keys_global: list[str] = scrub_result_keys_global or []
        self.scrub_result_keys_per_driver: dict[str, list[str]] = scrub_result_keys_per_driver or {}
        self.differentiator_keys_default = differentiator_keys_default
        # Cassette state per (test node ID, cassette path), so every connection a
        # test opens on one cassette shares a single record/replay decision and
        # interaction index sequence. Released when the test ends.
        self._cassette_states: dict[tuple[str, Path], CassetteState] = {}

    def cassette_state(self, nodeid: str | None, cassette_path: Path) -> CassetteState:
        """
        Return the cassette state shared by a test's connections on one cassette.

        Args:
            nodeid: Node ID of the test opening the connection, or None when the
                connection is not tied to a test.
            cassette_path: The connection's resolved cassette directory.

        Returns:
            The same CassetteState for every call with the same arguments, until
            release_test() is called for ``nodeid``. With ``nodeid`` None, a new
            CassetteState on every call: no test teardown would ever release it.
        """
        if nodeid is None:
            return CassetteState()
        return self._cassette_states.setdefault((nodeid, cassette_path), CassetteState())

    def release_test(self, nodeid: str) -> None:
        """
        Drop the cassette state of a finished test.

        A later run of the same test (e.g. a rerun) then decides afresh whether
        to record or replay.

        Args:
            nodeid: Node ID of the finished test.
        """
        for key in [key for key in self._cassette_states if key[0] == nodeid]:
            del self._cassette_states[key]

    def _cassette_config(
        self,
        driver_module_name: str,
        cassette_path: Path,
        dialect: str | None,
        param_serialisers: SerialiserRegistry | None,
    ) -> CassetteConfig:
        """Return the config for one connection: this session's settings plus its own."""
        return CassetteConfig(
            mode=self.mode,
            cassette_path=cassette_path,
            driver_name=driver_module_name,
            dialect=dialect,
            param_serialisers=param_serialisers,
            scrub_keys_global=self.scrub_keys_global,
            scrub_keys_per_driver=self.scrub_keys_per_driver,
            scrub_result_keys_global=self.scrub_result_keys_global,
            scrub_result_keys_per_driver=self.scrub_result_keys_per_driver,
            scrubber=self.scrubber,
        )

    def _extract_differentiator_segments(
        self,
        db_kwargs: dict[str, object] | None,
        keys: tuple[str, ...],
    ) -> tuple[str, ...]:
        """
        Extract differentiator path segments from db_kwargs.

        Looks up each key in ``keys`` within ``db_kwargs`` and collects
        ``str(value)`` for keys that exist. Returns an empty tuple when
        ``db_kwargs`` is ``None`` or no keys match.

        Values are sanitized via ``Path(value).stem`` to strip directory
        components and file extensions, preventing absolute paths from
        corrupting the cassette directory layout.
        """
        if not db_kwargs or not keys:
            return ()
        return tuple(Path(str(db_kwargs[k])).stem for k in keys if k in db_kwargs)

    def _resolve(
        self,
        driver_module_name: str,
        nodeid: str | None,
        marker: pytest.Mark | None,
        *,
        explicit_name: str | None = None,
        explicit_dialect: str | None = None,
        diff_segments: tuple[str, ...] = (),
        per_driver: bool,
    ) -> tuple[Path, str | None]:
        """
        Resolve a connection's cassette directory and SQL dialect.

        Args:
            driver_module_name: ADBC driver module name.
            nodeid: Node ID of the test, or None when the connection has no test.
            marker: The test's ``adbc_cassette`` marker, if any.
            explicit_name: Cassette name passed to ``wrap()``.
            explicit_dialect: Dialect passed to ``wrap()``.
            diff_segments: Differentiator segments to append, from the connect arguments.
            per_driver: Put the cassette in a subdirectory named after the driver module,
                as auto-patched and ``adbc_connect`` connections do; ``wrap()`` does not.

        Returns:
            ``(cassette_path, dialect)``. The cassette is named by the marker's name, else
            ``explicit_name``, else the node ID, else ``"unknown"``; then come the driver
            subdirectory and the differentiator segments. The dialect is the marker's,
            else ``explicit_dialect``, else the per-driver ini dialect, else the global one.
        """
        name = explicit_name
        dialect = (
            explicit_dialect
            if explicit_dialect is not None
            else self.dialect_per_driver.get(driver_module_name) or self.dialect_global
        )
        if marker is not None:
            if marker.args:
                name = str(marker.args[0])
            dialect = marker.kwargs.get("dialect", dialect)

        if name is not None:
            path = self.cassette_dir / name
        elif nodeid is not None:
            path = node_id_to_cassette_path(nodeid, self.cassette_dir)
        else:
            path = self.cassette_dir / "unknown"
        if per_driver:
            path = path / driver_module_name
        return path.joinpath(*diff_segments), dialect

    def wrap(
        self,
        driver_module_name: str,
        db_kwargs: dict[str, object] | None = None,
        *,
        request: pytest.FixtureRequest | None = None,
        cassette_name: str | None = None,
        dialect: str | None = None,
        param_serialisers: SerialiserRegistry | None = None,
        cassette_differentiator_keys: tuple[str, ...] | None = None,
    ) -> ReplayConnection:
        """
        Create a ReplayConnection for the current test.

        Args:
            driver_module_name: ADBC driver module name (e.g. "adbc_driver_snowflake").
                Required but ignored in replay mode (none). Never imported in replay mode.
            db_kwargs: Keyword arguments forwarded to the real driver's connect() in
                record mode. Ignored in replay mode.
            request: pytest FixtureRequest from the calling fixture.
                Used to resolve cassette path from node ID and marker.
                If provided, marker takes precedence over cassette_name.
            cassette_name: Override cassette name. If None, derived from node ID.
            dialect: SQL dialect for normalisation (sqlglot dialect string, e.g. "snowflake").
            param_serialisers: Per-call override of custom parameter serialisers.
                If None, falls back to the session-level param_serialisers set on
                this ReplaySession (typically from the adbc_param_serialisers fixture).
            cassette_differentiator_keys: Per-call override for differentiator keys.
                When provided, overrides ``differentiator_keys_default`` for extracting
                extra cassette path segments from ``db_kwargs``.

        Returns:
            ReplayConnection ready for use in the test.
        """
        # Lazy import to avoid circular imports at module level
        from pytest_adbc_replay._connection import ReplayConnection  # noqa: PLC0415

        diff_keys = (
            cassette_differentiator_keys
            if cassette_differentiator_keys is not None
            else self.differentiator_keys_default
        )
        cassette_path, resolved_dialect = self._resolve(
            driver_module_name,
            request.node.nodeid if request is not None else None,
            request.node.get_closest_marker("adbc_cassette") if request is not None else None,
            explicit_name=cassette_name,
            explicit_dialect=dialect,
            diff_segments=self._extract_differentiator_segments(db_kwargs, diff_keys),
            per_driver=False,
        )

        # Per-call param_serialisers wins over session-level fallback
        resolved_serialisers = (
            param_serialisers if param_serialisers is not None else self.param_serialisers
        )

        return ReplayConnection(
            self._cassette_config(
                driver_module_name, cassette_path, resolved_dialect, resolved_serialisers
            ),
            db_kwargs,
            cassette_state=self.cassette_state(
                request.node.nodeid if request is not None else None, cassette_path
            ),
        )

    def wrap_from_item(
        self,
        driver_module_name: str,
        item: pytest.Item,
        db_kwargs: dict[str, object] | None = None,
        connect_fn: Callable[..., Any] | None = None,
        conn_args: tuple[object, ...] = (),
        differentiator_args: dict[str, object] | None = None,
    ) -> ReplayConnection:
        """
        Create a ReplayConnection for a test item (not a FixtureRequest).

        Used by the monkeypatched connect() to resolve cassette path from the
        currently-running test item without needing a FixtureRequest. Per-driver
        cassette subdirectory is always applied. Differentiator segments from
        ``db_kwargs`` are appended to disambiguate drivers sharing a module
        (e.g. Foundry drivers via ``adbc_driver_manager.dbapi``).

        Args:
            driver_module_name: ADBC driver module name (e.g. "adbc_driver_snowflake").
                Appended as the final cassette path segment for per-driver separation.
            item: The currently-running pytest test item.
            db_kwargs: Keyword arguments forwarded to the real driver in record mode.
            connect_fn: Optional callable to use instead of ``driver_module.connect()``
                when opening a real connection in record mode. Pass the original
                (un-patched) connect callable here to avoid recursion when the driver
                module has been monkeypatched by the auto-patch hook.
            conn_args: Positional arguments forwarded verbatim to the real driver's
                connect() in record mode (e.g. the driver path for
                ``adbc_driver_manager.dbapi.connect(driver, ...)``).
            differentiator_args: Optional name-keyed view of all connect() arguments
                (positional args resolved to their parameter names) used for cassette
                differentiator-key lookup. Falls back to ``db_kwargs`` when not given.
                Lets a differentiator key naming a connect() parameter (e.g. Foundry's
                ``driver``) resolve even when passed positionally.

        Returns:
            ReplayConnection ready for use in the test.
        """
        # Lazy import to avoid circular imports at module level
        from pytest_adbc_replay._connection import ReplayConnection  # noqa: PLC0415

        # Prefer the name-resolved argument view (which includes positionally-passed
        # args) when provided, falling back to db_kwargs.
        diff_source = differentiator_args if differentiator_args is not None else db_kwargs
        cassette_path, resolved_dialect = self._resolve(
            driver_module_name,
            item.nodeid,
            item.get_closest_marker("adbc_cassette"),
            diff_segments=self._extract_differentiator_segments(
                diff_source, self.differentiator_keys_default
            ),
            per_driver=True,
        )

        return ReplayConnection(
            self._cassette_config(
                driver_module_name, cassette_path, resolved_dialect, self.param_serialisers
            ),
            db_kwargs,
            connect_fn=connect_fn,
            conn_args=conn_args,
            cassette_state=self.cassette_state(item.nodeid, cassette_path),
        )
