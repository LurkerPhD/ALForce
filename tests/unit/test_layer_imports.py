"""
Test: Layer separation import guards.

DeepF2C enforces a strict three-layer architecture:
  1. passes/   — orchestrates, reads ctx.hir_units, populates ctx.*
  2. lowering/ — translates HIR→CppIR node-by-node
  3. cpp_ir/   — represents C++ semantics, emits to text

Layer rules (enforced by import grep):
  - passes/  must NOT import from lowering/  (circular coupling)
  - lowering/ must NOT import from passes/  (must use LowerContext, not pass internals)
  - cpp_ir/  must NOT import from hir/      (no Fortran knowledge in CppIR)
  - cpp_ir/  must NOT import from passes/   (no pass knowledge in CppIR)
  - steps/   should NOT import from passes/ (step6_transpile is the exception)
"""

import ast, pathlib, sys

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"


def _get_imports(filepath):
    """Parse a Python file and extract all import statements as module names."""
    text = filepath.read_text()
    tree = ast.parse(text)
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue  # relative imports
            imports.add(node.module.split(".")[0] if node.module else "")
    imports.discard("")
    return imports


def test_lowering_never_imports_passes():
    """lowering/ must not import from passes/ — uses LowerContext instead."""
    lowering_dir = SRC / "lowering"
    violations = []
    for fpath in sorted(lowering_dir.glob("*.py")):
        for imp in _get_imports(fpath):
            if imp.startswith("passes") or imp.startswith("src.passes"):
                violations.append(f"{fpath.name} -> {imp}")
    assert not violations, (
        f"lowering/ must not import from passes/.  "
        f"Use LowerContext (from expressions.py) instead.  "
        f"Violations: {violations}"
    )


def test_cppir_never_imports_hir():
    """cpp_ir/ must not import from hir/ — no Fortran knowledge in C++ IR."""
    cppir_dir = SRC / "cpp_ir"
    violations = []
    for fpath in sorted(cppir_dir.glob("*.py")):
        for imp in _get_imports(fpath):
            if imp.startswith("hir") or imp.startswith("src.hir"):
                violations.append(f"{fpath.name} -> {imp}")
    assert not violations, (
        f"cpp_ir/ must not import from hir/.  "
        f"All Fortran semantics must be resolved before reaching CppIR.  "
        f"Violations: {violations}"
    )


def test_cppir_never_imports_passes():
    """cpp_ir/ must not import from passes/ — emitter is stateless."""
    cppir_dir = SRC / "cpp_ir"
    violations = []
    for fpath in sorted(cppir_dir.glob("*.py")):
        for imp in _get_imports(fpath):
            if imp.startswith("passes") or imp.startswith("src.passes"):
                violations.append(f"{fpath.name} -> {imp}")
    assert not violations, (
        f"cpp_ir/ must not import from passes/.  "
        f"Emitter reads data via CppTranslationUnit, not PassContext.  "
        f"Violations: {violations}"
    )


def test_passes_never_imports_lowering():
    """passes/ must not import from lowering/ — circular layer coupling.

    Exception: lower_to_cppir.py (the orchestrator) delegates to lowering/
    modules.  All other passes must not touch lowering directly.
    """
    passes_dir = SRC / "passes"
    violations = []
    for fpath in sorted(passes_dir.glob("*.py")):
        if fpath.name == "lower_to_cppir.py":
            continue  # orchestrator — by-design delegation
        for imp in _get_imports(fpath):
            if imp.startswith("lowering") or imp.startswith("src.lowering"):
                violations.append(f"{fpath.name} -> {imp}")
    assert not violations, (
        f"passes/ (except lower_to_cppir.py) must not import from lowering/.  "
        f"Use ctx fields to pass data between passes.  "
        f"Violations: {violations}"
    )
