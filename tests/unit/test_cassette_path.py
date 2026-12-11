"""Tests for cassette path derivation from pytest node IDs."""

from __future__ import annotations

from pathlib import Path

from pytest_adbc_replay._cassette_path import node_id_to_cassette_path
from pytest_adbc_replay._session import ReplaySession

_BASE = Path("tests/cassettes")


class TestNodeIdToCassettePath:
    """Tests for the node_id_to_cassette_path function."""

    def test_basic_function_node_id(self) -> None:
        """Simple module + function -> two-segment path."""
        result = node_id_to_cassette_path("tests/test_basic.py::test_something", _BASE)
        assert result == _BASE / "test_basic" / "test_something"

    def test_strips_tests_prefix(self) -> None:
        """tests/ prefix is removed so cassette paths don't double-nest."""
        result = node_id_to_cassette_path("tests/test_basic.py::test_fn", _BASE)
        assert "tests" not in str(result.relative_to(_BASE))

    def test_nested_module(self) -> None:
        """Subdirectory module preserves directory structure."""
        result = node_id_to_cassette_path("tests/foo/test_bar.py::test_fn", _BASE)
        assert result == _BASE / "foo" / "test_bar" / "test_fn"

    def test_class_and_method(self) -> None:
        """Class and method become separate path segments."""
        result = node_id_to_cassette_path("tests/foo/test_bar.py::TestClass::test_method", _BASE)
        assert result == _BASE / "foo" / "test_bar" / "TestClass" / "test_method"

    def test_parametrize_brackets_slugified(self) -> None:
        """Pytest parametrize brackets [param-1] are slugified to _param_1_."""
        result = node_id_to_cassette_path("tests/test_basic.py::test_something[param-1]", _BASE)
        # Brackets and hyphens -> underscores; preserves casing
        assert result == _BASE / "test_basic" / "test_something_param_1_"

    def test_spaces_slugified(self) -> None:
        """Spaces in parametrize values are slugified."""
        result = node_id_to_cassette_path("tests/test_basic.py::test_fn[hello world]", _BASE)
        assert result == _BASE / "test_basic" / "test_fn_hello_world_"

    def test_preserves_original_casing(self) -> None:
        """Casing is NOT lowercased -- TestClass stays TestClass."""
        result = node_id_to_cassette_path("tests/test_file.py::MyTestClass::my_Test_Method", _BASE)
        assert "MyTestClass" in str(result)
        assert "my_Test_Method" in str(result)

    def test_strips_py_extension(self) -> None:
        """Module .py extension is stripped from cassette path."""
        result = node_id_to_cassette_path("tests/test_basic.py::test_fn", _BASE)
        for part in result.parts:
            assert not part.endswith(".py"), f"Part {part!r} still has .py extension"

    def test_custom_cassette_dir(self) -> None:
        """cassette_dir parameter is respected."""
        custom = Path("custom/cassettes")
        result = node_id_to_cassette_path("tests/test_basic.py::test_fn", custom)
        assert result.is_relative_to(custom)

    def test_no_tests_prefix(self) -> None:
        """Node IDs without tests/ prefix work without stripping."""
        result = node_id_to_cassette_path("test_basic.py::test_fn", _BASE)
        assert result == _BASE / "test_basic" / "test_fn"


def _resolved_path(nodeid: str, driver: str | None = None, segments: tuple[str, ...] = ()) -> Path:
    """The cassette path ReplaySession resolves for a test without a marker."""
    session = ReplaySession(mode="none", cassette_dir=_BASE)
    path, _ = session._resolve(
        driver or "adbc_driver_unused",
        nodeid,
        None,
        diff_segments=segments,
        per_driver=driver is not None,
    )
    return path


class TestDriverModuleNameSubdir:
    """Per-driver cassette subdirectories, as auto-patch and adbc_connect use."""

    def test_driver_subdir_appended(self) -> None:
        """The driver module name is the final path component."""
        result = _resolved_path("tests/test_foo.py::test_bar", "adbc_driver_snowflake")
        assert result == _BASE / "test_foo" / "test_bar" / "adbc_driver_snowflake"

    def test_no_driver_subdir_is_the_node_id_path(self) -> None:
        """Without the per-driver layout the path is the node ID path alone, as for wrap()."""
        result = _resolved_path("tests/test_foo.py::test_bar")
        assert result == node_id_to_cassette_path("tests/test_foo.py::test_bar", _BASE)

    def test_driver_subdir_with_dotted_module_name(self) -> None:
        """Driver module names with dots (e.g. adbc_driver_sqlite.dbapi) are kept verbatim."""
        result = _resolved_path("tests/test_foo.py::test_bar", "adbc_driver_sqlite.dbapi")
        assert result == _BASE / "test_foo" / "test_bar" / "adbc_driver_sqlite.dbapi"

    def test_driver_subdir_with_nested_node_id(self) -> None:
        """Per-driver subdir appended after full node path including class name."""
        result = _resolved_path(
            "tests/foo/test_bar.py::TestClass::test_method", "adbc_driver_duckdb"
        )
        assert result == (
            _BASE / "foo" / "test_bar" / "TestClass" / "test_method" / "adbc_driver_duckdb"
        )


