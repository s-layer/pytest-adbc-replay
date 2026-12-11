"""pytest-adbc-replay plugin: hooks, CLI option, fixture registration."""

from __future__ import annotations

import contextlib
import functools
import importlib
import inspect
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from pytest_adbc_replay._cassette_config import RECORD_MODES, check_record_mode
from pytest_adbc_replay._session import _DEFAULT_CASSETTE_DIR, ReplaySession

if TYPE_CHECKING:
    from collections.abc import Generator

    from pytest_adbc_replay._params import SerialiserRegistry
    from pytest_adbc_replay._types import Scrubber


# --- Auto-patch state -----------------------------------------------------------


@dataclass
class _AutoPatchState:
    """
    State the patched ``connect()`` reads, set by hooks and fixtures.

    Attributes:
        current_item: The running test; set in pytest_runtest_setup, cleared in teardown.
        session: The ReplaySession patched connections are made from. Built from config
            at session start, then replaced by the adbc_replay fixture's session, which
            also carries the serialisers and scrubber. The autouse
            _adbc_auto_patch_session fixture resolves adbc_replay for each cassette test.
        built_with: The ``(adbc_scrubber, adbc_param_serialisers)`` values the
            adbc_replay session was built with, so a cassette test that sees other
            overrides is stopped rather than recorded without them.
    """

    current_item: pytest.Item | None = None
    session: ReplaySession | None = None
    built_with: tuple[object, object] | None = None


_auto_patch_state = _AutoPatchState()

_ITEM_LOCK = threading.Lock()

# Open connections per test item (keyed by id(item)) for auto-close in teardown.
_OPEN_CONNECTIONS: dict[int, list[Any]] = {}


