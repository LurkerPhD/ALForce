"""
Architectural guard tests — catch common anti-patterns and regressions.

Each test is a grep/ast-based assertion that fails if a forbidden
pattern appears in the codebase.
"""

import ast
import pathlib
import re

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "alforce"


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

    Detected via the AST, not by substring match: the literals
    ``"except: pass"`` / ``"except Exception: pass"`` only match when the body
    sits on the SAME line, so the equally silent

        except Exception:
            pass

    and a type-qualified variant (``except (ValueError, TypeError): pass``)
    both slipped through (audit round 19 finding 19-12).
    """
    import ast

    def _swallows_only_pass(handler: ast.ExceptHandler) -> bool:
        if len(handler.body) != 1 or not isinstance(handler.body[0], ast.Pass):
            return False
        exc = handler.type
        # A bare ``except:`` — except_type is None.
        if exc is None:
            return True
        # ``except Exception:`` / ``except (ValueError, TypeError):`` etc. —
        # any single-Name or tuple-of-Names handler whose body is just pass.
        return isinstance(exc, (ast.Name, ast.Tuple))

    violations = []
    for layer in ("passes", "lowering"):
        for pyfile in _get_py_files(layer):
            tree = ast.parse(pyfile.read_text(), filename=str(pyfile))
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) \
                        and _swallows_only_pass(node):
                    violations.append(f"{layer}/{pyfile.name}:{node.lineno}")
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
        "Passes must use DiagnosticCollector.note()/warning()/error() "
        "instead of print().  Violations:\n" + "\n".join(violations)
    )


# ── Guard 5: No ``from alforce.abi.mangle import *`` (use explicit) ──

def test_no_wildcard_import_from_abi():
    """Wildcard imports from ABI modules are forbidden.

    Explicit imports make dependencies clear and prevent accidental
    name collisions that could shadow ``emit_abi_func_name()``.
    """
    violations = []
    pyfiles = _get_py_files("passes") + _get_py_files("lowering")
    for pyfile in pyfiles:
        text = pyfile.read_text()
        if "from alforce.abi import *" in text or "from alforce.abi.mangle import *" in text:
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


# ── Guard 7: No hardcoded name/path/file/stem equality branches ──

def test_no_hardcoded_name_branches():
    """Ironclad 1 — no ``if <name|path|file|stem> == 'literal'`` branches.

    Branching on a specific identifier/file/path is a per-variant special
    case that hard-codes Fortran-program knowledge into the transpiler.
    The semantic authorities (intrinsics.py / type_mapping.py tables) and
    the lexer/parser keyword matching live outside passes/ + lowering/ +
    cpp_ir/, so scoping this guard to those three layers has no false
    positives: any hit there is a proxy fix.
    """
    violations = []
    for layer in ("passes", "lowering", "cpp_ir"):
        for pyfile in _get_py_files(layer):
            text = pyfile.read_text()
            for lineno, line in enumerate(text.splitlines(), 1):
                if re.search(r"if\s+.*\b(name|path|file|stem)\b\s*==\s*['\"]", line):
                    violations.append(f"{layer}/{pyfile.name}:{lineno}: {line.strip()}")
    assert not violations, (
        "No hardcoded name/path/file/stem equality branches in "
        "passes/lowering/cpp_ir (铁律 1).  Violations:\n"
        + "\n".join(violations)
    )


# ── Guard 8: No manual ``name + "_"`` mangling ──

def test_no_manual_name_mangling():
    """Ironclad 3 — no ``name + "_"`` / ``f"{name}_"`` identifier assembly.

    Every Fortran→C++ name mapping must route through
    ``AbiTarget.safe_ident()`` / the ABI mangling authority (abi/target.py),
    which owns the C++-keyword/collision escaping.  Hand-assembling the
    trailing underscore in passes/lowering/cpp_ir bypasses that authority.
    """
    violations = []
    for layer in ("passes", "lowering", "cpp_ir"):
        for pyfile in _get_py_files(layer):
            text = pyfile.read_text()
            for lineno, line in enumerate(text.splitlines(), 1):
                if re.search(r"\bname\s*\+\s*[\"']_", line) or re.search(r"f\"\{name\}_", line):
                    violations.append(f"{layer}/{pyfile.name}:{lineno}: {line.strip()}")
    assert not violations, (
        "No manual name mangling (name + \"_\") outside the ABI authority "
        "(铁律 3).  Violations:\n" + "\n".join(violations)
    )


# ── Guard 9: No regex over rendered C++ text ──

def test_no_regex_on_render():
    """Ironclad 6 — no ``.render()`` output fed to a regex.

    Judging CppIR semantics by pattern-matching the rendered C++ text is a
    second, weaker source of truth that drifts from the typed node tree.
    Structure checks must use isinstance / typed fields on the CppIR nodes.
    """
    violations = []
    for layer in ("passes", "lowering", "cpp_ir"):
        for pyfile in _get_py_files(layer):
            text = pyfile.read_text()
            for lineno, line in enumerate(text.splitlines(), 1):
                if re.search(r"\.render\(\).*re\.(match|search|findall|sub)", line):
                    violations.append(f"{layer}/{pyfile.name}:{lineno}: {line.strip()}")
    assert not violations, (
        "No regex over .render() output (铁律 6).  "
        "Use isinstance / typed node fields.  Violations:\n"
        + "\n".join(violations)
    )


# ── Guard 10: No hardcoded ``f2c::`` runtime strings in lowering ──

def test_no_hardcoded_f2c_runtime_strings():
    """Ironclad 2 — no ``"f2c::..."`` string literals in lowering.

    Runtime name/type spelling must come from the authorities
    (src/intrinsics.py function table, src/type_mapping.py /
    src/abi/names.py type-name helpers), never from hand-written ``f2c::``
    strings.  A slice range is
    a runtime ``f2c::range{lo, hi}`` *value* — lowering must build the
    structured CppSliceRange and let the emitter spell it via
    abi.names.range_type_name().
    """
    violations = []
    for layer in ("passes", "lowering", "cpp_ir"):
        for pyfile in _get_py_files(layer):
            text = pyfile.read_text()
            for lineno, line in enumerate(text.splitlines(), 1):
                if '"f2c::' in line and not line.strip().startswith("#"):
                    violations.append(f"{layer}/{pyfile.name}:{lineno}: {line.strip()}")
    assert not violations, (
        "No hardcoded \"f2c::\" runtime strings in passes/lowering/cpp_ir "
        "(铁律 2) — route through intrinsics.py / type_mapping.py / abi/names.py.  "
        "Violations:\n" + "\n".join(violations)
    )


# ── Guard 11: Intrinsic special-cases key on the Fortran name ──

def test_no_intrinsic_table_value_keying():
    """Ironclad 6c — no ``c_name == "..."`` / ``c_name.startswith("...")``.

    Intrinsic special-cases must key on the Fortran intrinsic identity
    (``expr.name.upper()``), never on the C++ runtime value resolved from
    ``FORTRAN_INTRINSIC_TO_C``.  A table value can be renamed (proof:
    ``"LEN": "strlen"`` → ``"f2c::len"``) and the branch silently dies.
    """
    violations = []
    for layer in ("passes", "lowering", "cpp_ir"):
        for pyfile in _get_py_files(layer):
            text = pyfile.read_text()
            for lineno, line in enumerate(text.splitlines(), 1):
                if re.search(r'c_name\s*==\s*"|c_name\.startswith\("', line):
                    violations.append(f"{layer}/{pyfile.name}:{lineno}: {line.strip()}")
    assert not violations, (
        "Intrinsic special-cases must key on the Fortran name, not the "
        "resolved table value (铁律 6c).  Violations:\n"
        + "\n".join(violations)
    )


# ── Guard 12: No .render() output comparison (extended 铁律 6) ──

def test_no_render_output_comparison():
    """Ironclad 6 — no ``.render()`` output in equality/inclusion tests.

    AST-based guard covering the full anti-pattern class, including the two
    shapes that recurred across audit rounds 1-3 and that the original
    per-line regex could not catch:
      1. direct: ``X.render() == "1"`` / ``X.render() != "1"`` /
         ``X.render() in ("", "{0}")``  (``!=`` and ``in`` were regex gaps)
      2. indirect: ``s = X.render()`` on one line, then ``s != "1"`` /
         ``s == "..."`` later (the local-variable indirection).
    The semantic rule: a rendered-text result must never drive a
    string-literal comparison — that is a second source of truth.  Use
    structured predicates (``is_one_literal``, ``is_zero_init``, ...) on the
    live IR node instead.
    """
    violations = []
    for layer in ("passes", "lowering", "cpp_ir"):
        for pyfile in _get_py_files(layer):
            tree = ast.parse(pyfile.read_text())
            # Sweep each function body (and the module top level) in its own
            # scope, so a render-result local in one function is not confused
            # with an unrelated same-named parameter elsewhere (铁律 6:
            # scope-blind name matching caused false positives on e.g.
            # emitter's `fmt` param vs `fmt = expr.render()` in another fn).
            for scope_body in _module_scope_bodies(tree):
                render_locals = _render_result_locals(scope_body)
                scope_mod = ast.Module(body=scope_body, type_ignores=[])
                for node in ast.walk(scope_mod):
                    _check_render_compare(node, render_locals,
                                          violations, pyfile, layer)
    assert not violations, (
        "No .render() output comparison (铁律 6) — use structured "
        "predicates.  Violations:\n" + "\n".join(violations)
    )


def _is_render_call(node) -> bool:
    """True for a ``<expr>.render(...)`` call expression."""
    return (isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "render")


def _is_string_const(node) -> bool:
    """True for a string literal constant."""
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _all_string_consts(nodes) -> bool:
    """True when every element is a string constant (tuple/list/elts)."""
    if not nodes:
        return False
    for n in nodes:
        if isinstance(n, (ast.Tuple, ast.List)):
            if not all(_is_string_const(e) for e in n.elts):
                return False
        elif not _is_string_const(n):
            return False
    return True


def _flag(violations, pyfile, layer, node) -> None:
    src = ast.get_source_segment(pyfile.read_text(), node) or "<expr>"
    violations.append(f"{layer}/{pyfile.name}:{node.lineno}: {src}")


def _module_scope_bodies(tree) -> list:
    """Yield independent scopes to sweep for the render-comparison pattern.

    Each module-level FunctionDef is its own scope, plus a synthetic
    top-level scope holding only the module statements that are NOT inside a
    function (so a ``fmt = expr.render()`` inside one function never marks an
    unrelated ``fmt`` parameter elsewhere as a render result).
    """
    fn_bodies = [n.body for n in tree.body
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    top_stmt = [n for n in tree.body
                if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    return fn_bodies + ([top_stmt] if top_stmt else [])


def _render_result_locals(body) -> set:
    """Names in *body* whose value derives from a ``.render()`` call.

    Covers the direct form (``s = X.render()``) and the ternary guard the
    slice/step sites use (``s = X.render() if X else "1"``), where the value
    branch is a render call.
    """
    render_locals = set()
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) \
                        and _value_from_render(node.value):
                    render_locals.add(tgt.id)
        elif isinstance(node, ast.AnnAssign) \
                and isinstance(node.target, ast.Name) \
                and node.value is not None \
                and _value_from_render(node.value):
            render_locals.add(node.target.id)
    return render_locals


def _value_from_render(expr) -> bool:
    """True when *expr*'s value is (or is guarded by) a ``.render()`` call.

    Matches a direct ``X.render()`` and the ``X.render() if C else D`` /
    ``D if C else X.render()`` ternary shapes (the value branch is a render
    call).  A render buried in an arithmetic/argument sub-expression is not
    the value and is not flagged (avoids noise on legitimate composition).
    """
    if _is_render_call(expr):
        return True
    if isinstance(expr, ast.IfExp):
        return _value_from_render(expr.body) or _value_from_render(expr.orelse)
    return False


def _check_render_compare(node, render_locals, violations, pyfile, layer):
    """Flag a Compare node whose subject is a render result vs a string const."""
    if not isinstance(node, ast.Compare):
        return
    left = node.left
    is_render_subject = (_is_render_call(left)
                         or (isinstance(left, ast.Name)
                             and left.id in render_locals))
    if not is_render_subject:
        return
    if any(isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops) \
            and _is_string_const(node.comparators[0]):
        _flag(violations, pyfile, layer, node)
    elif any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops) \
            and _all_string_consts(node.comparators):
        _flag(violations, pyfile, layer, node)


# ── Guard 12b: No bare ``f2c_`` runtime type-name strings in lowering ──

def test_no_bare_f2c_type_name_strings():
    """Ironclad 2-extension — no ``"f2c_..."`` string literals in
    passes/lowering except in type-vocabulary membership sets.

    Construction / return / fallback of runtime type names must route
    through the ABI constants (F2C_*_CTOR) and type_mapping helpers
    (int_type_name / complex_ctor_name / f2c_len_type_name), and the
    resolved-default names in src/abi/names.py (default_real_type_name, ...).
    Exceptions — legitimately keyed on the ABI type vocabulary:
      - membership tuples ``name in ("f2c_r4", "f2c_r8", ...)``
      - reverse maps ``"f2c_i4": "INTEGER"``
      - prefix predicates ``name.startswith("f2c_i")``
    """
    violations = []
    for layer in ("passes", "lowering", "cpp_ir"):
        for pyfile in _get_py_files(layer):
            text = pyfile.read_text()
            for lineno, line in enumerate(text.splitlines(), 1):
                if '"f2c_' not in line and 'f2c_i{' not in line:
                    continue
                stripped = line.strip()
                if stripped.startswith("#") or stripped.startswith('"""'):
                    continue
                # type-identity predicate (t.name == "f2c_i8") — vocab check
                if re.search(r'(\.name\s*==\s*"f2c_)|(==\s*"f2c_i8"|==\s*"f2c_i4")', line):
                    continue
                # allow vocab membership / reverse-map / prefix predicate
                if re.search(r'\b(in\s*\(|":\s*")|startswith\("f2c_', line):
                    continue
                # allow tuple-element-only lines (type-vocabulary lists)
                if re.match(r'^("f2c_[a-z0-9]+",?\s*)+$', stripped) \
                        or re.match(r'^(complex_ctor_name\((True|False)\),\s*)+'
                                    r'("f2c_[a-z0-9]+",?\s*)+$', stripped):
                    continue
                # generated identifiers (f2c_continue_/f2c_retbuf_/...) are
                # gated by 铁律 6d helpers, not type-name strings
                if re.search(r'f2c_(continue|retbuf|equiv|len|exit)_', line):
                    continue
                # an f2c_ string inside a trailing comment is an example, not code
                if '#' in line and '"f2c_' in line.split('#', 1)[1]:
                    continue
                violations.append(f"{layer}/{pyfile.name}:{lineno}: {stripped}")
    assert not violations, (
        "No bare \"f2c_\" runtime type-name strings (铁律 2) — use "
        "F2C_*_CTOR / type_mapping helpers.  Violations:\n"
        + "\n".join(violations)
    )