class TestDifferentiatorSegments:
    """Path segments from cassette_differentiator_keys."""

    def test_single_differentiator_segment_appended(self) -> None:
        """("mysql",) appends 'mysql' after the driver module name."""
        result = _resolved_path(
            "tests/test_foo.py::test_bar", "adbc_driver_manager.dbapi", ("mysql",)
        )
        assert result == (_BASE / "test_foo" / "test_bar" / "adbc_driver_manager.dbapi" / "mysql")

    def test_multiple_differentiator_segments_appended(self) -> None:
        """("mysql", "v2") appends both segments in order."""
        result = _resolved_path(
            "tests/test_foo.py::test_bar", "adbc_driver_manager.dbapi", ("mysql", "v2")
        )
        assert result == (
            _BASE / "test_foo" / "test_bar" / "adbc_driver_manager.dbapi" / "mysql" / "v2"
        )

    def test_differentiator_segments_without_driver_subdir(self) -> None:
        """Segments are appended even without the per-driver layout, as for wrap()."""
        result = _resolved_path("tests/test_foo.py::test_bar", segments=("mysql",))
        assert result == _BASE / "test_foo" / "test_bar" / "mysql"


class TestDifferentiatorSegmentSanitization:
    """
    Tests for _extract_differentiator_segments value sanitization.

    Differentiator values from db_kwargs can be short driver names
    (e.g. "mysql") or absolute .so paths (e.g. "/usr/lib/libadbc_driver_snowflake.so").
    The method must sanitize values so that absolute paths never corrupt
    the cassette directory layout via Path.joinpath().
    """

    def _make_session(self) -> ReplaySession:
        return ReplaySession(mode="none")

    def test_short_name_mysql_unchanged(self) -> None:
        """Short driver name 'mysql' passes through unchanged."""
        session = self._make_session()
        result = session._extract_differentiator_segments({"driver": "mysql"}, ("driver",))
        assert result == ("mysql",)

    def test_short_name_databricks_unchanged(self) -> None:
        """Short driver name 'databricks' passes through unchanged."""
        session = self._make_session()
        result = session._extract_differentiator_segments({"driver": "databricks"}, ("driver",))
        assert result == ("databricks",)

    def test_absolute_so_path_sanitized_to_stem(self) -> None:
        """Absolute .so path is sanitized to just the filename stem."""
        session = self._make_session()
        result = session._extract_differentiator_segments(
            {"driver": "/usr/lib/libadbc_driver_snowflake.so"}, ("driver",)
        )
        assert result == ("libadbc_driver_snowflake",)

    def test_relative_path_with_extension_sanitized_to_stem(self) -> None:
        """Relative path with extension is sanitized to just the stem."""
        session = self._make_session()
        result = session._extract_differentiator_segments(
            {"driver": "drivers/libfoo.so"}, ("driver",)
        )
        assert result == ("libfoo",)

    def test_multiple_dots_in_value_produces_stem(self) -> None:
        """Value with multiple dots produces the stem (last extension stripped)."""
        session = self._make_session()
        result = session._extract_differentiator_segments(
            {"driver": "lib.driver.v2.so"}, ("driver",)
        )
        assert result == ("lib.driver.v2",)

    def test_plain_value_without_path_or_extension_unchanged(self) -> None:
        """Plain value without path separators or extension is unchanged."""
        session = self._make_session()
        result = session._extract_differentiator_segments({"driver": "databricks"}, ("driver",))
        assert result == ("databricks",)

    def test_none_db_kwargs_returns_empty(self) -> None:
        """None db_kwargs returns empty tuple."""
        session = self._make_session()
        result = session._extract_differentiator_segments(None, ("driver",))
        assert result == ()

    def test_empty_db_kwargs_returns_empty(self) -> None:
        """Empty db_kwargs returns empty tuple."""
        session = self._make_session()
        result = session._extract_differentiator_segments({}, ("driver",))
        assert result == ()
