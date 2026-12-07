"""Every walker must read the Path A body-attribute authority, not spell its own."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.cpp_ir.nodes import _BODY_ATTRS_BY_CLASS, CPP_CONTAINER_CLASSES, CppIf, CppWhereStmt, cpp_stmt_body_attrs  # noqa: E402
from alforce.hir.source_model import SOURCE_CONSTRUCT_BODY_FIELDS  # noqa: E402
from alforce.hir.source_program_builder import _CONSTRUCT_CLASSES  # noqa: E402

SRC = Path(__file__).resolve().parents[2] / "src" / "alforce"

_EXEMPT: set[str] = set()

_PATH_A_CONSTRUCT_PASSES = (
    "passes/scope_collect.py",
    "passes/declaration_collect.py",
    "passes/association_closure.py",
    "passes/implicit_entity.py",
    "passes/reference_inventory.py",
    "passes/semantic_solve.py",
    "passes/operation_plan.py",
    "passes/storage_lifecycle_plan.py",
    "passes/name_export_plan.py",
)

_SOURCE_BODY_FIELD_NAMES = frozenset({
    "body", "then_body", "else_if_blocks", "else_body",
    "cases", "default_body", "branches", "elsewhere_body", "unit_body",
})


def _iter_walker_modules():
    for layer in ("passes", "lowering", "cpp_ir"):
        for path in sorted((SRC / layer).glob("*.py")):
            rel = path.relative_to(SRC).as_posix()
            if rel not in _EXEMPT:
                yield path, rel


def _hand_written_body_lists(tree: ast.AST, rel: str):
    """Yield (lineno, names) for ad-hoc literal body-field tuples/lists."""
    parent_map: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parent_map[id(child)] = parent

    for node in ast.walk(tree):
        if not isinstance(node, (ast.Tuple, ast.List)):
            continue
        # Skip canonical CppIR authority table/method itself in cpp_ir/nodes.py.
        if rel == "cpp_ir/nodes.py":
            cur: ast.AST | None = node
            in_auth = False
            while cur is not None:
                if isinstance(cur, ast.FunctionDef) and cur.name == "cpp_stmt_body_attrs":
                    in_auth = True
                    break
                if (
                    isinstance(cur, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == "_BODY_ATTRS_BY_CLASS" for t in cur.targets)
                ):
                    in_auth = True
                    break
                cur = parent_map.get(id(cur))
            if in_auth:
                continue
        names = {
            el.value
            for el in node.elts
            if isinstance(el, ast.Constant) and isinstance(el.value, str)
        }
        hits = names & _SOURCE_BODY_FIELD_NAMES
        if len(hits) >= 2:
            yield node.lineno, sorted(hits)


def test_body_attr_authority_exemptions_are_zero() -> None:
    assert _EXEMPT == set()


def test_source_construct_body_fields_covers_all_construct_classes() -> None:
    assert set(SOURCE_CONSTRUCT_BODY_FIELDS) == set(_CONSTRUCT_CLASSES)
    for tag, fields in SOURCE_CONSTRUCT_BODY_FIELDS.items():
        assert fields, f"SOURCE_CONSTRUCT_BODY_FIELDS[{tag!r}] must be non-empty"
    assert "elsewhere_body" in SOURCE_CONSTRUCT_BODY_FIELDS["WhereConstruct"]


def test_cpp_stmt_body_attrs_covers_all_statement_containers() -> None:
    assert "CppIf" in CPP_CONTAINER_CLASSES
    assert _BODY_ATTRS_BY_CLASS["CppIf"] == ("then_body", "else_body")
    assert set(cpp_stmt_body_attrs(CppIf(cond_obj=None))) == {"then_body", "else_body"}  # type: ignore[arg-type]
    assert set(cpp_stmt_body_attrs(CppWhereStmt(loop_bound="", mask_var="", loop_var="", mask_init=None))) == {"prelude", "body", "elsewhere"}  # type: ignore[arg-type]


def test_no_walker_hand_writes_a_body_attribute_list() -> None:
    offenders: list[str] = []
    for path, rel in _iter_walker_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for lineno, names in _hand_written_body_lists(tree, rel):
            offenders.append(f"src/{rel}:{lineno} spells {names}")
    assert not offenders, (
        "walkers must use SOURCE_CONSTRUCT_BODY_FIELDS / iter_source_nested_stmt_ids "
        "or cpp_stmt_body_attrs instead of spelling body-attribute tuples:\n  "
        + "\n  ".join(offenders)
    )


def test_path_a_passes_do_not_hand_write_construct_body_walkers() -> None:
    offenders: list[str] = []
    for rel in _PATH_A_CONSTRUCT_PASSES:
        path = SRC / rel
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and fn.name.startswith("_iter_") and "nested" in fn.name:
                offenders.append(f"src/{rel}:{fn.lineno} defines custom nested walker {fn.name}")
    assert not offenders, (
        "Path A passes must use SOURCE_CONSTRUCT_BODY_FIELDS / iter_source_nested_stmt_ids "
        "from alforce.hir.source_model:\n  " + "\n  ".join(offenders)
    )