# ── Guard 13: No ABI-convention prefix matching ──

def test_no_abi_convention_prefix_matching():
    """Ironclad 6d — no ``.startswith("_f2c_*")`` name-convention matching.

    ``_f2c_len_``/``_f2c_equiv_``/``_f2c_retbuf_`` spellings are owned by
    their generating modules (abi/calling.py, equiv_hir.py, expr_hir.py).
    Consumers must call the exposed helpers (is_hidden_len_param /
    is_equiv_buffer_name / is_retbuf_name), not re-encode the prefix.
    """
    # The owners' own helper bodies are the single place the prefix lives.
    # Matched by content so line shifts don't break the guard.
    ALLOWED_BODY = {
        "return name.startswith(\"_f2c_equiv_\")",   # equiv_hir.is_equiv_buffer_name
        "return name.startswith(\"_f2c_retbuf_\")",  # expr_hir.is_retbuf_name
        "return bool(getattr(p, \"name\", \"\").startswith(\"_f2c_len_\"))",
    }
    violations = []
    for layer in ("passes", "lowering", "cpp_ir"):
        for pyfile in _get_py_files(layer):
            text = pyfile.read_text()
            for lineno, line in enumerate(text.splitlines(), 1):
                if '.startswith("_f2c_' in line and line.strip() not in ALLOWED_BODY:
                    violations.append(f"{layer}/{pyfile.name}:{lineno}: {line.strip()}")
    assert not violations, (
        "No ABI-convention prefix matching (铁律 6d) — use the naming "
        "owner's helper.  Violations:\n" + "\n".join(violations)
    )


