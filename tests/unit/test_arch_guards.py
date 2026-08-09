"""
Architectural guard tests — catch common anti-patterns and regressions.

Each test is a grep/ast-based assertion that fails if a forbidden
pattern appears in the codebase.
"""

import ast, pathlib

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"


def _get_py_files(dirname):
    """Return all .py files in a source directory."""
    return sorted((SRC / dirname).glob("*.py"))


# ── Guard 1: No isinstance(stmt, dict) in passes/ ─────────────

def test_no_isinstance_dict_in_passes():
    """Passes must not check ``isinstance(stmt, dict)``.

    The old raw AST used dict nodes (``__type__`` pattern).  All
    analysis now operates on typed HIR nodes.  ``isinstance(stmt, dict)``
    indicates a pass is still working with dict AST nodes.
    """
    violations = []
    for pyfile in _get_py_files("passes"):
        text = pyfile.read_text()
        if "isinstance(stmt, dict)" in text or "isinstance(s, dict)" in text:
            violations.append(pyfile.name)
    assert not violations, (
        f"Passes must not check isinstance(stmt, dict).  "
        f"Use HirStmt subclass checks instead.  "
        f"Violations: {violations}"
    )


# ── Guard 2: No input_data access in lowering/ ───────────────

def test_no_input_data_in_lowering():
    """Lowering must not read ``input_data``.

    Lowering receives data through LowerContext, not through the
    raw AST dict.  Any reference to ``input_data`` in lowering/
    indicates a regression to the old AST-driven pattern.
    """
    violations = []
    for pyfile in _get_py_files("lowering"):
        text = pyfile.read_text()
        if "input_data" in text:
            violations.append(pyfile.name)
    assert not violations, (
        f"Lowering must not reference input_data.  "
        f"Use LowerContext fields instead.  "
        f"Violations: {violations}"
    )


# ── Guard 3: No bare ``except: pass`` in passes/ or lowering/ ──

def test_no_bare_except_pass():
    """Bare ``except: pass`` silently swallows all exceptions.

    This pattern masks bugs and violates the diagnostic contract
    (every pass must surface errors through DiagnosticCollector).
    """
    violations = []
    for layer in ("passes", "lowering"):
        for pyfile in _get_py_files(layer):
            text = pyfile.read_text()
            if "except: pass" in text or "except Exception: pass" in text:
                violations.append(f"{layer}/{pyfile.name}")
    assert not violations, (
        f"Bare 'except: pass' silently swallows errors.  "
        f"Use DiagnosticCollector to report failures.  "
        f"Violations: {violations}"
    )


# ── Guard 4: No ``print()`` in passes/ / lowering/ / cpp_ir/ ──

def test_no_print_in_passes():
    """passes/lowering/cpp_ir must route messages through the diagnostic
    system, not print().

    This ensures all diagnostics are captured, counted, and reported
    through the structured diagnostic system.  Exceptions:
    - infrastructure.py (PassPipeline framework logging uses stderr)
    """
    EXEMPT = {"infrastructure.py"}
    violations = []
    for layer in ("passes", "lowering", "cpp_ir"):
        for pyfile in _get_py_files(layer):
            if pyfile.name in EXEMPT:
                continue
            text = pyfile.read_text()
            for lineno, line in enumerate(text.splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("print("):
                    violations.append(f"{layer}/{pyfile.name}:{lineno}: {stripped}")
    assert not violations, (
        f"Passes must use DiagnosticCollector.note()/warning()/error() "
        f"instead of print().  Violations:\n" + "\n".join(violations)
    )


# ── Guard 5: No ``from src.abi.mangle import *`` (use explicit) ──

def test_no_wildcard_import_from_abi():
    """Wildcard imports from ABI modules are forbidden.

    Explicit imports make dependencies clear and prevent accidental
    name collisions that could shadow ``emit_abi_func_name()``.
    """
    violations = []
    pyfiles = _get_py_files("passes") + _get_py_files("lowering")
    for pyfile in pyfiles:
        text = pyfile.read_text()
        if "from src.abi import *" in text or "from src.abi.mangle import *" in text:
            violations.append(pyfile.name)
    assert not violations, (
        f"Wildcard imports from ABI modules are forbidden.  "
        f"Use explicit imports.  Violations: {violations}"
    )


# ── Guard 6: No ``ctx.hir_units = None`` or reassignment in passes ──

def test_no_hir_units_reassignment():
    """Passes must not reassign ``ctx.hir_units``.

    ``hir_units`` is populated by ``FortranASTToHIRPass`` and consumed
    by all subsequent passes.  Reassigning it would silently drop
    already-collected analysis data.
    """
    violations = []
    for pyfile in _get_py_files("passes"):
        if pyfile.name == "ast_to_hir.py":
            continue  # the bridge — creates hir_units
        text = pyfile.read_text()
        if "ctx.hir_units =" in text:
            violations.append(pyfile.name)
    assert not violations, (
        f"Passes must not reassign ctx.hir_units (set by ast_to_hir.py).  "
        f"Violations: {violations}"
    )