# --- Registration ---------------------------------------------------------------


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register --adbc-record CLI option and ini configuration keys."""
    group = parser.getgroup("adbc-replay", "ADBC cassette record/replay")
    group.addoption(
        "--adbc-record",
        action="store",
        default=None,
        choices=list(RECORD_MODES),
        help=(
            "ADBC cassette record mode. "
            "none (default): replay only, fail on miss. "
            "once: per test, record if the cassette is empty, else replay. "
            "new_episodes: replay existing, record new. "
            "all: re-record everything."
        ),
    )
    parser.addini(
        "adbc_cassette_dir",
        help="Directory for ADBC cassette files (default: tests/cassettes).",
        type="string",
        default=str(_DEFAULT_CASSETTE_DIR),
    )
    parser.addini(
        "adbc_record_mode",
        help="Default ADBC record mode when --adbc-record is not supplied (default: none).",
        type="string",
        default="none",
    )
    parser.addini(
        "adbc_dialect",
        help=(
            "SQL dialect for sqlglot normalisation. Bare value = global fallback "
            "(e.g. 'snowflake'). Per-driver form: 'driver_name: dialect' "
            "(e.g. 'adbc_driver_duckdb: duckdb'). Empty = auto-detect."
        ),
        type="linelist",
        default=[],
    )
    parser.addini(
        "adbc_auto_patch",
        help=(
            "List of ADBC driver module names whose connect() is intercepted "
            "automatically for tests with @pytest.mark.adbc_cassette. "
            "One driver per line (pytest.ini) or a TOML array (pyproject.toml). "
            "Example: adbc_driver_snowflake"
        ),
        type="linelist",
        default=[],
    )
    parser.addini(
        "adbc_scrub_keys",
        help=(
            "Lines of param key names to auto-redact from recorded cassette .json files. "
            "Global form: space-separated key names (e.g. 'token password api_key'). "
            "Per-driver form: 'driver_module_name: key1 key2' (e.g. "
            "'adbc_driver_snowflake: account_id warehouse'). "
            "Both forms can coexist. Matched dict param values become 'REDACTED'."
        ),
        type="linelist",
        default=[],
    )
    parser.addini(
        "adbc_scrub_result_keys",
        help=(
            "Lines of result column names / JSON keys to auto-redact from recorded "
            "cassette .arrow files. Same global and per-driver forms as adbc_scrub_keys. "
            "A matching string column has every value replaced with 'REDACTED'; in other "
            "string cells holding JSON, matching keys at any depth get the value 'REDACTED' "
            "(e.g. 'owner' in Databricks DESCRIBE ... AS JSON output)."
        ),
        type="linelist",
        default=[],
    )
    parser.addini(
        "adbc_cassette_differentiator_keys",
        help=(
            "db_kwargs key names whose values are appended as extra cassette path "
            "segments. Used to disambiguate drivers sharing a single Python module "
            "(e.g. ADBC Foundry drivers via adbc_driver_manager.dbapi). "
            "Space-separated key names (e.g. 'driver'). Default: 'driver'."
        ),
        type="linelist",
        default=["driver"],
    )


def pytest_configure(config: pytest.Config) -> None:
    """Check the record mode and register the adbc_cassette marker."""
    _record_mode(config)
    config.addinivalue_line(
        "markers",
        (
            "adbc_cassette(name, *, dialect=None): "
            "Set cassette name and SQL dialect for this test. "
            "name: cassette directory name (default: derived from node ID). "
            "dialect: sqlglot dialect string for SQL normalisation (e.g. 'snowflake')."
        ),
    )


# --- Auto-patch hooks -----------------------------------------------------------


def _parse_scrub_keys(lines: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """
    Parse the adbc_scrub_keys linelist ini value.

    Each line is either:
    - ``"key1 key2 key3"`` — global keys (no colon)
    - ``"driver_name: key1 key2"`` — per-driver keys (colon-separated prefix)

    Args:
        lines: Lines from ``config.getini("adbc_scrub_keys")``.

    Returns:
        Tuple of ``(global_keys, per_driver_keys)`` where ``global_keys`` is a flat
        list of key names and ``per_driver_keys`` maps driver module name → key names.
    """
    global_keys: list[str] = []
    per_driver_keys: dict[str, list[str]] = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            driver_part, _, keys_part = line.partition(":")
            driver = driver_part.strip()
            keys = keys_part.split()
            if driver and keys:
                per_driver_keys.setdefault(driver, []).extend(keys)
        else:
            global_keys.extend(line.split())
    return global_keys, per_driver_keys


def _parse_dialect(lines: list[str]) -> tuple[str | None, dict[str, str]]:
    """
    Parse the adbc_dialect linelist ini value.

    Each line is either:
    - ``"snowflake"`` — bare value sets the global dialect fallback (last one wins)
    - ``"driver_name: dialect"`` — per-driver dialect (colon-separated prefix)

    Args:
        lines: Lines from ``config.getini("adbc_dialect")``.

    Returns:
        Tuple of ``(global_dialect, per_driver_dialects)`` where ``global_dialect``
        is a single dialect string or ``None`` and ``per_driver_dialects`` maps
        driver module name → dialect string.
    """
    global_dialect: str | None = None
    per_driver_dialects: dict[str, str] = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            driver_part, _, dialect_part = line.partition(":")
            driver = driver_part.strip()
            dialect_value = dialect_part.strip()
            if driver and dialect_value:
                per_driver_dialects[driver] = dialect_value
        else:
            global_dialect = line
    return global_dialect, per_driver_dialects


def _parse_differentiator_keys(lines: list[str]) -> tuple[str, ...]:
    """
    Parse the adbc_cassette_differentiator_keys linelist ini value.

    Each line contains space-separated key names whose ``db_kwargs`` values
    are appended as extra cassette path segments. All lines are merged into
    a single tuple.

    Args:
        lines: Lines from ``config.getini("adbc_cassette_differentiator_keys")``.

    Returns:
        Tuple of key name strings (e.g. ``("driver",)``).
    """
    keys: list[str] = []
    for line in lines:
        line = line.strip()
        if line:
            keys.extend(line.split())
    return tuple(keys)


def _record_mode(config: pytest.Config) -> str:
    """
    Return the record mode: ``--adbc-record`` if given, else the ``adbc_record_mode`` ini key.

    Raises:
        pytest.UsageError: If the ini key names no record mode. (argparse already checks
            the CLI flag.) An unknown mode would match no branch of ``execute()`` and
            silently return empty results.
    """
    cli_mode = cast("str | None", config.getoption("--adbc-record"))
    if cli_mode is not None:
        return cli_mode
    ini_mode = cast("str", config.getini("adbc_record_mode")).strip() or "none"
    try:
        check_record_mode(ini_mode)
    except ValueError as exc:
        raise pytest.UsageError(f"adbc_record_mode = {exc}") from exc
    return ini_mode


def _build_session_from_config(
    config: pytest.Config,
    *,
    param_serialisers: SerialiserRegistry | None = None,
    scrubber: Scrubber | None = None,
) -> ReplaySession:
    """
    Build a ReplaySession from the CLI option and ini keys.

    Args:
        config: The pytest config to read.
        param_serialisers: From the adbc_param_serialisers fixture, when there is one.
        scrubber: From the adbc_scrubber fixture, when there is one.
    """
    mode = _record_mode(config)
    cassette_dir = Path(cast("str", config.getini("adbc_cassette_dir")) or _DEFAULT_CASSETTE_DIR)

    raw_dialect_lines: list[str] = cast("list[str]", config.getini("adbc_dialect")) or []
    dialect_global, dialect_per_driver = _parse_dialect(raw_dialect_lines)

    raw_scrub_keys: list[str] = cast("list[str]", config.getini("adbc_scrub_keys")) or []
    global_keys, per_driver_keys = _parse_scrub_keys(raw_scrub_keys)

    raw_result_keys: list[str] = cast("list[str]", config.getini("adbc_scrub_result_keys")) or []
    global_result_keys, per_driver_result_keys = _parse_scrub_keys(raw_result_keys)

    raw_diff_keys: list[str] = (
        cast("list[str]", config.getini("adbc_cassette_differentiator_keys")) or []
    )
    differentiator_keys = _parse_differentiator_keys(raw_diff_keys)

    return ReplaySession(
        mode=mode,
        cassette_dir=cassette_dir,
        param_serialisers=param_serialisers,
        scrubber=scrubber,
        dialect_global=dialect_global,
        dialect_per_driver=dialect_per_driver,
        scrub_keys_global=global_keys,
        scrub_keys_per_driver=per_driver_keys,
        scrub_result_keys_global=global_result_keys,
        scrub_result_keys_per_driver=per_driver_result_keys,
        differentiator_keys_default=differentiator_keys,
    )


def pytest_sessionstart(session: pytest.Session) -> None:
    """Monkeypatch ADBC driver connect() for each driver in adbc_auto_patch."""
    driver_names: list[str] = cast("list[str]", session.config.getini("adbc_auto_patch"))
    # A new run builds its own adbc_replay session (an in-process pytester run, say).
    _auto_patch_state.built_with = None

    if not driver_names:
        return

    # Initialize the session state eagerly from config, for a connect() made outside
    # a cassette test. The autouse _adbc_auto_patch_session fixture replaces it with
    # the adbc_replay fixture's session, which includes param_serialisers/scrubber,
    # before the first cassette test's function-scoped fixtures run. A connection a
    # higher-scoped fixture opens before then gets this config-only session.
    patch_session = _build_session_from_config(session.config)
    _auto_patch_state.session = patch_session

    for driver_name in driver_names:
        try:
            driver_mod = importlib.import_module(driver_name)
        except ImportError:
            # Driver not installed — skip silently (supports replay-only environments)
            continue

        original_connect = driver_mod.connect

        def _make_patched(dn: str, orig: Any) -> Any:
            # Preserve the real connect()'s signature via __wrapped__ so callers
            # that introspect inspect.signature(driver.connect) to choose their
            # call convention (e.g. adbc-poolhouse distinguishing db_kwargs={...}
            # "Family A" drivers from **kwargs "Family B" drivers) still see the
            # real parameters. Without this, the patched (**kwargs) signature
            # makes a Family-A driver look like Family B, so options are flat-
            # unpacked and the real driver receives db_kwargs=None.
            @functools.wraps(orig)
            def _patched_connect(*args: Any, **kwargs: Any) -> Any:
                with _ITEM_LOCK:
                    item = _auto_patch_state.current_item

                if item is None:
                    # Called outside a test — pass through to real driver
                    return orig(*args, **kwargs)

                marker = item.get_closest_marker("adbc_cassette")
                if marker is None:
                    # No cassette marker — pass through to real driver
                    return orig(*args, **kwargs)

                session_obj = _auto_patch_state.session or patch_session

                # Recover parameter names for any positionally-passed arguments
                # (e.g. connect("mysql", ...)) so cassette differentiator keys that
                # name a connect() parameter — Foundry keys on "driver" — still
                # resolve when the value is passed positionally rather than by
                # keyword. Forwarding to the real driver is unaffected (it uses the
                # original args/kwargs via conn_args).
                differentiator_args: dict[str, Any] = dict(kwargs)
                if args:
                    try:
                        bound = inspect.signature(orig).bind_partial(*args)
                        differentiator_args = {**bound.arguments, **kwargs}
                    except (TypeError, ValueError):
                        # Best-effort only: inspect.signature() raises ValueError for
                        # some C-extension/builtin callables and bind_partial() raises
                        # TypeError on a mismatch. Either way, fall back to keyword-only
                        # differentiator args rather than block connection establishment.
                        pass

                conn = session_obj.wrap_from_item(
                    dn,
                    item,
                    db_kwargs=dict(kwargs),
                    connect_fn=orig,
                    conn_args=args,
                    differentiator_args=differentiator_args,
                )
                with _ITEM_LOCK:
                    _OPEN_CONNECTIONS.setdefault(id(item), []).append(conn)
                return conn

            return _patched_connect

        setattr(driver_mod, "connect", _make_patched(driver_name, original_connect))  # noqa: B010


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Track the currently-running test item for monkeypatched connect() resolution."""
    with _ITEM_LOCK:
        _auto_patch_state.current_item = item


