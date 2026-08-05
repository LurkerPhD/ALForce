"""
Guard tests: CppIR type semantics must be expressed structurally, never
encoded into type-name text and recovered by substring matching.

Anti-patterns guarded here (all were found and fixed in the codebase
2026-08-05, gap_dsqrtl_collision / cppir_type_judgment work):

  1. ``'&' in s.type.name``             — reference kind recovered from text
  2. ``'common_ref<' in t.name``        — template kind recovered from text
  3. ``'ptr_array' in t.name``          — F90 pointer kind from text
  4. ``CppFundamentalType(f"{n}&")``    — C++ syntax (& /*) embedded in a
     type node's name instead of a structured node (CppReferenceType /
     CppPointerType / CppTemplateType).

Each test fails if the pattern appears anywhere in src/.
"""

import ast
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"

# Template-kind names that must never be recovered by substring matching.
_TEMPLATE_KINDS = ("common_ref", "ptr_array", "scalar_ptr", "hollerith")


def _py_files():
    return sorted(SRC.rglob("*.py"))


def _find(name, node):
    """Yield all ast.Attribute nodes named ``name``."""
    for n in ast.walk(node):
        if isinstance(n, ast.Attribute) and n.attr == name:
            yield n


def test_no_type_name_substring_judgment():
    """No ``'<text>' in <expr>.type.name`` comparisons anywhere in src/.

    A CppIR type's semantic identity must be read from its node class /
    structured fields (e.g. ``isinstance(t, CppReferenceType)``,
    ``t.kind == KIND_COMMON_REF``).  Recovering it from the rendered
    ``name`` string is a proxy judgment that breaks when the text shape
    changes (see AGENTS.md root-cause rule).
    """
    violations = []
    for pyfile in _py_files():
        tree = ast.parse(pyfile.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            for op, right in zip(node.ops, node.comparators):
                if not isinstance(op, ast.In):
                    continue
                if not isinstance(right, ast.Attribute):
                    continue
                # <expr>.type.name
                if (right.attr == "name"
                        and isinstance(right.value, ast.Attribute)
                        and right.value.attr == "type"):
                    violations.append(f"{pyfile}:{node.lineno}")
    assert not violations, (
        "CppIR type semantics must not be judged via '.type.name' "
        "substring matching — use isinstance() on the type node or its "
        "structured fields (CppReferenceType, CppTemplateType.kind, ...). "
        f"Violations: {violations}"
    )


def test_no_template_kind_substring_judgment():
    """No ``'common_ref'/'ptr_array'/'scalar_ptr'/'hollerith' in <name>``
    comparisons anywhere in src/.

    These are runtime template kinds; their semantic identity lives in
    ``CppTemplateType.kind`` (KIND_* constants).  Matching the text is a
    proxy that silently misses newly structured construction sites.
    """
    violations = []
    for pyfile in _py_files():
        tree = ast.parse(pyfile.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            for op, right in zip(node.ops, node.comparators):
                if not isinstance(op, ast.In):
                    continue
                if not isinstance(node.left, ast.Constant):
                    continue
                if not isinstance(node.left.value, str):
                    continue
                if any(k in node.left.value for k in _TEMPLATE_KINDS):
                    violations.append(f"{pyfile}:{node.lineno}")
    assert not violations, (
        "Runtime template kinds must not be matched by substring — use "
        "CppTemplateType.kind (KIND_COMMON_REF / KIND_PTR_ARRAY / "
        f"KIND_SCALAR_PTR). Violations: {violations}"
    )


def test_no_cpp_syntax_in_type_constructor_names():
    """No ``CppFundamentalType(f"...&")`` / ``CppNamedType(name=f"...<...")``.

    C++ syntax (&, *, template args) must not be embedded in a type
    node's ``name`` text: use the structured nodes (CppReferenceType,
    CppPointerType, CppTemplateType) and let the emitter render.
    """
    violations = []
    for pyfile in _py_files():
        tree = ast.parse(pyfile.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if not isinstance(fn, ast.Name):
                continue
            if fn.id not in ("CppFundamentalType", "CppNamedType"):
                continue
            args = node.args
            name_arg = args[0] if args else None
            if name_arg is None:
                # keyword form: CppNamedType(name=...)
                for kw in node.keywords:
                    if kw.arg == "name":
                        name_arg = kw.value
                        break
            if name_arg is None:
                continue
            text = ast.unparse(name_arg)
            if any(ch in text for ch in "&*<"):
                violations.append(f"{pyfile}:{node.lineno} ({text})")
    assert not violations, (
        "C++ syntax must not be embedded in CppFundamentalType/CppNamedType "
        "names — use structured nodes (CppReferenceType, CppPointerType, "
        "CppTemplateType) and let type_to_string render. "
        f"Violations: {violations}"
    )
