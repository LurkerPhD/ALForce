"""Guard: a function must not use a width name it does not have in scope.

`int_width` / `real_width` are read from the pass context.  Moving a call site
onto an explicit width is easy to half-do — write `default_int_type_name(
int_width)` in a function whose parameter is `ctx` — and the result is a
NoneError at CONVERT time, which reads as an unrelated tool failure.  This
session hit that three times (`_nest_slice_loops`, `_lower_nonstring_
substring_assign`, `_wrap_char_star_lvalue`).

The check walks every function and asks: does it (or an enclosing function,
which is where a closure would find it) bind `int_width` / `real_width` —
as a parameter, a local, or an argument of its own name?  If not, it may not
load them.
"""

import ast
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"
WIDTHS = ("int_width", "real_width")


def _bound(fn: ast.AST) -> set:
    names = set()
    for a in list(fn.args.args) + list(fn.args.kwonlyargs):
        names.add(a.arg)
    if fn.args.vararg:
        names.add(fn.args.vararg.arg)
    if fn.args.kwarg:
        names.add(fn.args.kwarg.arg)
    for n in ast.walk(fn):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            names.add(n.id)
        elif isinstance(n, ast.arg):
            names.add(n.arg)
        # `ctx.int_width` is a Load of `ctx`, not of `int_width`; an
        # attribute in a signature default or annotation is out of scope.
    return names


def _walk(fn, outer_bound, violations, path):
    bound = outer_bound | _bound(fn)
    for node in ast.walk(fn):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node is not fn:
            _walk(node, bound, violations, path)
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) \
                and node.id in WIDTHS and node.id not in bound:
            violations.append(f"{path}:{node.lineno}: {fn.name}() reads "
                              f"'{node.id}' without binding it")


def test_no_function_reads_an_unbound_width():
    violations = []
    for pyfile in sorted(SRC.rglob("*.py")):
        tree = ast.parse(pyfile.read_text())
        rel = pyfile.relative_to(SRC.parent)
        tops = [n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for fn in tops:
            nested = any(x is not fn and any(y is fn for y in ast.walk(x))
                         for x in tops)
            if not nested:
                _walk(fn, set(), violations, rel)
    assert not violations, (
        "A width name must be bound before use — a bare `int_width` in a "
        "function whose scope has only `ctx` raises NameError during "
        "conversion. Use `ctx.int_width`, or take the width as a parameter "
        "and pass it. Violations:\n" + "\n".join(violations))


def test_internal_resolve_calls_pass_the_widths():
    """Every threaded helper call must pass both widths.

    Threading the widths through a call chain is exactly where this session's
    errors clustered: the signature gains the parameters but one of the call
    sites does not (a differently-formatted line dodges a find-and-replace).
    Asserting it statically is cheaper than reading a conversion traceback.
    """
    import re
    src = (SRC / "passes" / "operator_overload_resolve.py").read_text()
    tree = ast.parse(src)
    # the helpers that take the widths
    threaded = set()
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef):
            continue
        args = [a.arg for a in fn.args.args]
        if args[-2:] == ["int_width", "real_width"]:
            threaded.add(fn.name)
    assert threaded, "expected the width-threaded helpers to exist"
    bad = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                and n.func.attr in threaded and len(n.args) < 2:
            bad.append(f"line {n.lineno}: {n.func.attr}() with {len(n.args)} args")
    assert not bad, ("threaded helpers must receive int_width, real_width: "
                     + "; ".join(bad))


def test_no_function_reads_an_unbound_ctx():
    """`ctx` must be bound where it is read — the mirror of the width check.

    A blanket replace that moves a call site onto `ctx.int_width` can also
    rewrite a function whose signature takes `int_width` as a PARAMETER, so
    the body reads a `ctx` its scope does not have.  That was
    `_nest_slice_loops` after its callers were fixed.
    """
    violations = []

    def walk(fn, outer_ok, path):
        args = {a.arg for a in list(fn.args.args) + list(fn.args.kwonlyargs)}
        assigned = {n.id for n in ast.walk(fn)
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        ok = outer_ok or "ctx" in (args | assigned)
        for node in ast.walk(fn):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and node is not fn:
                walk(node, ok, path)
                continue
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) \
                    and node.id == "ctx" and not ok:
                violations.append(f"{path}:{node.lineno}: {fn.name}() reads "
                                  f"'ctx' without binding it")

    for pyfile in sorted(SRC.rglob("*.py")):
        tree = ast.parse(pyfile.read_text())
        rel = pyfile.relative_to(SRC.parent)
        tops = [n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for fn in tops:
            if not any(x is not fn and any(y is fn for y in ast.walk(x))
                       for x in tops):
                walk(fn, False, rel)
    assert not violations, (
        "`ctx` must be bound before use. Violations:\n" + "\n".join(violations))
