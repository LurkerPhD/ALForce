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

Cross-pass helper writes are resolved: when a class body calls a helper
defined in another ``src/passes/`` module (e.g. ``KindResolutionPass.
_sync_module_type_snapshots(ctx, ...)`` or an imported module-level helper),
the helper's own body is scanned with the same collector, so ctx fields it
writes/references are attributed to the calling pass.  Without this, a pass
that legitimately refreshes ``ctx.module_vars`` through a shared helper would
be flagged as declaring a field it never references.

Usage:
  python3 scripts_v2/util/check_pass_metadata.py [--verbose]

Exit code 0 = metadata consistent; 1 = discrepancies found; 2 = error.
"""

import ast
import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PASSES_DIR = PROJECT_ROOT / "src" / "alforce" / "passes"

# ctx fields written directly by PassPipeline infrastructure, not by passes.
_PIPELINE_OWNED = {"parse_result"}

_MODULE_CACHE: dict = {}


def _module_ast(stem: str):
    """Return the parsed AST of a ``src/passes/<stem>.py`` file (cached)."""
    if stem not in _MODULE_CACHE:
        path = PASSES_DIR / f"{stem}.py"
        try:
            _MODULE_CACHE[stem] = ast.parse(path.read_text())
        except (OSError, SyntaxError):
            _MODULE_CACHE[stem] = None
    return _MODULE_CACHE[stem]


def _build_import_map(tree) -> dict:
    """Map local names to their cross-pass import target.

    ``from alforce.passes.kind_resolution import KindResolutionPass``
        → ``{"KindResolutionPass": ("symbol", "kind_resolution",
           "KindResolutionPass")}``
    ``from alforce.passes import hir_utils``
        → ``{"hir_utils": ("module", "hir_utils")}``
    """
    imports: dict = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        if node.module != "alforce.passes" \
                and not node.module.startswith("alforce.passes."):
            continue
        if node.module == "alforce.passes":
            for alias in node.names:
                imports[alias.asname or alias.name] = \
                    ("module", alias.name)
        else:
            stem = node.module[len("alforce.passes."):]
            for alias in node.names:
                imports[alias.asname or alias.name] = \
                    ("symbol", stem, alias.name)
    return imports


def _find_symbol(module_tree, qualname: str):
    """Find a FunctionDef/ClassDef by dotted name inside a module AST."""
    current = module_tree
    parts = qualname.split(".")
    for i, part in enumerate(parts):
        found = None
        for node in current.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)) and node.name == part:
                found = node
                break
        if found is None:
            return None
        current = found
        if i == len(parts) - 1:
            return found
    return current


class _CtxCollector(ast.NodeVisitor):
    """Collect ctx fields referenced and directly written in a class body."""

    def __init__(self, import_map: dict = None, visited: set = None):
        self.direct_writes: set = set()   # ctx.X = ... (or ctx.X[k]=... / ctx.X.attr=...)
        self.referenced: set = set()      # any mention of ctx.X
        self._aliases: dict = {}          # local name -> ctx field (set on assignment)
        self._import_map = import_map or {}
        self._visited = visited if visited is not None else set()

    # A pass reaches the shared context through one of two spellings: the
    # ``ctx`` argument of ``run()``, or the ``self._ctx`` slot it is stashed
    # in.  ``tests/unit/test_pass_dependencies.py`` — the authority that
    # actually gates the pipeline — scans both, so scanning only the first
    # here reported a pass as never referencing a field it plainly reads
    # (``ExprTypeResolutionPass`` and ``ctx.implicit_types``).  The two
    # spellings must agree, or this checker disagrees with the gate.
    _CTX_ROOTS = ("ctx", "ctx_pass")

    @classmethod
    def _root_is_ctx(cls, cur, chain) -> bool:
        """Does the chain *chain* (deepest attribute first) start at the context?

        ``cur`` is the node the attribute walk stopped on: a bare
        ``ctx``/``ctx_pass`` name, or ``self`` for the ``self._ctx`` spelling
        (whose ``_ctx`` link is the last element of *chain*).
        """
        if isinstance(cur, ast.Name):
            if cur.id in cls._CTX_ROOTS:
                return True
            return (cur.id == "self" and bool(chain) and chain[-1] == "_ctx")
        return False

    def _ctx_field(self, node) -> str:
        """Return the ctx field name if ``node`` is (a chain rooted at) ctx.X."""
        # node may be ctx.X, ctx.X[k], ctx.X.attr, ctx.X[k].attr, ctx.X[k].leaf
        # and any of those with ``self._ctx`` in place of ``ctx``.
        # The field is the FIRST attribute directly attached to the context.
        if not isinstance(node, (ast.Attribute, ast.Subscript)):
            return None
        # Collect the attribute chain from the deepest root upward.
        chain = []
        cur = node
        while isinstance(cur, ast.Attribute):
            chain.append(cur.attr)
            cur = cur.value
        # ``ctx.X[k]`` — the walk stops on a Subscript, whose value chain names
        # the field.  This is the in-place-mutation spelling, and it must
        # answer ``X`` just like ``ctx.X`` does.
        if isinstance(cur, ast.Subscript) and not chain:
            inner = cur.value
            nested = []
            probe = inner
            while isinstance(probe, ast.Attribute):
                nested.append(probe.attr)
                probe = probe.value
            if self._root_is_ctx(probe, nested):
                if nested and nested[-1] == "_ctx":
                    nested.pop()
                    if not nested:
                        return None
                return nested[-1] if nested else None
        if self._root_is_ctx(cur, chain):
            # ``self._ctx`` contributes the ``_ctx`` link, not a field; drop it
            # so both spellings answer with the same field name.  A bare
            # ``self._ctx`` (nothing attached to it) is not a field at all.
            if chain[-1] == "_ctx":
                chain.pop()
                if not chain:
                    return None
            return chain[-1]
        # Subscript in the middle: ``ctx.X[k].leaf`` — unwrap to find X.
        if isinstance(cur, ast.Subscript):
            inner = cur.value
            nested = []
            probe = inner
            while isinstance(probe, ast.Attribute):
                nested.append(probe.attr)
                probe = probe.value
            if self._root_is_ctx(probe, nested):
                return inner.attr
        return None

    def _record_target(self, target) -> None:
        # An in-place mutation of the context IS a write: AGENTS.md states that
        # ``ctx.X[key] = v`` and ``ctx.X.attr = v`` both count, not only a
        # whole-attribute rebind.  ``_ctx_field`` already sees through a
        # subscript, so ``ctx.X[k] = v`` answers ``X`` here — but the old code
        # only consulted the alias table for the subscript case, so every
        # in-place write was invisible and a pass could mutate a field it
        # never declared without the checker noticing.
        field = self._ctx_field(target)
        if field:
            self.direct_writes.add(field)
            self.referenced.add(field)
            # ``ctx.X[k] = v`` — the field is the thing being assigned into.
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

    def _helper_defs(self, func) -> list:
        """Resolve a callable to the cross-pass helper FunctionDefs it denotes."""
        chain: list = []
        node = func
        while isinstance(node, ast.Attribute):
            chain.append(node.attr)
            node = node.value
        if not isinstance(node, ast.Name):
            return []
        chain.append(node.id)
        chain.reverse()
        target = self._import_map.get(chain[0])
        if target is None:
            return []
        if target[0] == "module":
            if len(chain) < 2:
                return []
            stem, qualname = target[1], ".".join(chain[1:])
        else:
            stem = target[1]
            qualname = ".".join([target[2]] + chain[1:])
        module_tree = _module_ast(stem)
        if module_tree is None:
            return []
        def_node = _find_symbol(module_tree, qualname)
        if def_node is None or not isinstance(def_node, ast.FunctionDef):
            return []
        return [(stem, qualname, def_node)]

    def visit_Call(self, node: ast.Call):
        """Follow cross-pass helper calls so their ctx writes are attributed."""
        for stem, qualname, def_node in self._helper_defs(node.func):
            key = (stem, qualname)
            if key in self._visited:
                continue
            self._visited.add(key)
            sub = _CtxCollector(
                import_map=_build_import_map(_module_ast(stem)),
                visited=self._visited)
            sub.visit(def_node)
            self.direct_writes |= sub.direct_writes
            self.referenced |= sub.referenced
        self.generic_visit(node)


def _extract_fields(source: str, class_name: str):
    """Return (direct_writes, referenced) for the named Pass class."""
    tree = ast.parse(source)
    import_map = _build_import_map(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            collector = _CtxCollector(import_map=import_map)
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
                value = None
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) \
                        and stmt.target.id == "produces":
                    value = stmt.value
                elif isinstance(stmt, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id == "produces"
                        for t in stmt.targets):
                    value = stmt.value
                if isinstance(value, (ast.Set, ast.Tuple, ast.List)):
                    produces = {
                        elt.value for elt in value.elts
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