def test_bound_syntax_kinds_is_exhaustive():
    """``BOUND_SYNTAX_KINDS`` must cover every ``BoundSyntax`` variant and ``SourceNodeKind``."""
    import typing

    from alforce.hir.bound_program import BOUND_SYNTAX_KINDS, BoundSyntax
    from alforce.hir.source_model import SourceNodeKind

    syntax_variants = set(typing.get_args(BoundSyntax))
    listed = set(BOUND_SYNTAX_KINDS)
    assert syntax_variants == listed, (
        "BOUND_SYNTAX_KINDS drifted from BoundSyntax union variants:\n"
        f"  missing: {sorted(c.__name__ for c in syntax_variants - listed)}\n"
        f"  extra: {sorted(c.__name__ for c in listed - syntax_variants)}"
    )
    assert set(BOUND_SYNTAX_KINDS.values()) == set(SourceNodeKind)


def test_legacy_modules_are_removed_from_src():
    """Every module banned in ``_FORBIDDEN_LEGACY_MODULE_PREFIXES`` must stay deleted."""
    from alforce.passes.bound_validation import _FORBIDDEN_LEGACY_MODULE_PREFIXES

    root = SRC.parent
    lingering = [
        mod
        for mod in _FORBIDDEN_LEGACY_MODULE_PREFIXES
        if (root / (mod.replace(".", "/") + ".py")).exists()
    ]
    assert not lingering, f"Deleted legacy modules reappeared in src/: {lingering}"


