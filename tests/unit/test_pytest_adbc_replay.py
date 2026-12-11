"""Basic tests for pytest_adbc_replay."""

import pytest_adbc_replay


def test_public_api() -> None:
    assert sorted(pytest_adbc_replay.__all__) == [
        "CassetteMissError",
        "NO_DEFAULT_SERIALISERS",
        "NormalisationWarning",
        "ReplaySession",
        "SerialiserHandler",
    ]
    for name in pytest_adbc_replay.__all__:
        assert getattr(pytest_adbc_replay, name) is not None
