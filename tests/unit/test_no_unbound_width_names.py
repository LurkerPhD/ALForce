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

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "alforce"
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
    """Check *fn* and every function nested in it.

    A child is visited from its parent, with the parent's binding set — so
    the traversal descends the tree ONCE.  The previous version called
    ``ast.walk(fn)`` and then recursed into each child it met, which walked
    every descendant again once per ancestor (and, in the caller, once per
    candidate parent as well): ~3.4M traversals over src/, 62s of a 6-minute
    suite.  Same check, same violations, one pass.
    """
    bound = outer_bound | _bound(fn)
    children: list = []
    # Collect the child function nodes first; the load check below must not
    # descend into them (their names belong to their own scope).
    for node in ast.walk(fn):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node is not fn:
            children.append(node)
    for node in ast.walk(fn):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node is not fn:
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) \
                and node.id in WIDTHS and node.id not in bound:
            violations.append(f"{path}:{node.lineno}: {fn.name}() reads "
                              f"'{node.id}' without binding it")
    for child in children:
        _walk(child, bound, violations, path)


def _has_function_parents(tree) -> set:
    """The function nodes that are NOT nested inside another function.

    One walk, not one per candidate: `ast.walk` is depth-first, so a node
    seen while another function is open is nested.  The old form asked this
    question for every function against every other —
    ``any(... ast.walk(x) ... for x in tops)`` — which is quadratic and was
    the other half of this file's 62 seconds.
    """
    tops: set = set()
    stack: list = []

    def visit(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not stack:
                    tops.add(child)
                stack.append(child)
                visit(child)
                stack.pop()
            else:
                visit(child)

    visit(tree)
    return tops


def test_no_function_reads_an_unbound_width():
    violations = []
    for pyfile in sorted(SRC.rglob("*.py")):
        tree = ast.parse(pyfile.read_text())
        rel = pyfile.relative_to(SRC.parent)
        # Only the outermost functions: _walk descends into their children
        # itself, carrying the binding set.  Starting from a nested one would
        # check it twice and, worse, without its parent's bindings.
        for fn in _has_function_parents(tree):
            _walk(fn, set(), violations, rel)
    assert not violations, (
        "A width name must be bound before use — a bare `int_width` in a "
        "function whose scope has only `ctx` raises NameError during "
        "conversion. Use `ctx.int_width`, or take the width as a parameter "
        "and pass it. Violations:\n" + "\n".join(violations))


def test_internal_resolve_calls_pass_the_widths():
    """Every width-threaded helper in ``src/lowering/bound_*.py`` must receive both widths."""
    bound_files = sorted((SRC / "lowering").glob("bound_*.py"))
    assert bound_files
    threaded: dict[str, int] = {}
    for pyfile in bound_files:
        tree = ast.parse(pyfile.read_text(encoding="utf-8"), filename=pyfile.name)
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            args = [a.arg for a in fn.args.args]
            if args[-2:] == ["int_width", "real_width"] and not fn.args.defaults:
                threaded[fn.name] = len(args)
    assert threaded, "expected width-threaded helpers in src/lowering/bound_*.py"
    bad = []
    for pyfile in bound_files:
        tree = ast.parse(pyfile.read_text(encoding="utf-8"), filename=pyfile.name)
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            fname = (
                n.func.id
                if isinstance(n.func, ast.Name)
                else (n.func.attr if isinstance(n.func, ast.Attribute) else None)
            )
            if fname not in threaded:
                continue
            min_args = threaded[fname]
            kw_names = {kw.arg for kw in n.keywords if kw.arg}
            has_star = any(isinstance(a, ast.Starred) for a in n.args) or any(
                kw.arg is None for kw in n.keywords
            )
            if (
                not has_star
                and len(n.args) + len(kw_names) < min_args
                and not ({"int_width", "real_width"} <= kw_names)
            ):
                bad.append(f"{pyfile.name}:{n.lineno}: {fname}()")
    assert not bad, "width-threaded helpers must receive int_width, real_width: " + "; ".join(bad)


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
        # Same one-walk top-level detection as the width test above; the
        # per-candidate scan it replaces was the other half of this file's
        # cost (31s -> under a second, same violations).
        for fn in _has_function_parents(tree):
            walk(fn, False, rel)
    assert not violations, (
        "`ctx` must be bound before use. Violations:\n" + "\n".join(violations))
