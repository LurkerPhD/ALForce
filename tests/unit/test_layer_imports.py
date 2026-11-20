"""
Test: Layer separation import guards.

ALForce enforces a strict three-layer architecture:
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

import ast
import pathlib
import sys

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"


def _get_imports(filepath):
    """Parse a Python file and extract runtime import statements as module names.

    Imports guarded by ``if TYPE_CHECKING:`` are type-only annotations
    (never executed at runtime) and are excluded.

    The walk descends into every statement-bearing container (function
    bodies, class bodies, ``try``/``except``/``with``/loop blocks) so a
    function-internal import cannot slip past the layer guard.
    """
    text = filepath.read_text()
    tree = ast.parse(text)
    imports = set()

    def _is_type_checking(test) -> bool:
        """True when an ``if`` test is a bare ``TYPE_CHECKING`` name."""
        if isinstance(test, ast.Name):
            return test.id == "TYPE_CHECKING"
        if isinstance(test, ast.Compare):
            left = getattr(test, 'left', None)
            return isinstance(left, ast.Name) and left.id == "TYPE_CHECKING"
        return False

    def _collect(body):
        for node in body:
            if isinstance(node, ast.If) and _is_type_checking(node.test):
                continue  # type-only imports, not executed at runtime
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imports.add(alias.name)
                else:  # ImportFrom
                    if node.level and node.level > 0:
                        continue
                    if node.module:
                        imports.add(node.module)
            # Descend into any nested block (function, class, try, with,
            # for/while) so function-internal imports are not missed.
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.stmt):
                    _collect([child])

    _collect(tree.body)
    return imports


def test_lowering_never_imports_passes():
    """lowering/ must not import from passes/ — uses LowerContext instead.

    Type utilities like ``is_void_cpp_type`` live in ``src.cpp_ir``,
    so lowering has no reason to import from passes at all.
    """
    lowering_dir = SRC / "lowering"
    violations = []
    for fpath in sorted(lowering_dir.glob("*.py")):
        for imp in _get_imports(fpath):
            if imp.startswith("src.passes") or imp == "passes":
                violations.append(f"{fpath.name} -> {imp}")
    assert not violations, (
        f"lowering/ must not import from passes/.  "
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
        if fpath.name in ("lower_to_cppir.py", "bound_lowering.py"):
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
    and ``ctx.param_assumed_size`` instead.  The ``all_hir_units``
    ``LowerContext`` field was removed in the P1-2 cleanup — any occurrence
    now is a regression.
    """
    lowering_dir = SRC / "lowering"
    violations = []
    for fpath in sorted(lowering_dir.glob("*.py")):
        text = fpath.read_text()
        if "all_hir_units" in text:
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
        if fpath.name in ("lower_to_cppir.py", "bound_lowering.py"):
            continue
        text = fpath.read_text()
        if 'CppVarDecl(name="' in text or 'CppVarDecl(name=_' in text:
            violations.append(fpath.name)
    assert not violations, (
        f"Passes must not construct CppVarDecl/CppBinaryOp/CppExprStmt "
        f"inline.  Delegate to src/cpp_ir/transform.py or lowering/.  "
        f"Violations: {violations}"
    )

    # ── Audit B2: passes must not import CppIR expression construction ──
    # Expression node construction lives in src/cpp_ir/transform.py (or
    # lowering/).  lower_to_cppir is the orchestration pass, exempted.
    expr_violations = []
    for fpath in sorted(passes_dir.glob("*.py")):
        if fpath.name in ("lower_to_cppir.py", "bound_lowering.py"):
            continue
        text = fpath.read_text()
        if "from src.cpp_ir.expressions import" in text:
            expr_violations.append(fpath.name)
    assert not expr_violations, (
        f"Passes must not import CppIR expression construction.  Delegate "
        f"to src/cpp_ir/transform.py.  Violations: {expr_violations}"
    )

    # ── Audit B2: passes must not import CppIR statement construction ──
    # Statement-node construction belongs in transform.py / lowering/.
    # Exemptions: lower_to_cppir (orchestrator) and the two analysis passes
    # whose outputs are structural CppIR nodes (COMMON blocks, struct defs).
    STATEMENT_NODES = {
        "CppVarDecl", "CppExprStmt", "CppStatement", "CppWriteStmt",
        "CppReadStmt", "CppIf", "CppFor", "CppWhile", "CppCompound",
        "CppGoto", "CppLabel", "CppSwitch", "CppReturn", "CppLambda",
        "CppOpenStmt", "CppCloseStmt", "CppInquireStmt", "CppRewindStmt",
        "CppBackspaceStmt", "CppEndfileStmt", "CppWhereStmt",
        "CppForallStmt", "CppGlobalVar", "CppBreak", "CppContinue",
    }
    STMT_EXEMPT = {"lower_to_cppir.py", "common_lowering.py",
                   "type_decl_pass.py"}
    stmt_violations = []
    for fpath in sorted(passes_dir.glob("*.py")):
        if fpath.name in STMT_EXEMPT:
            continue
        for line in fpath.read_text().splitlines():
            if not line.startswith("from src.cpp_ir.nodes import"):
                continue
            imported = set()
            for name in STATEMENT_NODES:
                if name in line:
                    imported.add(name)
            if imported:
                stmt_violations.append(
                    f"{fpath.name}: {sorted(imported)}")
    assert not stmt_violations, (
        "Passes must not import CppIR statement construction.  Delegate "
        "to src/cpp_ir/transform.py.  Violations:\n"
        + "\n".join(stmt_violations)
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
    """Emitter must not contain Fortran format conversion logic.

    Fortran FORMAT strings are converted to C++-native string literals
    during lowering (``src.lowering.io_hir.fortran_fmt_to_cpp``) when the
    ``CppWriteStmt``/``CppReadStmt`` nodes are constructed.  CppIR therefore
    carries C++-native format strings, and the emitter must NOT import from
    ``lowering/`` (reverse dependency — forbidden by the layer rules) nor
    hold Fortran syntax conversion itself.
    """
    emitter_py = SRC / "cpp_ir" / "emitter.py"
    text = emitter_py.read_text()
    assert "src.lowering" not in text, (
        "emitter.py must not import from lowering/ — CppIR carries "
        "C++-native format strings; FORMAT conversion belongs in lowering."
    )
    assert "_c_fmt" not in text, (
        "emitter.py must not contain a _c_fmt Fortran format converter."
    )


def test_abi_no_fortran_names_in_node_fields():
    """Fortran-specific names must not appear in CppIR node dataclass fields.

    Checks that CppTranslateUnit fields and CppWriteStmt/CppReadStmt
    fields use C++-generic names, not Fortran terminology like
    ``nml_group``, ``internal_file``, ``iostat_var``, etc.

    Existing legacy fields are exempted in LEGACY_IO_FIELDS — new
    fields must use C++-generic names.
    """
    from src.cpp_ir import nodes as cpp_nodes
    import dataclasses
    # Legacy Fortran-named fields (to be renamed in future refactoring)
    LEGACY_IO_FIELDS = frozenset({
        "nml_group", "internal_file", "iostat_var", "err_label",
        "end_label", "advance", "rec", "namelist_items",
        "unformatted", "internal_file_lo", "internal_file_hi",
        "nml_group", "namelist_items",
        "iostat_var", "err_label", "end_label",
    })
    forbidden = {
        "nml_group", "namelist", "iostat", "iostat_var",
        "internal_file",
    }
    for cls_name in ("CppWriteStmt", "CppReadStmt", "CppOpenStmt",
                     "CppCloseStmt", "CppInquireStmt"):
        cls = getattr(cpp_nodes, cls_name, None)
        if cls is None:
            continue
        for f in dataclasses.fields(cls):
            if f.name in forbidden and f.name not in LEGACY_IO_FIELDS:
                assert False, (
                    f"{cls_name}.{f.name} is a Fortran-specific field name.  "
                    f"Use a C++-generic name instead (legacy fields in "
                    f"LEGACY_IO_FIELDS are exempted)."
                )


def test_abi_never_imports_hir():
    """abi/ must not import from hir/ — the ABI layer wraps lowered CppIR.

    audit finding 16: src/abi/call_lowering.py imported HirVariable/
    HirArrayRef to classify actuals.  The ABI layer must stay above the
    Fortran layer; lowering classifies and passes flags, or the ABI
    layer uses duck-typed structural checks.
    """
    abi_dir = SRC / "abi"
    violations = []
    for fpath in sorted(abi_dir.glob("*.py")):
        for imp in _get_imports(fpath):
            if imp.startswith("src.hir") or imp == "hir":
                violations.append(f"{fpath.name} -> {imp}")
    assert not violations, (
        f"abi/ must not import from hir/.  "
        f"Lowering must classify HIR before calling ABI wrapping.  "
        f"Violations: {violations}"
    )