# trylast: run after _pytest.runner's teardown, which runs fixture finalizers, so a
# fixture's teardown still records into (and is intercepted for) this test's cassette.
@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None) -> None:  # noqa: ARG001
    """Clear current item and close all connections opened during this test."""
    with _ITEM_LOCK:
        _auto_patch_state.current_item = None
    connections = _OPEN_CONNECTIONS.pop(id(item), [])
    for conn in connections:
        with contextlib.suppress(Exception):
            conn.close()
    session_obj = _auto_patch_state.session
    if session_obj is not None:
        session_obj.release_test(item.nodeid)


# --- Header and fixtures --------------------------------------------------------


def pytest_report_header(config: pytest.Config) -> str:
    """Display active record mode in the pytest session header."""
    return f"adbc-replay: record mode = {_record_mode(config)}"


@pytest.fixture(scope="session")
def adbc_param_serialisers() -> SerialiserRegistry | None:
    """
    Session-scoped fixture providing custom parameter serialisers for ADBC replay.

    Override this fixture in your conftest.py to register custom serialisers
    for non-JSON-native parameter types (e.g. numpy arrays, custom date wrappers).

    Returns:
        A dict mapping Python types to ``SerialiserHandler`` dicts, or None to use the
        built-ins. Each handler needs a ``"serialise"`` callable that turns a value
        into something JSON can store. A value matches the handler of its most
        specific registered type.

    Example::

        import pytest
        import numpy as np
        from pytest_adbc_replay import SerialiserHandler

        @pytest.fixture(scope="session")
        def adbc_param_serialisers() -> dict[type, SerialiserHandler]:
            return {
                np.int64: {
                    "serialise": lambda v: {"__type__": "numpy.int64", "value": int(v)},
                },
            }
    """
    return None


