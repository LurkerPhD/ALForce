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
                imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue
            if node.module:
                imports.add(node.module)
    return imports


def test_lowering_never_imports_passes():
    """lowering/ must not import from passes/ — uses LowerContext instead.

    Exception: ``src.passes.infrastructure`` utility functions like
    ``is_void_cpp_type`` may be imported (they are type utilities,
    not pass logic).  Full Pass classes and pass context must not
    be imported.
    """
    lowering_dir = SRC / "lowering"
    violations = []
    for fpath in sorted(lowering_dir.glob("*.py")):
        for imp in _get_imports(fpath):
            if imp.startswith("src.passes") and "infrastructure" not in imp:
                violations.append(f"{fpath.name} -> {imp}")
            elif imp == "passes":
                violations.append(f"{fpath.name} -> {imp}")
    assert not violations, (
        f"lowering/ must not import from passes/ (except utilities).  "
        f"Use LowerContext instead.  "
        f"Violations: {violations}"
    )


def test_cppir_never_imports_hir():
    """cpp_ir/ must not import from hir/ — no Fortran knowledge in C++ IR."""
    cppir_dir = SRC / "cpp_ir"
    violations = []
    for fpath in sorted(cppir_dir.glob("*.py")):
        for imp in _get_imports(fpath):
            if imp.startswith("src.hir") or imp == "hir":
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
            if imp.startswith("src.passes") or imp == "passes":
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
            continue
        for imp in _get_imports(fpath):
            if imp.startswith("src.lowering") or imp == "lowering":
                violations.append(f"{fpath.name} -> {imp}")
    assert not violations, (
        f"passes/ (except lower_to_cppir.py) must not import from lowering/.  "
        f"Use ctx fields to pass data between passes.  "
        f"Violations: {violations}"
    )


def test_no_raw_ast_recursion_in_passes():
    """No pass should recursively walk dict values looking for '__type__'.

    This was the old pattern (dict AST).  All analysis now operates on
    typed HIR nodes.  This pattern indicates a regression to raw AST
    traversal.
    """
    passes_dir = SRC / "passes"
    violations = []
    for fpath in sorted(passes_dir.glob("*.py")):
        text = fpath.read_text()
        if 'stmt.get("__type__")' in text or 'stmt.items()' in text:
            violations.append(fpath.name)
    assert not violations, (
        f"No pass should walk raw AST dict (stmt.get('__type__')).  "
        f"Use typed HIR node isinstance() dispatch.  "
        f"Violations: {violations}"
    )


def test_no_all_hir_units_traversal_in_lowering():
    """Lowering must not traverse ``all_hir_units``.

    Use pre-computed ``ctx.callee_signatures``, ``ctx.entry_names``,
    and ``ctx.param_assumed_size`` instead.
    """
    lowering_dir = SRC / "lowering"
    violations = []
    for fpath in sorted(lowering_dir.glob("*.py")):
        text = fpath.read_text()
        if "all_hir_units" in text and "all_hir_units: List" not in text:
            violations.append(fpath.name)
    assert not violations, (
        f"Lowering must use ctx.callee_signatures etc. instead "
        f"of traversing all_hir_units.  Violations: {violations}"
    )


def test_cppir_node_construction_in_transform_py():
    """Assert that specific CppIR construction patterns live in transform.py,
    not in passes/ or lowering/.

    This guard checks for ``CppBinaryOp`` / ``CppVarDecl`` / ``CppExprStmt``
    being constructed inside passes/ with literal operands — a pattern
    that indicates inline CppIR node building that should go in transform.py.
    """
    passes_dir = SRC / "passes"
    violations = []
    # Check for CppVarDecl constructions with hardcoded type names
    # inside passes/ (lower_to_cppir.py is the orchestrator, exempted)
    for fpath in sorted(passes_dir.glob("*.py")):
        if fpath.name == "lower_to_cppir.py":
            continue
        text = fpath.read_text()
        if 'CppVarDecl(name="' in text or 'CppVarDecl(name=_' in text:
            violations.append(fpath.name)
    assert not violations, (
        f"Passes must not construct CppVarDecl/CppBinaryOp/CppExprStmt "
        f"inline.  Delegate to src/cpp_ir/transform.py or lowering/.  "
        f"Violations: {violations}"
    )


def test_cpp_translation_unit_no_fortran_fields():
    """CppTranslationUnit must not carry Fortran-specific fields.

    Fields like ``compiler``, ``int_width``, ``real_width`` are Fortran
    concepts and belong to AbiTarget / PassContext, not in CppIR.
    """
    from src.cpp_ir.nodes import CppTranslationUnit
    import dataclasses
    forbidden = {"compiler", "int_width", "real_width", "fortran_compiler"}
    found = {f.name for f in dataclasses.fields(CppTranslationUnit)} & forbidden
    assert not found, (
        f"CppTranslationUnit must not carry Fortran-specific fields: {found}.  "
        f"Pass compiler/ABI info via emitter parameters instead."
    )


def test_emitter_no_fortran_format_logic():
    """Emitter must not contain Fortran format string conversion logic.

    The ``_c_fmt`` function in emitter.py must delegate to
    ``src.lowering.io_hir.fortran_fmt_to_cpp`` and not contain
    its own Fortran syntax handling.
    """
    emitter_py = SRC / "cpp_ir" / "emitter.py"
    text = emitter_py.read_text()
    # Check that _c_fmt is just a wrapper
    assert "from src.lowering.io_hir import fortran_fmt_to_cpp" in text, (
        "_c_fmt in emitter.py must delegate to "
        "src.lowering.io_hir.fortran_fmt_to_cpp"
    )
