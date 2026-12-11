# Changelog

## [1.4.0] - 2026-12-11

### Features

- Param serialiser handlers have a type: `SerialiserHandler`, a `TypedDict` exported from `pytest_adbc_replay`, with a required `serialise` callable. `deserialise` is still accepted but nothing calls it.

### Changes

- A handler in `adbc_param_serialisers` without a callable `serialise`, such as a bare callable (`{np.ndarray: lambda a: a.tolist()}`, the shape the docs used to show), now raises `TypeError` when a test opens a cursor, including tests that never pass a value of that type. It used to fail only at `execute()` with a value of that type, with an unclear error. Write it as `{np.ndarray: {"serialise": lambda a: a.tolist()}}`.
- A non-callable `adbc_scrubber` now makes the `adbc_replay` fixture raise `TypeError`. It used to be skipped without a word, so the values it should have scrubbed went into the cassette.
- An unknown `adbc_record_mode` in the ini file (for example `onec`) now stops the run with a usage error at startup. It used to run every test with empty results.
- `ReplaySession` and `CassetteConfig` now raise `ValueError` for an unknown record mode, for the same reason.
- A param that subclasses `int`, `float` or `str` (an `IntEnum`, `numpy.float64`) now goes to the handler registered for its type, when there is one, instead of being stored as the plain number or string. Without a handler it is stored as before.

### Fixes

- A query whose params were scrubbed now replays. Recording keyed the interaction on the scrubbed params, while replay keyed on the live ones, so the query raised `CassetteMissError` in `none` mode and was recorded again on every `new_episodes` run. Recording and replay now build the key the same way, from the serialised and scrubbed params. Cassettes recorded with a scrubber already store the scrubbed key, so they need no re-recording.
- **Re-recording:** two kinds of 1.3 cassette can stop replaying, because the param form they match on changes. A cassette recorded before you added a scrubber stores the unscrubbed value, while replay now looks for the scrubbed one. A cassette whose params a different handler now serialises (a subclass handler that now wins over the built-in `datetime` one, a handler for an `IntEnum` or a `float` subclass that used to be skipped, or `NO_DEFAULT_SERIALISERS | {date: h1, datetime: h2}`, where a `datetime` used to go to `h1`) stores the old form. Re-record those cassettes with `--adbc-record=all`.
- Chaining `|` on `NO_DEFAULT_SERIALISERS` (`NO_DEFAULT_SERIALISERS | {A: h} | {B: h}`) kept only the last entry. It now keeps every entry.
- A handler for a subclass of a built-in type, such as `pandas.Timestamp`, is now used. The built-in `datetime` handler used to win. Lookup now walks the value's class hierarchy and picks the most specific handler.
- A cassette with more than 999 interactions now replays in recorded order. Files were sorted by name, so `1000_` came before `101_`.
- A replay miss's "Interaction N not found" message now names the position of the query that missed, not the cassette's length.
- With `adbc_auto_patch`, a patched `connect()` ignored your `adbc_scrubber` and `adbc_param_serialisers` fixtures until some test requested `adbc_replay`, so a suite that relied on auto-patch alone wrote unscrubbed secrets and unserialised params into its cassettes. With `adbc_auto_patch` set, the plugin now resolves `adbc_replay` for every test marked `adbc_cassette`; tests without the marker, and suites without `adbc_auto_patch`, don't build the fixtures. Since the session holds one scrubber and one set of serialisers, a cassette test that sees different overrides than the first one did (from a subdirectory's `conftest.py`) now fails at setup: define them once, in the rootdir `conftest.py`. Cassettes recorded through auto-patch alone with a scrubber or serialiser store the unscrubbed form: check them for secrets, and re-record them with `--adbc-record=all`.

## [1.3.0] - 2026-10-27

### Changes

- All of a test's connections on one cassette now share a single replay queue. If a test repeats a query on new connections (for example a count before and after an insert, each on its own pool checkout), the replay returns each recording in the order it was recorded. Until now, every connection got its own copy of the queue and replayed the first recording again. Clones no longer each replay the same single recording: in a cassette where two connections both replayed one recording of a query, the second one now fails with `CassetteMissError` in `none` mode and in a replaying `once` test (in `new_episodes` it records a new interaction instead), so re-record it.

### Fixes

- `--adbc-record=once` stopped recording after a test's first query: once that query was written, the cassette counted as recorded, so the test's next query, on any cursor or connection, replayed and failed with `CassetteMissError`. The record-or-replay decision is now made once per test, at its first query, and applies to every query the test runs. A test that opens a new connection per query, as a connection pool does, records a complete cassette.
- `--adbc-record=all` could lose recordings when a test used more than one cursor or connection. A second cursor overwrote the first cursor's `000_*` files, and a second connection deleted the cassette again. The cassette is now deleted once per test and each recording takes the next free interaction number.
- A query run from a fixture's teardown now records into, and replays from, the test's cassette state. Auto-patched `connect()` calls made during fixture teardown are intercepted too.
- In `once` and `all` modes, a cursor that only records no longer re-reads every interaction recorded so far. In other modes the cassette is read under a lock, so a threaded pool never reads an interaction that is still being written.

