#!/usr/bin/env python3
"""Verify the width-threading invariants across src/.

Two failure modes cost this project real time while the flag-dependent type
aliases were being replaced by explicit widths, and neither shows up until a
conversion run crashes:

  1. a function READS `int_width` / `real_width` without binding them (the
     half-done call-site move: `default_int_type_name(int_width)` in a scope
     that has only `ctx`)  -> NameError during conversion;
  2. a call to a width-threaded helper OMITS the widths (the signature gained
     them, one call site did not)  -> TypeError during conversion.

Both are statically decidable, so this reports them without running anything.
Exit status is non-zero when either check fails.

Usage:  python3 scripts_v2/util/check_width_threading.py [--quiet]
"""
import ast
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "alforce"
WIDTHS = ("int_width", "real_width")


def _bound(fn: ast.AST) -> set:
    names = {a.arg for a in list(fn.args.args) + list(fn.args.kwonlyargs)}
    if fn.args.vararg:
        names.add(fn.args.vararg.arg)
    if fn.args.kwarg:
        names.add(fn.args.kwarg.arg)
    for n in ast.walk(fn):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            names.add(n.id)
        elif isinstance(n, ast.arg):
            names.add(n.arg)
    return names


def check_unbound():
    """A width name must be bound (here or in an enclosing function)."""
    bad = []

    def walk(fn, outer, path):
        bound = outer | _bound(fn)
        for node in ast.walk(fn):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and node is not fn:
                walk(node, bound, path)
                continue
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) \
                    and node.id in WIDTHS and node.id not in bound:
                bad.append(f"{path}:{node.lineno}: {fn.name}() reads "
                           f"'{node.id}' without binding it")

    for pyfile in sorted(SRC.rglob("*.py")):
        tree = ast.parse(pyfile.read_text())
        rel = pyfile.relative_to(ROOT)
        tops = [n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for fn in tops:
            if not any(x is not fn and any(y is fn for y in ast.walk(x))
                       for x in tops):
                walk(fn, set(), rel)
    return bad


def check_ctx_uses():
    """`ctx` must be bound where it is read.

    The mirror of the width check, and the mistake a find-and-replace
    actually makes: a function whose signature takes `int_width` gets
    rewritten to read `ctx.int_width`, which does not exist in its scope
    (the fix is to keep the parameter).  Caught `_nest_slice_loops` after a
    blanket replace had already altered its callers.
    """
    bad = []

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
                bad.append(f"{path}:{node.lineno}: {fn.name}() reads 'ctx' "
                           f"without binding it")

    for pyfile in sorted(SRC.rglob("*.py")):
        tree = ast.parse(pyfile.read_text())
        rel = pyfile.relative_to(ROOT)
        tops = [n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for fn in tops:
            if not any(x is not fn and any(y is fn for y in ast.walk(x))
                       for x in tops):
                walk(fn, False, rel)
    return bad


def check_calls():
    """A width-threaded helper must be called WITH the widths."""
    threaded = set()
    for pyfile in sorted(SRC.rglob("*.py")):
        for fn in ast.walk(ast.parse(pyfile.read_text())):
            if isinstance(fn, ast.FunctionDef):
                args = [a.arg for a in fn.args.args]
                if args[-2:] == list(WIDTHS):
                    threaded.add(fn.name)
    bad = []
    for pyfile in sorted(SRC.rglob("*.py")):
        for n in ast.walk(ast.parse(pyfile.read_text())):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                    and n.func.attr in threaded and not n.keywords \
                    and len(n.args) < len(WIDTHS):
                bad.append(f"{pyfile.relative_to(ROOT)}:{n.lineno}: "
                           f"{n.func.attr}() passes {len(n.args)} of the "
                           f"{len(WIDTHS)} widths")
    return sorted(threaded), bad


def main() -> int:
    quiet = "--quiet" in sys.argv
    unbound = check_unbound()
    threads = check_ctx_uses()
    threaded, calls = check_calls()
    if not quiet:
        print(f"width-threaded helpers: {len(threaded)}")
        for t in sorted(threaded):
            print(f"  {t}")
    for label, bad in (("reads an unbound width", unbound),
                       ("reads an unbound ctx", threads),
                       ("omits the widths", calls)):
        if bad:
            print(f"\nFAIL — {label}:")
            for b in bad:
                print(f"  {b}")
        else:
            print(f"OK — no function {label}")
    return 1 if (unbound or calls or threads) else 0


if __name__ == "__main__":
    sys.exit(main())
