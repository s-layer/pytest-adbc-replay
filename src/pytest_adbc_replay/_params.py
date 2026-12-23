"""Parameter serialisation for cassette key computation and storage."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING, Any, NotRequired, TypeAlias, TypedDict, cast
from uuid import UUID

if sys.version_info >= (3, 12):
    from typing import override
elif TYPE_CHECKING:
    from typing_extensions import override
else:

    def override(f: Callable[..., Any]) -> Callable[..., Any]:
        """`typing.override` before 3.12: a marker for the type checker only."""
        return f


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


class SerialiserHandler(TypedDict):
    """
    How to store one parameter type in a cassette, for the ``adbc_param_serialisers`` fixture.

    Attributes:
        serialise: Turns a value of the type into something ``json.dumps`` accepts. Its
            result is written to the ``.json`` file and is part of the key a query is
            matched on, so it must give the same output for the same value every run.
        deserialise: Accepted for compatibility and never called. Replay matches queries
            on the serialised form and never rebuilds the Python values.
    """

    serialise: Callable[[Any], Any]
    deserialise: NotRequired[Callable[[Any], Any]]


SerialiserRegistry: TypeAlias = dict[type[Any], SerialiserHandler]


class _NoDefaultSerialisers(SerialiserRegistry):
    """
    Sentinel dict subclass.

    Instances preserve sentinel identity through ``|`` merges so that
    ``build_registry`` can detect them and skip the built-in merge::

        NO_DEFAULT_SERIALISERS | {MyType: handler}
        → _NoDefaultSerialisers({MyType: handler})
        → build_registry returns {MyType: handler}  (no built-ins)
    """

    @override
    def __or__(self, other: SerialiserRegistry) -> _NoDefaultSerialisers:
        return _NoDefaultSerialisers({**self, **other})

    @override
    def __ror__(self, other: SerialiserRegistry) -> _NoDefaultSerialisers:
        return _NoDefaultSerialisers({**other, **self})


NO_DEFAULT_SERIALISERS: _NoDefaultSerialisers = _NoDefaultSerialisers()


# ---------------------------------------------------------------------------
# Built-in serialisers
# ---------------------------------------------------------------------------


def _ser_datetime(v: datetime) -> dict[str, str]:
    return {"__type__": "datetime", "value": v.isoformat()}


def _ser_date(v: date) -> dict[str, str]:
    return {"__type__": "date", "value": v.isoformat()}


def _ser_time(v: time) -> dict[str, str]:
    return {"__type__": "time", "value": v.isoformat()}


def _ser_decimal(v: Decimal) -> dict[str, str]:
    return {"__type__": "Decimal", "value": str(v)}


def _ser_bytes(v: bytes) -> dict[str, str]:
    return {"__type__": "bytes", "value": v.hex()}


def _ser_uuid(v: UUID) -> dict[str, str]:
    return {"__type__": "UUID", "value": str(v)}


# Built-in type registry — covers the most common non-JSON-native Python types.
_BUILTIN_SERIALISERS: SerialiserRegistry = {
    datetime: {"serialise": _ser_datetime},
    date: {"serialise": _ser_date},
    time: {"serialise": _ser_time},
    Decimal: {"serialise": _ser_decimal},
    bytes: {"serialise": _ser_bytes},
    UUID: {"serialise": _ser_uuid},
}


def _check_handlers(registry: Mapping[type[Any], object]) -> None:
    """Raise ``TypeError`` for a handler without a callable ``serialise`` entry."""
    for typ, handler in registry.items():
        serialise = (
            cast("dict[str, object]", handler).get("serialise")
            if isinstance(handler, dict)
            else None
        )
        if not callable(serialise):
            raise TypeError(
                f"adbc_param_serialisers: the handler for {typ.__qualname__} must be a dict "
                f"with a callable 'serialise' entry, such as {{'serialise': str}}; "
                f"got {handler!r}."
            )


def build_registry(user_serialisers: SerialiserRegistry | None) -> SerialiserRegistry:
    """
    Build serialiser registry by merging built-ins with user-provided serialisers.

    Three behaviours:

    * ``None`` → built-in registry only (default when fixture is not overridden).
    * ``_NoDefaultSerialisers`` instance (including ``NO_DEFAULT_SERIALISERS`` and
      ``NO_DEFAULT_SERIALISERS | {types}``) → only the entries in that dict, no
      built-ins added.
    * Any other non-empty dict → built-ins merged with user entries; user wins on
      conflict.

    Args:
        user_serialisers: User registry from adbc_param_serialisers fixture, or None.

    Returns:
        Merged registry dict.

    Raises:
        TypeError: If a user handler has no callable ``serialise`` entry.
    """
    if user_serialisers is None:
        return dict(_BUILTIN_SERIALISERS)
    _check_handlers(user_serialisers)
    if isinstance(user_serialisers, _NoDefaultSerialisers):
        return dict(user_serialisers)
    if not user_serialisers:
        return {}
    return {**_BUILTIN_SERIALISERS, **user_serialisers}


def _find_handler(v: Any, registry: SerialiserRegistry) -> SerialiserHandler | None:
    """
    Return the handler registered for the most specific type ``v`` is an instance of.

    The value's own class and its bases are tried in MRO order, so a handler for a subclass
    (``pandas.Timestamp``) wins over one for its base (``datetime``) whatever order they were
    registered in. A type that is not a base class, such as an ABC with registered virtual
    subclasses or a ``runtime_checkable`` Protocol, is matched with ``isinstance`` afterwards,
    in registration order.
    """
    for cls in type(v).__mro__:
        if cls in registry:
            return registry[cls]
    for registered, handler in registry.items():
        if isinstance(v, registered):
            return handler
    return None


def _serialise_value(v: Any, registry: SerialiserRegistry) -> Any:
    """Serialise a single parameter value to a JSON-safe form."""
    if v is None:
        return None
    # JSON-native types pass through unchanged. A subclass of one (an IntEnum, numpy.float64)
    # goes to its registered handler first, and passes through only when there is none.
    if type(v) in (bool, int, float, str):
        return v
    handler = _find_handler(v, registry)
    if handler is not None:
        result: Any = handler["serialise"](v)
        return result
    if isinstance(v, (int, float, str)):
        return v
    raise TypeError(
        f"Cannot serialise parameter of type {type(v).__qualname__!r}.\n"
        f"Register a custom handler via the adbc_param_serialisers fixture:\n\n"
        f"    @pytest.fixture(scope='session')\n"
        f"    def adbc_param_serialisers():\n"
        f"        return {{\n"
        f"            {type(v).__qualname__}: {{\n"
        f"                'serialise': lambda v: ...,\n"
        f"            }},\n"
        f"        }}"
    )


def serialise_params(
    params: Any,
    registry: SerialiserRegistry,
) -> Any:
    """
    Serialise execute() parameters to a JSON-safe structure.

    Handles None, sequences (list/tuple), and dicts by recursing into elements.
    Non-JSON-native types are encoded with type tags using the registry.

    Args:
        params: Parameters from ReplayCursor.execute(). May be None, list, tuple, or dict.
        registry: Serialiser registry from build_registry().

    Returns:
        JSON-safe structure (None, list, or dict).

    Raises:
        TypeError: If a parameter value cannot be serialised by any registry entry.
    """
    if params is None:
        return None
    if isinstance(params, (list, tuple)):
        return [_serialise_value(v, registry) for v in params]
    if isinstance(params, dict):
        return {str(k): _serialise_value(v, registry) for k, v in params.items()}
    # Single value (rare — most ADBC drivers use list/tuple)
    return _serialise_value(params, registry)


def cassette_key(canonical_sql: str, params_raw: Any) -> tuple[str, str]:
    """
    Return the key a cassette interaction is matched on.

    Recording, replay and the cassette loader all key through this one function, and all
    pass it the parameters in the form written to the ``.json`` file: serialised, then
    scrubbed. So a scrubbed value is part of the key, and a query run again with the real
    value replays the recording made with the scrubbed one.

    Args:
        canonical_sql: Normalised SQL from ``normalise_sql()``.
        params_raw: Serialised and scrubbed parameters, as written to the cassette.

    Returns:
        ``(canonical_sql, params_json)``, with dict keys sorted so the order params were
        passed in does not matter.
    """
    return (canonical_sql, json.dumps(params_raw, sort_keys=True))
