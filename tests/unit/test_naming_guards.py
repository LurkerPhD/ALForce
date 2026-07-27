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

KNOWN_LEGACY files still have manual mangling (P2-1, planned for Phase D).
New files must NOT add more.
"""

import pathlib, re

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"


# Files that are permitted to use direct string concatenation for mangling
_PERMITTED = frozenset({
    "target.py",      # canonical mangler implementation
    "mangle.py",      # re-exports
    "calling.py",     # param_void_ptr_name implementation
    "emitter.py",     # strips trailing _ for F2C_ABI_PROC wrapping
    "infrastructure.py",  # has no mangling (name_suffix config field)
    "pipeline_def.py",    # no mangling
    "decl_resolution.py",  # LEGACY P2-1 (to be cleaned in Phase D)
    "lower_to_cppir.py",   # LEGACY P2-1 (to be cleaned in Phase D)
    "symbol_collector.py", # LEGACY P2-1 (to be cleaned in Phase D)
})


def _check_file_for_mangling(fpath, pattern, desc):
    """Check a source file for raw mangling patterns. Returns list of violations."""
    violations = []
    text = fpath.read_text()
    for lineno, line in enumerate(text.splitlines(), 1):
        if pattern.search(line):
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith('"'):
                continue
            violations.append(f"  {fpath.name}:{lineno}: {stripped}")
    return violations


def test_no_raw_mangling_in_lowering():
    """Lowering must use emit_abi_func_name(), not manual +'_'."""
    pattern = re.compile(r'[\+\}=]\s*["\']_["\']|f["\']([{][^}]+[}])["\']_\s*')
    violations = []
    for pyfile in sorted((SRC / "lowering").glob("*.py")):
        violations.extend(_check_file_for_mangling(pyfile, pattern, "raw mangling"))
    assert not violations, (
        f"lowering/ must use emit_abi_func_name()/safe_ident() instead of "
        f"manual name + '_'.  Violations:\n" + "\n".join(violations)
    )


def test_no_new_raw_mangling_in_passes():
    """New passes must not use name + '_'. Legacy exceptions in KNOWN_LEGACY."""
    pattern = re.compile(r'[\+\}=]\s*["\']_["\']|f["\']([{][^}]+[}])["\']_\s*')
    violations = []
    for pyfile in sorted((SRC / "passes").glob("*.py")):
        if pyfile.name in _PERMITTED:
            continue
        violations.extend(_check_file_for_mangling(pyfile, pattern, "raw mangling"))
    assert not violations, (
        f"New passes must use emit_abi_func_name()/safe_ident().  "
        f"Legacy exceptions in KNOWN_LEGACY.  Violations:\n" + "\n".join(violations)
    )


def test_no_raw_mangling_in_non_permitted_passes():
    """Passes (except known manglers) must not use name + '_' patterns."""
    pattern = re.compile(r'[+=]\s*["\']_["\']|f["\']([{][^}]+[}])["\']_\s*')
    violations = []
    for pyfile in sorted((SRC / "passes").glob("*.py")):
        if pyfile.name in _PERMITTED:
            continue
        violations.extend(_check_file_for_mangling(pyfile, pattern, "raw mangling"))
    assert not violations, (
        f"passes/ must use emit_abi_func_name()/safe_ident()/param_void_ptr_name() "
        f"instead of manual name + '_' concatenation.  Violations:\n" + "\n".join(violations)
    )