@pytest.fixture(scope="session")
def adbc_scrubber() -> Scrubber | None:
    """
    Session-scoped fixture providing a scrubbing callback for recorded data.

    Override this fixture in your conftest.py to register a callback that
    scrubs sensitive values before they are written to cassette files.

    The callback receives ``(params, driver_name)`` where ``params`` is the
    already config-scrubbed parameter dict (after ``adbc_scrub_keys`` is
    applied) and ``driver_name`` is the ADBC driver module name string.

    If the callback returns ``None``, the config-scrubbed params are used
    unchanged. If it returns a dict, that dict replaces the params.

    Returns:
        A callable ``scrub(params, driver_name) -> dict | None``, or ``None``
        to use no fixture-level scrubbing.

    Example::

        @pytest.fixture(scope="session")
        def adbc_scrubber():
            def scrub(params, driver_name):
                if isinstance(params, dict):
                    return {k: "REDACTED" if k == "secret" else v
                            for k, v in params.items()}
                return params
            return scrub
    """
    return None


@pytest.fixture(scope="session")
def adbc_replay(
    request: pytest.FixtureRequest,
    adbc_param_serialisers: SerialiserRegistry | None,
    adbc_scrubber: Scrubber | None,
) -> ReplaySession:
    """
    Session-scoped fixture providing ADBC record/replay state.

    Returns a ReplaySession whose .wrap() method creates per-test
    ReplayConnection instances. Call .wrap() from your function-scoped
    fixture -- it reads the adbc_cassette marker from request.node.

    Example::

        @pytest.fixture
        def my_connection(adbc_replay, request):
            return adbc_replay.wrap(
                "adbc_driver_snowflake",
                db_kwargs={"uri": os.environ["SNOWFLAKE_URI"]},
                request=request,
            )
    """
    # A fixture override can return anything; a non-callable one would otherwise be
    # skipped and let the values it was meant to hide into committed cassettes.
    if adbc_scrubber is not None and not callable(adbc_scrubber):
        raise TypeError(
            "adbc_scrubber must return a callable or None, "
            f"got {type(adbc_scrubber).__name__}: {adbc_scrubber!r}"
        )
    session = _build_session_from_config(
        request.config, param_serialisers=adbc_param_serialisers, scrubber=adbc_scrubber
    )
    _auto_patch_state.built_with = (adbc_scrubber, adbc_param_serialisers)
    # Replace the session built at session start: this one also has the serialisers
    # and scrubber, which patched connect() calls must use too.
    _auto_patch_state.session = session
    return session