def test_no_broad_except_return_none():
    """Broad ``except: return None`` / ``except Exception: return None`` swallows bugs."""
    violations = []
    for pyfile in sorted(SRC.rglob("*.py")):
        tree = ast.parse(pyfile.read_text(encoding="utf-8"), filename=str(pyfile))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            is_broad = node.type is None or (
                isinstance(node.type, ast.Name)
                and node.type.id in ("Exception", "BaseException")
            )
            if is_broad and len(node.body) == 1 and isinstance(node.body[0], ast.Return):
                val = node.body[0].value
                if val is None or (isinstance(val, ast.Constant) and val.value is None):
                    rel = pyfile.relative_to(SRC).as_posix()
                    violations.append(f"{rel}:{node.lineno}")
    assert not violations, (
        "Broad 'except [Exception]: return None' silently swallows failures.  "
        "Catch a specific exception or surface a diagnostic.  Violations:\n"
        + "\n".join(violations)
    )


def test_emitter_no_global_mutable_state():
    """The CppIR emitter must stay stateless (no ``global`` mutations)."""
    emitter_py = SRC / "cpp_ir" / "emitter.py"
    tree = ast.parse(emitter_py.read_text(encoding="utf-8"), filename=str(emitter_py))
    globals_found = [
        f"emitter.py:{node.lineno}: global {', '.join(node.names)}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Global)
    ]
    assert not globals_found, (
        "src/alforce/cpp_ir/emitter.py must remain stateless (no global statements).  "
        "Violations:\n" + "\n".join(globals_found)
    )


