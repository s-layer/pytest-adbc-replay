# Guidance for AI Agents

This document provides context for AI assistants (like Claude Code) working on this project.

## Project Structure

- **Source**: `src/pytest_adbc_replay/` - All package code
- **Tests**: `tests/` - Pytest test suite with fixtures in conftest.py
- **Build**: uv + pyproject.toml, uv_build backend
- **Python**: >=3.11, type-checked with ty

## Quality Gates (Mandatory)

All code must pass these checks before committing. We use [prek](https://prek.j178.dev/) — a fast, Rust-based runner for `.pre-commit-config.yaml` hooks:

```bash
prek run --all-files  # Runs the hooks: typecheck, lint, format. Not the tests.
uv run pytest         # The tests, which no prek hook runs
```

Or run individually:
```bash
uv run ty check      # Type checking
uv run ruff check    # Linting
uv run ruff format --check  # Format validation
uv run pytest        # Test suite
```

Apply formatting: `uv run ruff format`

## Code Conventions

- **Line length**: 100 characters maximum
- **Docstrings**: Multi-line docstrings use D213 format (summary on second line after opening quotes)
- **Type annotations**: fix types rather than suppress findings (see Type Checking Notes); a pyproject.toml-level exemption is the last resort
- **Import sorting**: Automated via ruff isort (I rules)

## Development Workflow

1. Make changes to source code
2. Run quality gates (typecheck, lint, format, test)
3. Commit with conventional commit format: `<type>(<scope>): <message>`
   - Types: feat, fix, docs, chore, test, refactor, perf, style
4. CI runs automatically on push (if GitHub Actions enabled)

## Type Checking Notes

- ty runs with extra rules on and warnings as errors (`[tool.ty.*]` in pyproject.toml); ruff's `ANN` rules catch unannotated parameters, which ty treats as unknown
- Silence a ty finding with `# ty: ignore[rule] -- reason`, and only where no type hint can say it
- Use `from __future__ import annotations` only when necessary for forward references
- Use `TYPE_CHECKING` blocks to avoid circular imports

## Testing Patterns

- Fixtures in `tests/conftest.py` (centralized)
- Test classes group related behaviors
- Test naming: `test_<specific_behavior>`
- Coverage reported but not enforced (visibility only)

## Package Structure

- Public API defined in `src/pytest_adbc_replay/__init__.py` via `__all__`
- Version managed in pyproject.toml only (no __version__ in __init__.py)
- Type information available (py.typed marker present)

## Build and Release

- Build: `uv build` (creates wheel + sdist)
- Validate: Test installation in isolated venv before publishing
- Release: Push semver tag (v1.2.3) to trigger automated PyPI publish (if GitHub Actions enabled)

## Common Commands

```bash
# Development setup
uv sync --dev

# Run all quality checks (prek runs no tests, so pytest is separate)
prek run --all-files && uv run pytest

# Run quality checks individually
uv run ty check && uv run ruff check && uv run ruff format --check && uv run pytest

# Auto-fix formatting and linting
uv run ruff format && uv run ruff check --fix

# Run tests with coverage
uv run pytest --cov=src/pytest_adbc_replay --cov-report=term

# Build package
uv build
```

## Documentation

### Skills for documentation tasks

Subagents (gsd-executor, gsd-planner, etc.) do not have access to the `Skill` tool. When a plan includes documentation tasks, the planner must include skill files directly in the plan's `<execution_context>` block so the executor has the instructions inline.

For any PLAN.md that writes or substantially rewrites documentation, add to its `<execution_context>`:

```
@/Users/paul/.claude/skills/diataxis-documentation/SKILL.md
@/Users/paul/.claude/skills/diataxis-documentation/references/tutorials.md
@/Users/paul/.claude/skills/diataxis-documentation/references/how-to-guides.md
@/Users/paul/.claude/skills/diataxis-documentation/references/reference.md
@/Users/paul/.claude/skills/diataxis-documentation/references/explanation.md
@/Users/paul/.claude/skills/humanizer/SKILL.md
```

### When to apply

- **New pages:** full diataxis + humanizer workflow (mandatory)
- **Major rewrites (>50% of page changed):** full workflow (mandatory)
- **Minor fixes (typos, version numbers, small corrections):** not required

### Humanizer pass

Every task that produces or substantially modifies a `.md` file must include an explicit sub-step: apply humanizer review and edit in place before marking the task done. Check for: AI vocabulary, em-dash overuse, rule-of-three, promotional language, `-ing` phrase endings.

### Content types

- **Tutorial** (`docs/src/tutorial/`): Learning-oriented, guided from install to first working replay. Copy-pasteable code at every step.
- **How-to guides** (`docs/src/how-to/`): Goal-oriented, assumes reader knows the basics. Solve one specific task per guide.
- **Reference** (`docs/src/reference/`): Auto-generated via mkdocstrings + `gen_ref_pages.py` for module API. Hand-crafted pages for config keys, CLI flags, fixtures, markers, record modes, cassette format.
- **Explanation** (`docs/src/explanation/`): Understanding-oriented, "why" not "how". No step-by-step instructions — link to tutorials/how-tos for action items.

### Writing voice

- **Audience:** Python/pytest users who want to test against a real database without running one in CI
- **Tone:** Direct and practical (like pytest's own docs)
- **Perspective:** Second person ("you") for Tutorial and How-To; neutral for Reference and Explanation

## Notes for Agents

- Always run quality gates before committing
- Follow conventional commit format for commit messages
- Add new dev dependencies to `[dependency-groups]` dev section in pyproject.toml
- Update __all__ in __init__.py when adding public APIs
- Write tests for new features (prefer TDD when appropriate)

## GitHub Actions lockfile

`.github/workflows/actions.lock` pins every action the workflows use, including the actions those actions use, to an exact commit. After adding a workflow or changing any `uses:` line, run `gh actions-lock --no-interactive` and commit the lockfile with the workflow change, or the "Verify lockfile" check fails. Install the extension with `gh extension install github/gh-actions-lock --pin v0.4.1`. Never edit the lockfile by hand. Dependabot updates it in its own PRs.

## Opening pull requests

When you open a pull request, ask the user whether it needs a review. If they say yes:

1. Mark the PR ready for review, since the review bot skips drafts.
2. Request a review from `anentropic-reviewbot`. Claude then posts inline comments and a summary on the PR.
3. Watch the PR and address the review comments and any CI failures as they come in, until CI is green and no blocking comments are left open.

To get another review after pushing fixes, request one from `anentropic-reviewbot` again.