@pytest.fixture(autouse=True)
def _adbc_auto_patch_session(request: pytest.FixtureRequest) -> None:  # pyright: ignore[reportUnusedFunction]
    """
    With ``adbc_auto_patch`` set, give each cassette test the ``adbc_replay`` session.

    Patched ``connect()`` calls read their session from ``_auto_patch_state``, which
    only the ``adbc_replay`` fixture fills with the ``adbc_scrubber`` and
    ``adbc_param_serialisers`` values. Resolving it here means a test that relies on
    auto-patch alone, requesting no fixture, still scrubs and serialises as
    configured. As an autouse fixture it runs before the test's other
    function-scoped fixtures, so a connection one of them opens gets it too.

    ``adbc_replay`` is session-scoped, so it holds the overrides the first cassette
    test sees. A later cassette test that sees other overrides (one defined in a
    subdirectory's ``conftest.py``, say) fails at setup, rather than recording with
    the wrong scrubber. Tests without ``@pytest.mark.adbc_cassette``, and runs
    without ``adbc_auto_patch``, build nothing.
    """
    if not request.config.getini("adbc_auto_patch"):
        return
    if request.node.get_closest_marker("adbc_cassette") is None:
        return
    request.getfixturevalue("adbc_replay")
    scrubber: object = request.getfixturevalue("adbc_scrubber")
    serialisers: object = request.getfixturevalue("adbc_param_serialisers")
    built_with = _auto_patch_state.built_with
    if built_with is not None and (
        built_with[0] is not scrubber or built_with[1] is not serialisers
    ):
        pytest.fail(
            "adbc_auto_patch: this test sees a different adbc_scrubber or "
            "adbc_param_serialisers fixture than the one the adbc_replay session was "
            "built with, for the first cassette test in the run. adbc_replay is "
            "session-scoped and holds one of each, so define these overrides once, in "
            "the rootdir conftest.py or a plugin.",
            pytrace=False,
        )


@pytest.fixture
def adbc_connect(
    adbc_replay: ReplaySession,
    request: pytest.FixtureRequest,
) -> Generator[Any, None, None]:
    """
    Function-scoped factory fixture for creating ADBC replay connections explicitly.

    Use this as the escape hatch when ``adbc_auto_patch`` is not appropriate --
    for example, when you need a session-scoped or module-scoped connection, or
    when you prefer explicit control over connection creation.

    Returns a callable: ``(driver_module_name: str, **db_kwargs) -> ReplayConnection``

    The fixture closes all opened connections when the test finishes. Cassette
    paths follow the per-driver subdirectory layout used by auto-patch.

    Example::

        @pytest.mark.adbc_cassette("my_test")
        def test_my_query(adbc_connect):
            conn = adbc_connect("adbc_driver_snowflake.dbapi", uri=os.environ["SF_URI"])
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
    """
    opened: list[Any] = []

    def _factory(driver_module_name: str, **db_kwargs: Any) -> Any:
        conn = adbc_replay.wrap_from_item(
            driver_module_name,
            request.node,
            db_kwargs=db_kwargs,
        )
        opened.append(conn)
        return conn

    yield _factory

    for conn in opened:
        with contextlib.suppress(Exception):
            conn.close()
