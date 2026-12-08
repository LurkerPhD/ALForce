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
import functools
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "alforce"

# Template-kind names that must never be recovered by substring matching.
_TEMPLATE_KINDS = ("common_ref", "ptr_array", "scalar_ptr", "hollerith")


@functools.lru_cache(maxsize=1)
def _py_files():
    return tuple(sorted(SRC.rglob("*.py")))


@functools.lru_cache(maxsize=None)
def _parsed(pyfile: pathlib.Path) -> ast.AST:
    return ast.parse(pyfile.read_text())


def _find(name, node):
    """Yield all ast.Attribute nodes named ``name``."""
    for n in ast.walk(node):
        if isinstance(n, ast.Attribute) and n.attr == name:
            yield n


def _is_getattr_name_call(node) -> bool:
    """True if *node* is ``getattr(x, 'name', ...)``."""
    if not isinstance(node, ast.Call):
        return False
    fn = node.func
    if not (isinstance(fn, ast.Name) and fn.id == "getattr"):
        return False
    return bool(node.args and isinstance(node.args[1], ast.Constant)
                and node.args[1].value == "name")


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
        tree = _parsed(pyfile)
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
        tree = _parsed(pyfile)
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


def _literal_text(node) -> str:
    """The LITERAL text a type-name argument produces.

    Only the constant parts count: the question this guard asks is whether
    C++ syntax is embedded in the name's TEXT, and an f-string's ``{...}``
    slots are Python expressions (``f"f2c_c{kind * 2}"`` is arithmetic, not
    a pointer declarator).  Unparsing the whole expression would read that
    ``*`` as C++ syntax.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value for v in node.values
                       if isinstance(v, ast.Constant)
                       and isinstance(v.value, str))
    return ""


def test_no_cpp_syntax_in_type_constructor_names():
    """No ``CppFundamentalType(f"...&")`` / ``CppNamedType(name=f"...<...")``.

    C++ syntax (&, *, template args) must not be embedded in a type
    node's ``name`` text: use the structured nodes (CppReferenceType,
    CppPointerType, CppTemplateType) and let the emitter render.
    """
    violations = []
    for pyfile in _py_files():
        tree = _parsed(pyfile)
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
            text = _literal_text(name_arg)
            if any(ch in text for ch in "&*<"):
                violations.append(f"{pyfile}:{node.lineno} ({text})")
    assert not violations, (
        "C++ syntax must not be embedded in CppFundamentalType/CppNamedType "
        "names — use structured nodes (CppReferenceType, CppPointerType, "
        "CppTemplateType) and let type_to_string render. "
        f"Violations: {violations}"
    )


def test_no_getattr_name_judgment():
    """No getattr(x, 'name', ...) membership judgments in src/.

    The audit found this variant of the type-name substring anti-pattern
    (e.g. ``'arr' not in getattr(_cpp_t, 'name', '')`` and
    ``getattr(_cpp_t, 'name', '') not in ('', 'void')``): like
    ``.type.name``, judging a type by its name text is a proxy that breaks
    when the text shape changes.  Catches both ``in`` and ``not in``, on
    either side of the comparison.
    """
    violations = []
    for pyfile in _py_files():
        tree = _parsed(pyfile)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            for op in node.ops:
                if not isinstance(op, (ast.In, ast.NotIn)):
                    continue
                if _is_getattr_name_call(node.left) or \
                        any(_is_getattr_name_call(c) for c in node.comparators):
                    violations.append(f"{pyfile}:{node.lineno}")
    assert not violations, (
        "CppIR type semantics must not be judged via getattr(x, 'name') "
        "substring matching — use isinstance() on the type node. "
        f"Violations: {violations}"
    )


def test_no_type_name_equality_judgment():
    """No ``<...>.cpp_type.name == '...'`` / ``.type.name == '...'`` in
    passes/ or lowering/.

    Equality against a rendered C++ type name is the same proxy as
    substring matching.  Type identity belongs in the type layer as a
    structural predicate (e.g. ``is_char_cpp_type`` / ``is_i8_cpp_type``);
    passes and lowering must call those, not compare name text.
    """
    violations = []
    for pyfile in _py_files():
        if pyfile.parts[-2] not in ("passes", "lowering"):
            continue
        tree = _parsed(pyfile)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            if not any(isinstance(op, ast.Eq) for op in node.ops):
                continue
            left = node.left
            if not isinstance(left, ast.Attribute) or left.attr != "name":
                continue
            # attribute chain must pass through .type / .cpp_type
            chain = []
            cur = left
            while isinstance(cur, ast.Attribute):
                chain.append(cur.attr)
                cur = cur.value
            if "type" not in chain and "cpp_type" not in chain:
                continue
            violations.append(f"{pyfile}:{node.lineno} ({ast.unparse(left)})")
    assert not violations, (
        "Type identity must not be judged by comparing rendered type-name "
        "text — use the type layer's structural predicates "
        "(is_char_cpp_type / is_i8_cpp_type / isinstance). "
        f"Violations: {violations}"
    )


def test_no_classname_string_judgment():
    """No ``type(x).__name__ == '...'`` class-name comparisons in src/.

    Comparing a node's class by its ``__name__`` string is the same proxy
    as text-matching a type name: use isinstance() (a renamed/moved class
    silently breaks the comparison).
    """
    violations = []
    for pyfile in _py_files():
        tree = _parsed(pyfile)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            for left, op in zip([node.left], node.ops):
                if not isinstance(op, ast.Eq):
                    continue
                if not (isinstance(left, ast.Attribute)
                        and left.attr == "__name__"):
                    continue
                violations.append(f"{pyfile}:{node.lineno}")
    assert not violations, (
        "Node classes must not be identified by type(x).__name__ string "
        "comparison — use isinstance(). "
        f"Violations: {violations}"
    )


def test_no_type_name_string_eq():
    """No ``x.kind.name == '...'`` / rendered-type-string equality judgments.

    Comparing an enum's ``.name`` (e.g. ``child_hu.kind.name == 'FUNCTION'``)
    or a rendered type string to a literal to decide semantics is a proxy —
    use the enum member / is_void_cpp_type() / isinstance() instead.
    ``CppFundamentalType.name == 'char'`` is EXEMPT: for a fundamental type
    the ``name`` field IS the semantic identity (there is no richer node to
    consult), unlike a rendered string or an enum name.
    """
    violations = []
    for pyfile in _py_files():
        tree = _parsed(pyfile)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            for op, right in zip(node.ops, node.comparators):
                if not isinstance(op, ast.Eq):
                    continue
                if not (isinstance(right, ast.Constant)
                        and isinstance(right.value, str)):
                    continue
                left = node.left
                if isinstance(left, ast.Attribute) and left.attr == "name" \
                        and isinstance(left.value, ast.Attribute) \
                        and left.value.attr == "kind":
                    violations.append(f"{pyfile}:{node.lineno} (.kind.name == text)")
    assert not violations, (
        "Enum identity must not be decided by .kind.name string equality — "
        "compare the enum member directly. "
        f"Violations: {violations}"
    )
