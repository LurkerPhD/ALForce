#!/usr/bin/env python3
"""Find names imported ONLY under ``if TYPE_CHECKING:`` but used at RUNTIME.

Why this matters: mypy evaluates `TYPE_CHECKING` as True, so it happily accepts
a name that exists only in the type-checking block.  At runtime that block never
executes and the name is unbound -- so `isinstance(x, ThatName)` raises
NameError and the whole program dies.  This is invisible to mypy AND (measured
on this repo) invisible to `pytest tests/unit`: one occurrence in
`src/lowering/expr_hir.py` broke every conversion on the tree while 1066 unit
tests stayed green.

SCOPE, not file.  An earlier version collected the local bindings of *every*
function into one file-wide set.  That masked a real bug: `expr_hir.py` imports
`HirVariable` (unaliased) at runtime inside one function, so the file-wide set
said "bound" and an unbound use in a *different* function was never reported.
The analysis is therefore proper lexical scoping -- a use in function F sees:

    F's own bindings (params + locals)  +  each enclosing function's  +  module's

Class bodies are their own scope and are NOT visible inside their methods.  A
binding inside a *nested* function is not visible to its parent, so a scope's
own bindings are collected without descending into nested defs.

Usage:
    python3 check_type_checking_runtime.py [path ...]   # default: changed .py
Exit 0 = clean.  Exit 1 = at least one runtime use of a TYPE_CHECKING-only name.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from typing import Dict, List, Optional, Set, Tuple


def _is_type_checking(test: ast.AST) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def _bind_target(t: ast.AST, out: Set[str]) -> None:
    if isinstance(t, ast.Name):
        out.add(t.id)
    elif isinstance(t, (ast.Tuple, ast.List)):
        for e in t.elts:
            _bind_target(e, out)
    elif isinstance(t, ast.Starred):
        _bind_target(t.value, out)


def _scope_bindings(body: List[ast.stmt],
                    args: Optional[ast.arguments] = None) -> Set[str]:
    """Names bound in ONE scope level (no descent into nested defs/classes)."""
    out: Set[str] = set()

    if args is not None:
        for a in (list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)):
            out.add(a.arg)
        if args.vararg:
            out.add(args.vararg.arg)
        if args.kwarg:
            out.add(args.kwarg.arg)

    def _walk(stmts: List[ast.stmt]) -> None:
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.add(st.name)   # the def binds its own name HERE
                continue           # ...but its body is a separate scope
            if isinstance(st, ast.Import):
                for a in st.names:
                    out.add(a.asname or a.name.split(".")[0])
            elif isinstance(st, ast.ImportFrom):
                for a in st.names:
                    out.add(a.asname or a.name)
            elif isinstance(st, ast.Assign):
                for t in st.targets:
                    _bind_target(t, out)
            elif isinstance(st, ast.AnnAssign):
                _bind_target(st.target, out)
            elif isinstance(st, ast.AugAssign):
                _bind_target(st.target, out)
            elif isinstance(st, ast.NamedExpr):
                _bind_target(st.target, out)
            elif isinstance(st, (ast.For, ast.AsyncFor)):
                _bind_target(st.target, out)
            elif isinstance(st, (ast.With, ast.AsyncWith)):
                for item in st.items:
                    if item.optional_vars is not None:
                        _bind_target(item.optional_vars, out)
            elif isinstance(st, ast.Try):
                for h in st.handlers:
                    if h.name:
                        out.add(h.name)
            elif isinstance(st, ast.Delete):
                for t in st.targets:
                    _bind_target(t, out)
            for h in getattr(st, "handlers", []) or []:
                _walk(h.body)
            for field in ("body", "orelse", "finalbody"):
                sub = getattr(st, field, None)
                if isinstance(sub, list) and sub and isinstance(sub[0], ast.stmt):
                    _walk(sub)

    _walk(body)
    return out


def _annotation_nodes(tree: ast.Module) -> Set[int]:
    """Node ids inside annotations -- lazy under `from __future__ import ...`."""
    marks: Set[int] = set()

    def _mark(ann: Optional[ast.AST]) -> None:
        if ann is not None:
            for sub in ast.walk(ann):
                marks.add(id(sub))

    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign):
            _mark(node.annotation)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            for arg in (list(a.posonlyargs) + list(a.args) + list(a.kwonlyargs)):
                _mark(arg.annotation)
            if a.vararg:
                _mark(a.vararg.annotation)
            if a.kwarg:
                _mark(a.kwarg.annotation)
            _mark(node.returns)
    return marks


class Checker:
    def __init__(self, tree: ast.Module) -> None:
        self._ann = _annotation_nodes(tree)
        self._tc_only: Set[str] = set()
        module_runtime: List[ast.stmt] = []
        for st in tree.body:
            if isinstance(st, ast.If) and _is_type_checking(st.test):
                self._tc_only |= _scope_bindings(st.body)
            else:
                module_runtime.append(st)
        self._module = _scope_bindings(module_runtime)
        self.hits: List[Tuple[str, int]] = []
        self._module_stmts = module_runtime

    # ── the walk ────────────────────────────────────────────────────
    def run(self) -> List[Tuple[str, int]]:
        for st in self._module_stmts:
            self._stmt(st, [self._module])
        return sorted(set(self.hits), key=lambda h: h[1])

    def _note(self, node: ast.Name, scopes: List[Set[str]]) -> None:
        if node.id not in self._tc_only:
            return
        if id(node) in self._ann:
            return                      # annotations are never evaluated
        if any(node.id in s for s in scopes):
            return                      # bound in this scope or an enclosing one
        self.hits.append((node.id, node.lineno))

    def _stmt(self, st: ast.stmt, scopes: List[Set[str]]) -> None:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # decorators, defaults and annotations evaluate in the ENCLOSING scope
            for dec in st.decorator_list:
                self._expr(dec, scopes)
            for d in list(st.args.defaults) + [k for k in st.args.kw_defaults if k]:
                self._expr(d, scopes)
            inner = scopes + [_scope_bindings(st.body, st.args)]
            for sub in st.body:
                self._stmt(sub, inner)
            return
        if isinstance(st, ast.ClassDef):
            for dec in st.decorator_list:
                self._expr(dec, scopes)
            inner = scopes + [_scope_bindings(st.body)]
            for sub in st.body:
                self._stmt(sub, inner)
            return
        for child in ast.iter_child_nodes(st):
            self._expr(child, scopes)

    def _expr(self, node: ast.AST, scopes: List[Set[str]]) -> None:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            self._note(node, scopes)
        for child in ast.iter_child_nodes(node):
            self._expr(child, scopes)


def check(path: str) -> List[Tuple[str, int]]:
    return Checker(ast.parse(open(path).read())).run()


def main(argv: List[str]) -> int:
    paths = argv[1:]
    if not paths:
        r = subprocess.run(["git", "diff", "--name-only", "HEAD"],
                           capture_output=True, text=True)
        paths = [p for p in r.stdout.split() if p.endswith(".py")]

    bad = 0
    for path in paths:
        # Only Python is analysable.  The hook passes staged `src/` paths,
        # which includes C++ runtime headers (array_v2.h etc.) — parsing those
        # as Python yields a SyntaxError that this tool must not report as a
        # violation, or every commit touching a header would be blocked for a
        # reason that has nothing to do with the check.
        if not path.endswith(".py"):
            continue
        try:
            src = open(path).read()
        except OSError:
            continue
        try:
            ast.parse(src)
        except SyntaxError as e:
            # A genuine parse failure IS worth surfacing, but distinctly — it
            # is not a TYPE_CHECKING finding, so it must not be counted or
            # worded as one.
            print(f"??  {path}: could not parse as Python: {e}")
            continue

        hits = check(path)
        if not hits:
            continue

        bad += 1
        lines = src.splitlines()
        print(f"!!  {path}")
        for name, lineno in hits:
            text = lines[lineno - 1].strip() if lineno - 1 < len(lines) else ""
            print(f"      {lineno}: {name}  |  {text[:90]}")

    print()
    if bad:
        print(f"{bad} file(s) use a TYPE_CHECKING-only name at runtime "
              f"-> NameError at runtime.  mypy will NOT flag this.")
        return 1
    print(f"{len(paths)} file(s): no TYPE_CHECKING-only name used at runtime.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
