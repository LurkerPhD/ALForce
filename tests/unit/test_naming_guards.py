"""
Test: ABI naming convention guards.

All Fortran→C++ ABI name mangling must go through:
  - ``AbiTarget.mangle()`` (via ``emit_abi_func_name()``)
  - ``param_void_ptr_name()``
  - ``safe_ident()`` (from ``src.abi.mangle``)

Direct string concatenation like ``name + "_"``, ``f"{name}_"``,
``f"_p_{name}"`` in pass/lowering/emitter code bypasses the canonical
manglers and will produce wrong symbols if ``name_suffix`` is ever
changed from ``"_"``.
"""

import ast
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "alforce"

# Files that implement the canonical manglers — permitted to use + "_"
_PERMITTED = frozenset({
    "target.py", "mangle.py", "calling.py",
    "emitter.py", "infrastructure.py", "pipeline_def.py",
    "decl_resolution.py",  # intrinsic name collision suffix
})


def _check_mangling_ast(filepath):
    """Use Python AST to find ``name + "_"`` or ``f"{name}_"`` patterns.

    Returns list of (lineno, line_text) violations.
    """
    text = filepath.read_text()
    tree = ast.parse(text, filename=str(filepath))
    violations = []
    for node in ast.walk(tree):
        # BinOp: name + "_"
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            if isinstance(node.right, ast.Constant) and node.right.value == "_":
                violations.append((node.lineno, ast.unparse(node)))
        # JoinedStr: f"{name}_"
        if isinstance(node, ast.JoinedStr):
            rendered = ast.unparse(node)
            if rendered.endswith('_")') or rendered.endswith('_"'):
                violations.append((node.lineno, rendered))
    return violations


def test_no_raw_mangling_in_lowering():
    """Lowering must use emit_abi_func_name(), not manual +'_'."""
    violations = []
    for pyfile in sorted((SRC / "lowering").glob("*.py")):
        for lineno, line in _check_mangling_ast(pyfile):
            violations.append(f"  {pyfile.name}:{lineno}: {line}")
    assert not violations, (
        "lowering/ must use emit_abi_func_name()/safe_ident().  "
        "Violations:\n" + "\n".join(violations)
    )


def test_no_new_raw_mangling_in_passes():
    """New passes must not use name + '_'. Legacy passes exempted in _PERMITTED."""
    violations = []
    for pyfile in sorted((SRC / "passes").glob("*.py")):
        if pyfile.name in _PERMITTED:
            continue
        for lineno, line in _check_mangling_ast(pyfile):
            violations.append(f"  {pyfile.name}:{lineno}: {line}")
    assert not violations, (
        "New passes must use emit_abi_func_name()/safe_ident().  "
        "Violations:\n" + "\n".join(violations)
    )


def test_no_raw_mangling_in_non_permitted_passes():
    """Passes (except known manglers) must not use name + '_' patterns."""
    violations = []
    for pyfile in sorted((SRC / "passes").glob("*.py")):
        if pyfile.name in _PERMITTED:
            continue
        for lineno, line in _check_mangling_ast(pyfile):
            violations.append(f"  {pyfile.name}:{lineno}: {line}")
    assert not violations, (
        "passes/ must use emit_abi_func_name()/safe_ident()/param_void_ptr_name() "
        "instead of manual name + '_' concatenation.  Violations:\n" + "\n".join(violations)
    )