def test_no_debugger_calls_in_src():
    """No debugger breakpoints or pdb imports left in src/alforce/."""
    violations = []
    for pyfile in sorted(SRC.rglob("*.py")):
        tree = ast.parse(pyfile.read_text(encoding="utf-8"), filename=str(pyfile))
        rel = pyfile.relative_to(SRC).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id == "breakpoint":
                    violations.append(f"{rel}:{node.lineno}: breakpoint()")
                elif isinstance(node.func, ast.Attribute) and node.func.attr == "set_trace":
                    violations.append(f"{rel}:{node.lineno}: .set_trace()")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in ("pdb", "ipdb"):
                        violations.append(f"{rel}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module in ("pdb", "ipdb"):
                violations.append(f"{rel}:{node.lineno}: from {node.module} import ...")
    assert not violations, (
        "Debugger statements must not be committed under src/alforce/.  "
        "Violations:\n" + "\n".join(violations)
    )


def test_no_cjk_in_src_and_runtime():
    """Python and C++ source/comments under src/alforce/ must be in English."""
    cjk_re = re.compile(r"[\u4e00-\u9fff]")
    violations = []
    for pattern in ("**/*.py", "runtime/**/*.h"):
        for path in sorted(SRC.glob(pattern)):
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if cjk_re.search(line):
                    rel = path.relative_to(SRC).as_posix()
                    violations.append(f"{rel}:{lineno}")
                    break
    assert not violations, (
        "Comments and code under src/alforce/ must be English-only.  "
        "Violations:\n" + "\n".join(violations)
    )
