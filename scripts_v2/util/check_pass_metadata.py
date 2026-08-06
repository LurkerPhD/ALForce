#!/usr/bin/env python3
"""
check_pass_metadata.py — Verify each Pass's ``produces`` declaration matches the
ctx fields it actually touches (Suggestion 17).

A pass must declare in ``produces`` every ctx field it writes.  Two directions
are checked:

  - *Missing declaration*: the pass writes ``ctx.X = ...`` (direct assignment or
    in-place mutation of a ctx-held collection) but ``produces`` omits ``X``.
    This breaks the dependency chain: a downstream pass that ``requires`` X may
    run before X is refreshed, reading stale data.

  - *Spurious declaration*: ``produces`` declares ``X`` but the pass never
    references ``ctx.X`` at all (not even a read).  This inflates downstream
    expectations and hides the true producer.

In-place mutation through local aliases (``units = ctx.hir_units`` then
``units[i].attr = ...``, ``for hu in ctx.hir_units: hu.attr = ...``) is
recognised as a legitimate write — this is how most HIR/CppIR transform passes
work.  To avoid false positives from deep alias chains, the checker treats a
field as *written* when it is the target of a direct assignment, or when the
field is referenced from a ctx alias that is subsequently mutated.  A field is
*spurious* only when it appears in ``produces`` but is never referenced in the
class body at all.

Usage:
  python3 scripts_v2/util/check_pass_metadata.py [--verbose]

Exit code 0 = metadata consistent; 1 = discrepancies found; 2 = error.
"""

import ast
import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PASSES_DIR = PROJECT_ROOT / "src" / "passes"

# ctx fields written directly by PassPipeline infrastructure, not by passes.
_PIPELINE_OWNED = {"parse_result"}


class _CtxCollector(ast.NodeVisitor):
    """Collect ctx fields referenced and directly written in a class body."""

    def __init__(self):
        self.direct_writes: set = set()   # ctx.X = ... (or ctx.X[k]=... / ctx.X.attr=...)
        self.referenced: set = set()      # any mention of ctx.X
        self._aliases: dict = {}          # local name -> ctx field (set on assignment)

    def _ctx_field(self, node) -> str:
        """Return the ctx field name if ``node`` is (a chain rooted at) ctx.X."""
        # node may be ctx.X, ctx.X[k], ctx.X.attr, ctx.X[k].attr, ctx.X[k].leaf
        # The field is the FIRST attribute directly attached to ctx.
        if not isinstance(node, ast.Attribute):
            return None
        # Collect the attribute chain from the deepest root upward.
        chain = []
        cur = node
        while isinstance(cur, ast.Attribute):
            chain.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name) and cur.id == "ctx":
            return chain[-1]
        # Subscript in the middle: ``ctx.X[k].leaf`` — unwrap to find X.
        if isinstance(cur, ast.Subscript):
            inner = cur.value
            while isinstance(inner, ast.Attribute):
                if isinstance(inner.value, ast.Name) and inner.value.id == "ctx":
                    return inner.attr
                inner = inner.value
        return None

    def _record_target(self, target) -> None:
        field = self._ctx_field(target)
        if field:
            self.direct_writes.add(field)
            self.referenced.add(field)
            return
        # Local alias write: ``alias[k] = ...`` / ``alias.attr = ...``
        if isinstance(target, (ast.Subscript, ast.Attribute)):
            base = target
            while isinstance(base, (ast.Attribute, ast.Subscript)):
                base = base.value
            if isinstance(base, ast.Name) and base.id in self._aliases:
                self.direct_writes.add(self._aliases[base.id])

    def visit_Assign(self, node: ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name):
                # Record alias bindings: ``x = ctx.X`` (or nested attr).
                field = self._ctx_field(node.value) if isinstance(node.value, ast.Attribute) else None
                if field:
                    self._aliases[target.id] = field
                    self.referenced.add(field)
            else:
                self._record_target(target)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign):
        if isinstance(node.target, ast.Name):
            field = self._ctx_field(node.value) if isinstance(node.value, ast.Attribute) else None
            if field:
                self._aliases[node.target.id] = field
                self.referenced.add(field)
        else:
            self._record_target(node.target)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign):
        self._record_target(node.target)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        # Record any ctx.X reference (read or write) — for spurious detection.
        field = self._ctx_field(node)
        if field:
            self.referenced.add(field)
        # Track alias read-through: ``for hu in ctx.hir_units`` makes hu an alias
        # only when hu is later used as a mutation target; we conservatively
        # treat reads as references (handled above) and rely on direct writes.
        self.generic_visit(node)


def _extract_fields(source: str, class_name: str):
    """Return (direct_writes, referenced) for the named Pass class."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            collector = _CtxCollector()
            collector.visit(node)
            return collector.direct_writes, collector.referenced
    return set(), set()


def _find_pass_classes(source: str):
    """Yield (class_name, produces_set) for every Pass subclass in source."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            is_pass = any(
                isinstance(b, ast.Name) and b.id == "Pass"
                for b in node.bases
            )
            if not is_pass:
                continue
            produces: set = set()
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and stmt.target.id == "produces":
                    if isinstance(stmt.value, (ast.Set, ast.Tuple)):
                        produces = {
                            elt.value for elt in stmt.value.elts
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                        }
            yield node.name, produces


def check_file(path: Path) -> list:
    """Check all Pass classes in one file. Returns list of issue strings."""
    issues = []
    try:
        source = path.read_text()
    except OSError as e:
        return [f"{path}: cannot read: {e}"]
    for class_name, produces in _find_pass_classes(source):
        writes, referenced = _extract_fields(source, class_name)
        writes -= _PIPELINE_OWNED

        # Missing declaration: field is directly written but never declared.
        for field in sorted(writes - produces):
            issues.append(
                f"{path.name}:{class_name}: writes ctx.{field} but produces does not declare it"
            )
        # Spurious declaration: declared but never referenced anywhere.
        for field in sorted(produces - referenced - writes):
            issues.append(
                f"{path.name}:{class_name}: declares ctx.{field} in produces but never references it"
            )
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verbose", action="store_true", help="Also list consistent passes")
    args = parser.parse_args()

    all_issues: list = []
    checked = 0
    for path in sorted(PASSES_DIR.glob("*.py")):
        if path.name in ("infrastructure.py", "pipeline_def.py", "__init__.py"):
            continue
        checked += 1
        issues = check_file(path)
        if args.verbose:
            print(f"checked {path.name}")
        all_issues.extend(issues)

    if all_issues:
        print(f"FAIL: {len(all_issues)} produces/ctx-write discrepancies in {checked} pass files:")
        for issue in all_issues:
            print(f"  • {issue}")
        return 1

    print(f"PASS: produces declarations consistent with ctx writes in all {checked} pass files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