## [1.2.0] - 2026-10-26

### Features

- New `adbc_scrub_result_keys` setting redacts values in recorded query results, not just params. A string column with a listed name has its values replaced with `REDACTED`. So does each listed key inside a string cell that holds JSON, such as the `owner` email in Databricks `DESCRIBE ... AS JSON` output. The recording run gets the scrubbed table too, so recording and replay return the same rows.

### Fixes

- Snowflake `SHOW` statements were recorded with an empty cassette key, so every `SHOW` in a test shared one key. `DESCRIBE` with any object kind other than `TABLE` (`DESCRIBE SEMANTIC VIEW x`, `DESCRIBE VIEW x`, `DESCRIBE SCHEMA x`, `DESCRIBE FUNCTION f` and so on) was recorded as plain `DESCRIBE x`. These statements now keep their full text, which changes their keys, so re-record cassettes that hold them. With no `adbc_dialect` set, no sqlglot generator keeps a `DESCRIBE` kind, so those statements take the whitespace-only fallback and emit `NormalisationWarning`: their keys keep keyword case as written. Keys for all other statements, including `DESCRIBE TABLE x`, are unchanged.

## [1.1.2] - 2026-10-14

### Changes

- The project moved to the s-layer GitHub organisation. The package's Homepage, Source, Issues and Documentation links now point at github.com/s-layer/pytest-adbc-replay and s-layer.github.io/pytest-adbc-replay. No code changes.

## [1.1.1] - 2026-06-23

### Fixes

- Record mode now preserves the real driver's `connect()` signature on the auto-patched module (`functools.wraps`). Callers that introspect `inspect.signature(driver.connect).parameters` to choose their call convention — notably adbc-poolhouse distinguishing `db_kwargs={...}` "Family A" drivers (Snowflake, PostgreSQL, BigQuery, FlightSQL) from `**kwargs` "Family B" drivers (DuckDB, SQLite) — previously saw the patched `(**kwargs)` signature, mis-detected a Family-A driver as Family B, and flat-unpacked its options. The real driver then received `db_kwargs=None`, surfacing (for Snowflake) as `OperationalError: 260000: account is empty`. The bug affected record mode only against Family-A drivers; replay never opens a real connection, and Family-B drivers genuinely want flat unpacking, so it was previously invisible.

## [1.1.0] - 2026-06-14

### Breaking Changes

- Cursor fetch methods (`fetch_arrow_table`, `fetchall`, `fetchone`, `fetchmany`, and `fetchallarrow` via delegation) now raise `ProgrammingError` when called before `execute()`, matching real ADBC. They previously returned an empty result or `None`. Migration: call a fetch method only after `execute()`.

### Features

- Full ADBC Cursor API parity for ReplayCursor (FETCH-01..05, DBAPI-01..07, ADBCX-01..04)
- Arrow and DataFrame fetch methods: `fetch_record_batch`, `fetch_arrow`, `fetchallarrow`, `fetch_df`, `fetch_polars` (pandas and polars imported lazily, no packaging extras)
- DBAPI completeness: iteration via `next`, `rownumber`, `connection`, no-op `setinputsizes`/`setoutputsize`, and intentional `NotSupportedError` for `nextset`/`callproc`
- ADBC extension methods: record mode delegates to the real cursor; replay derives `adbc_execute_schema` from the cassette, no-ops `adbc_cancel`/`adbc_prepare`, and raises `NotSupportedError` for `adbc_ingest`, partition methods, and `adbc_statement`
- Introspection parity test (PARITY-01) asserting the full real Cursor surface is covered and failing loudly when ADBC adds a member
- Cursor Surface reference page (DOC-01) documenting every member and its replay-mode behavior

## [1.0.0] - 2026-03-01

### Features

- Record ADBC cursor queries to cassette files and replay them without a live database connection
- Four record modes: none (replay-only), once, new_episodes, all
- SQL normalisation via sqlglot for stable cassette keys across whitespace and casing variations
- Arrow IPC cassette storage preserving schema metadata
- pyproject.toml / pytest.ini configuration (adbc_cassette_dir, adbc_record_mode, adbc_dialect)
- Scrubber hook slot for sensitive data redaction (adbc_scrubber fixture)
- Public types: CassetteMissError, NormalisationWarning, NO_DEFAULT_SERIALISERS, ReplaySession
- PEP 561 py.typed marker for downstream type-checker support
- Implement plugin skeleton and cursor proxy
- Add SQL normaliser with normalise_sql() and NormalisationWarning
- Add parameter serialisation registry with type-tagged JSON serialisation
- Add cassette I/O with Arrow IPC, JSON, and SQL file storage
- Wire record/replay state machine through connection stack
- Wire ini config, report header, and scrubber fixture
