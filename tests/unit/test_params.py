"""Tests for parameter serialisation and the NO_DEFAULT_SERIALISERS sentinel."""

from __future__ import annotations

from datetime import date, datetime
from enum import IntEnum
from typing import Any, Protocol, cast, runtime_checkable

import pytest

from pytest_adbc_replay import NO_DEFAULT_SERIALISERS, SerialiserHandler
from pytest_adbc_replay._params import _NoDefaultSerialisers, build_registry, serialise_params


class TestNoDefaultSerialisers:
    """NO_DEFAULT_SERIALISERS sentinel identity and | behaviour."""

    def test_is_instance_of_sentinel_type(self) -> None:
        assert isinstance(NO_DEFAULT_SERIALISERS, _NoDefaultSerialisers)

    def test_bare_sentinel_is_empty(self) -> None:
        assert NO_DEFAULT_SERIALISERS == {}

    def test_or_returns_sentinel_type(self) -> None:
        result = NO_DEFAULT_SERIALISERS | {str: {"serialise": str}}
        assert isinstance(result, _NoDefaultSerialisers)

    def test_ror_returns_sentinel_type(self) -> None:
        result = {str: {"serialise": str}} | NO_DEFAULT_SERIALISERS
        assert isinstance(result, _NoDefaultSerialisers)

    def test_or_preserves_entries(self) -> None:
        handler: SerialiserHandler = {"serialise": str}
        result = NO_DEFAULT_SERIALISERS | {str: handler}
        assert result == {str: handler}

    def test_or_with_multiple_types(self) -> None:
        h1 = {"serialise": str}
        h2 = {"serialise": repr}
        result = NO_DEFAULT_SERIALISERS | {str: h1, bytes: h2}
        assert result == {str: h1, bytes: h2}

    def test_chained_or_keeps_every_entry(self) -> None:
        h1 = {"serialise": str}
        h2 = {"serialise": repr}
        result = NO_DEFAULT_SERIALISERS | {str: h1} | {bytes: h2}
        assert result == {str: h1, bytes: h2}
        assert isinstance(result, _NoDefaultSerialisers)


class TestBuildRegistry:
    """build_registry() behaviour for all input cases."""

    def test_none_returns_builtins(self) -> None:
        result = build_registry(None)
        assert datetime in result
        assert date in result

    def test_bare_sentinel_returns_empty(self) -> None:
        result = build_registry(NO_DEFAULT_SERIALISERS)
        assert result == {}

    def test_sentinel_or_types_excludes_builtins(self) -> None:
        handler: SerialiserHandler = {"serialise": str}
        result = build_registry(NO_DEFAULT_SERIALISERS | {float: handler})
        assert result == {float: handler}
        assert datetime not in result
        assert date not in result

    def test_sentinel_or_types_with_builtin_type_replaces_only_that_type(self) -> None:
        # User overrides date handler — only date is in the result, no other builtins
        def ser_date(d: date) -> int:
            return d.year

        custom_handler: SerialiserHandler = {"serialise": ser_date}
        result = build_registry(NO_DEFAULT_SERIALISERS | {date: custom_handler})
        assert result == {date: custom_handler}
        assert datetime not in result

    def test_plain_dict_merges_with_builtins(self) -> None:
        handler: SerialiserHandler = {"serialise": str}
        result = build_registry({float: handler})
        assert float in result
        assert datetime in result

    def test_plain_dict_user_wins_on_conflict(self) -> None:
        def ser_custom(d: date) -> str:
            return "custom"

        custom_handler: SerialiserHandler = {"serialise": ser_custom}
        result = build_registry({date: custom_handler})
        assert result[date] is custom_handler
        assert datetime in result  # other builtins preserved

    def test_plain_empty_dict_returns_empty(self) -> None:
        result = build_registry({})
        assert result == {}

    def test_handler_without_serialise_is_rejected(self) -> None:
        with pytest.raises(TypeError, match=r"handler for float must be a dict with a callable"):
            build_registry(cast("Any", {float: {}}))  # deliberately malformed

    def test_bare_callable_handler_is_rejected(self) -> None:
        with pytest.raises(TypeError, match=r"handler for float must be a dict with a callable"):
            build_registry(cast("Any", {float: str}))  # deliberately malformed


class _Timestamp(datetime):
    """A datetime subclass, like ``pandas.Timestamp``."""


class TestHandlerLookup:
    """serialise_params() picks the handler registered for the most specific type."""

    def test_user_handler_for_a_subclass_of_a_builtin_type_wins(self) -> None:
        def custom(v: _Timestamp) -> str:
            return "custom"

        registry = build_registry({_Timestamp: {"serialise": custom}})
        assert serialise_params([_Timestamp(2026, 1, 1)], registry) == ["custom"]

    def test_builtin_datetime_handler_beats_the_date_handler(self) -> None:
        registry = build_registry(None)
        result = serialise_params([datetime(2026, 1, 1, 12)], registry)  # noqa: DTZ001
        assert result == [{"__type__": "datetime", "value": "2026-01-01T12:00:00"}]


class _Score(float):
    """A float subclass, like ``numpy.float64``."""


class _Tier(IntEnum):
    GOLD = 1


@runtime_checkable
class _HasValue(Protocol):
    value: int


class _Boxed:
    def __init__(self, value: int) -> None:
        self.value = value


class TestHandlerLookupEdges:
    """Handlers for subclasses of JSON-native types and for Protocol keys."""

    def test_handler_for_a_float_subclass_is_used(self) -> None:
        registry = build_registry({_Score: {"serialise": lambda v: {"f64": float(v)}}})
        assert serialise_params([_Score(1.5)], registry) == [{"f64": 1.5}]

    def test_handler_for_an_int_enum_is_used(self) -> None:
        registry = build_registry({_Tier: {"serialise": lambda v: v.name}})
        assert serialise_params([_Tier.GOLD], registry) == ["GOLD"]

    def test_unhandled_subclass_of_a_native_type_passes_through(self) -> None:
        registry = build_registry(None)
        assert serialise_params([_Score(2.5), _Tier.GOLD], registry) == [2.5, 1]

    def test_runtime_checkable_protocol_with_data_member_is_matched(self) -> None:
        # issubclass() refuses a Protocol with non-method members; isinstance() does not.
        registry = build_registry({_HasValue: {"serialise": lambda v: v.value}})
        assert serialise_params([_Boxed(7)], registry) == [7]
