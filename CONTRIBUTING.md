# Contributing to ALForce

Thank you for your interest in contributing to ALForce!

## Development Setup

```bash
git clone --recurse-submodules https://github.com/LurkerPhD/ALForce.git
cd ALForce
python3 -m venv .venv
source .venv/bin/activate
pip install --no-build-isolation -e ".[dev]"
```

System prerequisites for dual-compilation tests:
- `gfortran` (and optionally `ifort` / `ifx`)
- `g++` or `clang++` (C++17)
- `cmake` >= 3.16 and `ninja`

## Running Checks

```bash
# Python unit tests
pytest tests/unit/ -q

# Harness & driver tests
pytest scripts_v2/tests/ -q

# Static analysis & layer checks
ruff check src/ scripts_v2/ tests/
vulture
bandit -c pyproject.toml -r src/ -q
lint-imports
mypy src/

# C++ runtime & codegen probes (requires gfortran + g++ + cmake + ninja)
python3 scripts_v2/test.py run --kind runtime --fc gfortran -i 4
python3 scripts_v2/test.py run --kind codegen_check --fc gfortran -i 4
```

## Commit & PR Guidelines

- **Commit messages must be in English** (both subject and body), using prefixes such as `fix:`, `feat:`, `refactor:`, `chore:`, or `docs:`.
- Keep changes focused: avoid mixing unrelated refactors with bug fixes.
- Ensure all unit tests, harness tests, and static checks pass before opening a pull request.
- Every bug fix in `src/` should include a minimal reproduction test in `tests/`.
- **Master merge policy:** every first-parent commit on `master` should be a self-contained, revertible unit — use `--no-ff` for multi-commit branches, and fast-forward (no `--no-ff` merge commit) for single-commit changes.
