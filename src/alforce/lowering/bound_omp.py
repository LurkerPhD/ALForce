"""Post-seal OpenMP sentinel directive lowering and loop attachment."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
import re
from typing import TYPE_CHECKING

from alforce.abi.mangle import safe_ident as _safe_ident
from alforce.abi.names import (
    RUNTIME_NAMESPACE_PREFIX,
    omp_array_reduction_pack_fn_name,
    omp_array_reduction_unpack_fn_name,
    omp_array_reduction_view_fn_name,
)
from alforce.cpp_ir._emit_stmts import render_omp_clauses
from alforce.cpp_ir.cpp_types import (
    CppFundamentalType,
    CppNamedType,
    CppPointerType,
    CppReferenceType,
)
from alforce.cpp_ir.expressions import (
    CppBinaryOp,
    CppFunctionCall,
    CppMethodCall,
    CppStaticCast,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppCase,
    CppCompound,
    CppElsewhere,
    CppExprStmt,
    CppFor,
    CppForallStmt,
    CppLambda,
    CppOmpArrayReduction,
    CppOmpClauseSet,
    CppOmpDirective,
    CppOmpPrivateArray,
    CppOmpReductionClause,
    CppPreprocDirective,
    CppPreprocessorArm,
    CppPreprocessorChoice,
    CppStatement,
    CppVarDecl,
    CppWhile,
    cpp_stmt_body_attrs,
)

if TYPE_CHECKING:
    from alforce.cpp_ir.cpp_types import CppArrayType
    from alforce.hir.bound_program import BoundProgram
    from alforce.hir.guards import GuardArena
    from alforce.hir.semantic_values import EntityID, GuardID, NodeID, Role, ScopeID
    from alforce.hir.semantic_plans import NamePlan
    from alforce.lowering.bound_context import OptionalBindings
    from alforce.lowering.bound_stmt import BoundLoweringState

_OPENMP_GUARD_RE = re.compile(
    r"^#\s*(?:ifdef\s+_OPENMP|if\s+defined\s*\(\s*_OPENMP\s*\)|if\s+defined\s+_OPENMP)\s*$"
)

_OMP_DIRECTIVE_NAMES = frozenset((
    "parallel", "do", "sections", "workshare", "simd", "target", "teams",
    "distribute", "taskloop", "loop", "masked", "scope", "critical",
    "master", "barrier", "atomic", "task", "taskyield", "taskwait",
    "ordered", "single", "flush", "cancel", "declare", "end",
))

_OMP_SAME_SPELLING = _OMP_DIRECTIVE_NAMES - frozenset(("workshare", "do", "end"))

_OMP_LOOP_NAMES = frozenset(("do", "for", "loop", "simd", "distribute", "taskloop"))

_OMP_STANDALONE_DIRECTIVES = frozenset(("barrier", "taskwait", "taskyield", "flush", "cancel"))


@dataclass
class _CppOmpEndMarker(CppStatement):
    """Internal marker for a Fortran ``!$omp end <construct>`` directive."""

    construct: tuple[str, ...] = ()


def _omp_construct_words(payload: str) -> tuple[str, ...]:
    """Extract leading lowercased OpenMP directive-name words from *payload*."""
    words: list[str] = []
    allowed = _OMP_DIRECTIVE_NAMES | {"for"}
    for tok in payload.split():
        word = tok.split("(", 1)[0].lower()
        if word in allowed:
            words.append(word)
        else:
            break
    return tuple(words)


def _is_loop_omp(stmt: CppStatement) -> bool:
    """Return True if *stmt* is a loop OpenMP directive or choice containing one."""
    if isinstance(stmt, CppOmpDirective):
        words = _omp_construct_words(stmt.payload)
        return bool(words) and words[0] != "declare" and bool(set(words) & _OMP_LOOP_NAMES)
    if isinstance(stmt, CppPreprocessorChoice):
        return any(_is_loop_omp(s) for arm in stmt.arms for s in arm.body)
    return False


def _is_single_omp_target(body: list[CppStatement]) -> bool:
    """Return True if *body* is a single target statement (optionally preceded by pragmas)."""
    return (
        bool(body)
        and not isinstance(body[-1], (CppOmpDirective, CppPreprocDirective, CppPreprocessorChoice))
        and all(isinstance(s, CppOmpDirective) for s in body[:-1])
    )

_OMP_CLAUSE_KEYWORDS = frozenset((
    "if", "num_threads", "default", "shared", "private", "firstprivate",
    "lastprivate", "copyin", "copyprivate", "linear", "reduction",
    "task_reduction", "in_reduction", "schedule", "static", "dynamic",
    "guided", "auto", "runtime", "collapse", "ordered", "nowait", "final",
    "mergeable", "untied", "priority", "taskgroup", "depend", "in", "out",
    "inout", "mutexinoutset", "destroy", "update", "read", "write",
    "capture", "compare", "seq_cst", "relaxed", "acquire", "release",
    "hint", "allocate", "simdlen", "nontemporal", "aligned", "safelen",
    "last", "inclusive", "exclusive", "present", "contains", "device",
    "threads", "map", "to", "from", "alloc", "delete", "exit",
    "defaultmap", "num_tasks", "grainsize", "nogroup", "proc_bind",
    "master", "close", "spread", "novariants", "nocontext", "indirect",
    "filter", "use_device_ptr", "is_device_ptr",
    "inbranch", "notinbranch", "uniform",
))


# Fortran OpenMP reduction identifiers that have a distinct C/C++ spelling.
# OpenMP names the operator in the clause; Fortran spells bitwise operators as
# intrinsic names (IAND/IOR/IEOR) and logical ones as dotted tokens (.AND./.OR.),
# while the C/C++ pragma parser expects the C operators below.
_OMP_REDUCTION_OPERATORS = {
    ".and.": "&&",
    ".or.": "||",
    "iand": "&",
    "ior": "|",
    "ieor": "^",
}

_OMP_REDUCTION_OP_RE = re.compile(
    r"(?P<pre>\b(?:reduction|task_reduction|in_reduction)\s*\(\s*(?:inscan\s*,\s*)?)"
    r"(?P<op>[^\s:(),]+)(?P<post>\s*:)"
)


def _translate_reduction_operators(tail: str) -> str:
    """Replace Fortran reduction-operator spellings in *tail* with C/C++ ones."""

    def _replace(match: re.Match[str]) -> str:
        op = match.group("op")
        c_op = _OMP_REDUCTION_OPERATORS.get(op)
        if c_op is None:
            return match.group(0)
        return match.group("pre") + c_op + match.group("post")

    return _OMP_REDUCTION_OP_RE.sub(_replace, tail)


def _strip_declare_simd_proc_name(text: str) -> str:
    """Remove Fortran's optional ``(proc-name)`` from a ``declare simd`` directive.

    C/C++ ``#pragma omp declare simd`` attaches directly to the following
    function declaration or definition and does not accept a procedure name.
    """
    match = re.match(r"^(declare\s+simd)\s*\([^)]*\)\s*(.*)$", text)
    if match is None:
        return text
    head, tail = match.group(1), match.group(2)
    return f"{head} {tail}" if tail else head


def omp_payload_to_c(
    payload: str,
    name_map: Mapping[str, str] | None = None,
) -> tuple[str | None, bool]:
    """Translate a Fortran OpenMP directive payload into ``(c_payload, mapped)``."""
    text = _strip_declare_simd_proc_name(" ".join(payload.split()).lower())
    if text:
        name_end = 0
        for tok in text.split():
            if tok.split("(", 1)[0] in _OMP_DIRECTIVE_NAMES:
                name_end += len(tok) + 1
            else:
                break
        head, tail = text[:name_end], text[name_end:]
        tail = _translate_reduction_operators(tail)
        op_spans = tuple(m.span("op") for m in _OMP_REDUCTION_OP_RE.finditer(tail))

        def _mangle(match: re.Match[str]) -> str:
            word = match.group(0)
            start = match.start()
            if any(a <= start < b for a, b in op_spans):
                return word
            if word in _OMP_CLAUSE_KEYWORDS:
                return word
            if name_map is not None and word in name_map:
                return name_map[word]
            return _safe_ident(word)

        text = head + re.sub(r"[A-Za-z_]\w*", _mangle, tail)
    if not text:
        return None, True

    tokens = text.split()
    name_words: list[str] = []
    n = 0
    while n < len(tokens):
        word = tokens[n].split("(", 1)[0]
        if word not in _OMP_DIRECTIVE_NAMES:
            break
        name_words.append(word)
        n += 1

    if "end" in name_words:
        return None, True

    if "do" in name_words:
        at = n - 1 - name_words[::-1].index("do")
        word, sep, rest = tokens[at].partition("(")
        tokens[at] = "for" + sep + rest
        clauses = parse_omp_clauses(" ".join(tokens))
        return render_omp_clauses(clauses), True

    clauses = parse_omp_clauses(text)
    return render_omp_clauses(clauses), (
        all(w in _OMP_SAME_SPELLING for w in name_words) and bool(name_words)
    )


_REDUCTION_CLAUSE_KEYWORDS = ("reduction", "task_reduction", "in_reduction")
_STRUCTURED_LIST_CLAUSES = ("shared", "private", "firstprivate", "lastprivate")


def _parse_reduction_spec(content: str) -> tuple[str, str, tuple[str, ...]] | None:
    """Parse a reduction clause body into ``(modifier, operator, items)``."""
    m_inscan = re.match(r"\s*(inscan)\s*,", content, re.IGNORECASE)
    modifier = m_inscan.group(1).lower() if m_inscan is not None else ""
    body = content[m_inscan.end():] if m_inscan is not None else content
    depth = 0
    colon = -1
    for idx, ch in enumerate(body):
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif ch == ":" and depth == 0:
            colon = idx
            break
    if colon < 0:
        return None
    op_raw = body[:colon].strip()
    if not op_raw:
        return None
    op = _OMP_REDUCTION_OPERATORS.get(op_raw.lower(), op_raw)
    items = tuple(
        item.strip()
        for item in _split_top_level_comma_items(body[colon + 1:])
        if item.strip()
    )
    if not items:
        return None
    return modifier, op, items


def _dedupe_preserve_order(items: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        item = raw.strip()
        if not item:
            continue
        key = " ".join(item.split()).lower()
        if key not in seen:
            seen.add(key)
            out.append(item)
    return tuple(out)


def parse_omp_clauses(c_payload: str) -> CppOmpClauseSet:
    """Parse a C/C++ OpenMP pragma payload into a structured ``CppOmpClauseSet``.

    Structured slots cover ``default``, ``shared``, ``private``,
    ``firstprivate``, ``lastprivate``, and ``reduction`` / ``task_reduction`` /
    ``in_reduction``.  Every unmigrated or malformed clause is kept verbatim in
    ``extra_clauses`` so nothing is silently dropped.
    """
    text = c_payload.strip()
    if not text:
        return CppOmpClauseSet()
    allowed = _OMP_DIRECTIVE_NAMES | {"for"}
    construct_tokens: list[str] = []
    idx = 0
    n = len(text)
    while idx < n:
        while idx < n and text[idx].isspace():
            idx += 1
        if idx >= n:
            break
        end = idx
        depth = 0
        while end < n:
            ch = text[end]
            if ch == "(":
                depth += 1
            elif ch == ")" and depth > 0:
                depth -= 1
            elif ch.isspace() and depth == 0:
                break
            end += 1
        tok = text[idx:end]
        head = tok.split("(", 1)[0].lower()
        if head in allowed:
            construct_tokens.append(tok)
            idx = end
        else:
            break

    default_val: str | None = None
    lists: dict[str, list[str]] = {k: [] for k in _STRUCTURED_LIST_CLAUSES}
    seen_lists: dict[str, set[str]] = {k: set() for k in _STRUCTURED_LIST_CLAUSES}
    reductions: list[CppOmpReductionClause] = []
    extra_clauses: list[str] = []
    order: list[tuple[str, int]] = []
    order_seen: set[tuple[str, int]] = set()

    def _mark_order(slot: str, slot_idx: int) -> None:
        key = (slot, slot_idx)
        if key not in order_seen:
            order_seen.add(key)
            order.append(key)

    while idx < n:
        while idx < n and (text[idx].isspace() or text[idx] == ","):
            idx += 1
        if idx >= n:
            break
        start = idx
        while idx < n and not text[idx].isspace() and text[idx] not in "(,":
            idx += 1
        kw = text[start:idx]
        ws_end = idx
        while ws_end < n and text[ws_end].isspace():
            ws_end += 1
        if ws_end < n and text[ws_end] == "(":
            open_idx = ws_end
            depth = 0
            k = open_idx
            while k < n:
                ch = text[k]
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            if depth != 0:
                extra_clauses.append(text[start:].strip())
                _mark_order("extra", len(extra_clauses) - 1)
                break
            raw_clause = text[start:k + 1]
            content = text[open_idx + 1:k]
            kw_lower = kw.lower()
            idx = k + 1
            if kw_lower == "default":
                val = content.strip().lower()
                if val in ("none", "shared", "firstprivate", "private"):
                    default_val = val
                    _mark_order("default", 0)
                else:
                    extra_clauses.append(raw_clause)
                    _mark_order("extra", len(extra_clauses) - 1)
            elif kw_lower in _STRUCTURED_LIST_CLAUSES:
                for raw_item in _split_top_level_comma_items(content):
                    item = raw_item.strip()
                    if not item:
                        continue
                    norm = " ".join(item.split()).lower()
                    if norm not in seen_lists[kw_lower]:
                        seen_lists[kw_lower].add(norm)
                        lists[kw_lower].append(item)
                if lists[kw_lower]:
                    _mark_order(kw_lower, 0)
            elif kw_lower in _REDUCTION_CLAUSE_KEYWORDS:
                parsed = _parse_reduction_spec(content)
                if parsed is None:
                    extra_clauses.append(raw_clause)
                    _mark_order("extra", len(extra_clauses) - 1)
                else:
                    modifier, op, items = parsed
                    red_idx = len(reductions)
                    reductions.append(CppOmpReductionClause(
                        kind=kw_lower,
                        modifier=modifier,
                        operator=op,
                        items=_dedupe_preserve_order(items),
                    ))
                    _mark_order("reduction", red_idx)
            else:
                extra_clauses.append(raw_clause)
                _mark_order("extra", len(extra_clauses) - 1)
        else:
            extra_clauses.append(kw)
            _mark_order("extra", len(extra_clauses) - 1)

    return CppOmpClauseSet(
        construct=" ".join(construct_tokens),
        default=default_val,
        shared=tuple(lists["shared"]),
        private=tuple(lists["private"]),
        firstprivate=tuple(lists["firstprivate"]),
        lastprivate=tuple(lists["lastprivate"]),
        reductions=tuple(reductions),
        extra_clauses=tuple(extra_clauses),
        order=tuple(order),
    )


def _ensure_clauses(stmt: CppOmpDirective) -> CppOmpClauseSet:
    if stmt.clauses is not None:
        return stmt.clauses
    return parse_omp_clauses(stmt.payload)


def _clause_item_base_lower(item: str) -> str:
    norm = " ".join(item.split()).lower()
    if "[" in norm:
        return norm.split("[", 1)[0].strip()
    return norm


def _explicit_clause_names_lower(clauses: CppOmpClauseSet) -> set[str]:
    """All items already given an explicit data-sharing attribute in *clauses*."""
    names: set[str] = set()
    for field_name in _STRUCTURED_LIST_CLAUSES:
        for item in getattr(clauses, field_name):
            norm = " ".join(item.split()).lower()
            if norm:
                names.add(norm)
    for red in clauses.reductions:
        for item in red.items:
            norm = " ".join(item.split()).lower()
            if norm:
                names.add(norm)
                names.add(_clause_item_base_lower(norm))
    extra_keywords = ("linear", "copyin", "copyprivate", *_REDUCTION_CLAUSE_KEYWORDS)
    for ex in clauses.extra_clauses:
        for kw, op, cl in _iter_clause_spans(ex, extra_keywords):
            content = ex[op + 1:cl]
            if kw in _REDUCTION_CLAUSE_KEYWORDS:
                parsed = _parse_reduction_clause_items(content)
                if parsed is None:
                    continue
                for token, _a, _b in parsed:
                    norm = " ".join(token.split()).lower()
                    names.add(norm)
                    names.add(_clause_item_base_lower(norm))
                continue
            for raw in _split_top_level_comma_items(content):
                item = raw.strip()
                if not item:
                    continue
                if kw == "linear":
                    item = item.split(":", 1)[0].strip()
                names.add(" ".join(item.split()).lower())
    return names


def _add_clause_items(
    clauses: CppOmpClauseSet,
    kind: str,
    names: Sequence[str],
) -> CppOmpClauseSet:
    """Add *names* to structured clause *kind*, avoiding duplicates and conflicts."""
    if not names or kind not in _STRUCTURED_LIST_CLAUSES:
        return clauses
    already = _explicit_clause_names_lower(clauses)
    extra: list[str] = []
    for raw in names:
        item = raw.strip()
        if not item:
            continue
        key = " ".join(item.split()).lower()
        if key not in already:
            already.add(key)
            extra.append(item)
    if not extra:
        return clauses
    current: tuple[str, ...] = getattr(clauses, kind)
    updated = current + tuple(sorted(extra))
    order = clauses.order
    if not current and (kind, 0) not in order:
        order = (*order, (kind, 0))
    if kind == "shared":
        return replace(clauses, shared=updated, order=order)
    if kind == "private":
        return replace(clauses, private=updated, order=order)
    if kind == "firstprivate":
        return replace(clauses, firstprivate=updated, order=order)
    return replace(clauses, lastprivate=updated, order=order)


def _iter_clause_spans(text: str, keywords: Sequence[str]) -> Iterator[tuple[str, int, int]]:
    """Yield ``(keyword, open_paren_index, close_paren_index)`` for each clause."""
    pattern = re.compile(r"\b(" + "|".join(keywords) + r")\s*\(", re.IGNORECASE)
    pos = 0
    while True:
        match = pattern.search(text, pos)
        if match is None:
            return
        open_idx = match.end() - 1
        depth = 0
        k = open_idx
        while k < len(text):
            ch = text[k]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        if depth != 0:
            return
        yield match.group(1).lower(), open_idx, k
        pos = k + 1


def _parse_reduction_clause_items(content: str) -> list[tuple[str, int, int]] | None:
    """Split a reduction clause's content into ``(item_token, start, end)`` spans.

    Offsets are relative to *content* and delimit the trimmed item text.  The
    operator and optional ``inscan,`` modifier are skipped: only the variable
    list items are returned.
    """
    body = content
    lead = 0
    m_inscan = re.match(r"\s*inscan\s*,", body, re.IGNORECASE)
    if m_inscan is not None:
        lead = m_inscan.end()
    depth = 0
    colon = -1
    for idx in range(len(body)):
        ch = body[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == ":" and depth == 0:
            colon = idx
            break
    if colon < 0:
        return None
    items_start = lead + colon + 1
    rest = body[items_start:]
    spans: list[tuple[int, int]] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(rest):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            spans.append((start, idx))
            start = idx + 1
    spans.append((start, len(rest)))
    items: list[tuple[str, int, int]] = []
    for a, b in spans:
        raw = rest[a:b]
        stripped = raw.strip()
        if not stripped:
            continue
        lead_ws = len(raw) - len(raw.lstrip())
        trail_ws = len(raw) - len(raw.rstrip())
        items.append((stripped.lower(), items_start + a + lead_ws, items_start + b - trail_ws))
    return items


_IDENTIFIER_RE = re.compile(r"^[A-Za-z_]\w*$")


def _entity_declared_name(program: "BoundProgram", entity_id: "EntityID") -> str:
    """Return the Fortran source name of *entity_id* from its declaration node."""
    from alforce.hir.bound_program import MissingBoundRecord
    from alforce.hir.semantic_builder import source_scalar_str

    if not program.has_entity(entity_id):
        return ""
    for decl in program.entity(entity_id).declarations:
        nid = decl.entity.declaration_node
        try:
            syn = program.node(nid).syntax.source
        except MissingBoundRecord:
            syn = None
        if syn is None:
            continue
        name = source_scalar_str(syn, "base_name") or source_scalar_str(syn, "name")
        if name:
            return name.strip().lower()
    return ""


def _entity_is_reducible_array(
    program: "BoundProgram",
    entity_id: "EntityID",
    arena: "GuardArena",
    guard: "GuardID",
) -> bool:
    """True when *entity_id* is an array DATA entity a packed reduction can view."""
    from alforce.hir.guards import Proof
    from alforce.hir.semantic_plans import ShapeForm, ShapeSpec
    from alforce.hir.semantic_values import (
        EntityKind,
        IntrinsicCategory,
        IntrinsicTypeExpr,
    )
    from alforce.lowering.bound_guards import guarded_case_value_or_none

    if entity_id.kind is not EntityKind.DATA:
        return False
    if not program.has_entity(entity_id):
        return False
    decls = program.entity(entity_id).declarations
    if not decls:
        return False
    decl = decls[0]
    for rc in decl.role.cases:
        if arena.satisfiable(arena.and_(guard, rc.guard)) is Proof.NO:
            continue
        role = rc.value
        if (
            role.parameter
            or role.pointer
            or role.component
            or role.external
            or role.statement_function
            or role.polymorphic
            or role.intrinsic
        ):
            return False
    shape = guarded_case_value_or_none(decl.shape, guard, arena)
    if not isinstance(shape, ShapeSpec) or not shape.dimensions:
        return False
    if any(fc.value is ShapeForm.ASSUMED_RANK for fc in shape.form.cases):
        return False
    type_expr = guarded_case_value_or_none(decl.type, guard, arena) if decl.type.cases else None
    if not isinstance(type_expr, IntrinsicTypeExpr):
        # Derived-type / polymorphic arrays have no packed-buffer view helper.
        return False
    if type_expr.category is IntrinsicCategory.CHARACTER:
        return False
    return True


def _resolve_entity_name_plan(
    program: "BoundProgram",
    entity_id: "EntityID",
    guard: "GuardID",
    arena: "GuardArena",
) -> "NamePlan | None":
    from alforce.hir.bound_program import MissingBoundRecord

    try:
        return program.name_for(entity_id, guard, arena)
    except (ValueError, MissingBoundRecord):
        try:
            return program.single_name_for(entity_id)
        except (ValueError, MissingBoundRecord):
            return None


def resolve_omp_array_reductions(
    program: "BoundProgram",
    arena: "GuardArena",
    node_id: "NodeID",
    state: "BoundLoweringState",
    payload: str,
) -> tuple[CppOmpArrayReduction, ...]:
    """Resolve reduction-clause arrays of *payload* in the current scope.

    Only a directive that opens a parallel region is eligible: its prologue
    and epilogue run in the enclosing (serial) context, where the packed
    buffer and its shared view are declared.  An orphaned ``do``/``for``
    directive inside an enclosing parallel region is left untouched.
    """
    words = _omp_construct_words(payload)
    if "end" in words or "parallel" not in words:
        return ()
    items: list[str] = []
    for _kw, op, cl in _iter_clause_spans(payload, _REDUCTION_CLAUSE_KEYWORDS):
        parsed = _parse_reduction_clause_items(payload[op + 1:cl])
        if parsed is None:
            continue
        for token, _a, _b in parsed:
            if _IDENTIFIER_RE.match(token) and token not in items:
                items.append(token)
    if not items:
        return ()
    scope = state.scope_id
    if scope is None:
        return ()
    guard = program.node(node_id).source_guard
    local_vars = state.local_vars or {}
    wanted = set(items)
    found: dict[str, str] = {}
    cur: ScopeID | None = scope
    while cur is not None and len(found) < len(wanted):
        for ent in program.entities_in_scope(cur):
            if len(found) >= len(wanted):
                break
            eid = ent.entity_id
            name = _entity_declared_name(program, eid)
            if name not in wanted or name in found or name in local_vars:
                continue
            if not _entity_is_reducible_array(program, eid, arena, guard):
                continue
            np = _resolve_entity_name_plan(program, eid, guard, arena)
            if np is None or np.module_name:
                continue
            var_name = np.emitted_name
            if not var_name or not _IDENTIFIER_RE.match(var_name):
                continue
            found[name] = var_name
        cur = cur.parent
    if not found:
        return ()
    result: list[CppOmpArrayReduction] = []
    for token in items:
        resolved_name = found.get(token)
        if resolved_name is None:
            continue
        state.omp_tmp_counter += 1
        prefix = f"_f2c_omp_{resolved_name}_{state.omp_tmp_counter}"
        result.append(CppOmpArrayReduction(
            source_name=token,
            var_name=resolved_name,
            prefix=prefix,
        ))
    return tuple(result)


def _private_array_cpp_type(
    program: "BoundProgram",
    entity_id: "EntityID",
    arena: "GuardArena",
    guard: "GuardID",
    int_width: int,
    real_width: int,
) -> "tuple[CppArrayType, bool] | None":
    """Return ``(cpp_type, is_allocatable)`` for a local private array needing a helper.

    Covers:
    - local ALLOCATABLE arrays (``fortran_array`` descriptors, ``is_allocatable=True``), and
    - local runtime-sized automatic arrays (``f2c::arr``, ``is_allocatable=False``).
    """
    from alforce.cpp_ir.cpp_types import CppArrayType
    from alforce.hir.guards import Proof
    from alforce.hir.semantic_plans import ShapeForm, ShapeSpec
    from alforce.hir.semantic_values import EntityKind
    from alforce.lowering.bound_array import decl_cpp_type
    from alforce.lowering.bound_guards import guarded_case_value_or_none
    from alforce.type_mapping import _array_shape_is_compile_time

    if entity_id.kind is not EntityKind.DATA:
        return None
    if not program.has_entity(entity_id):
        return None
    decls = program.entity(entity_id).declarations
    if not decls:
        return None
    decl = decls[0]
    role = None
    is_alloc: bool | None = None
    for rc in decl.role.cases:
        if arena.satisfiable(arena.and_(guard, rc.guard)) is Proof.NO:
            continue
        rc_role = rc.value
        if (
            rc_role.pointer
            or rc_role.parameter
            or rc_role.component
            or rc_role.dummy
            or rc_role.external
            or rc_role.statement_function
            or rc_role.polymorphic
            or rc_role.intrinsic
        ):
            return None
        if is_alloc is None:
            is_alloc = bool(rc_role.allocatable)
        elif is_alloc != bool(rc_role.allocatable):
            return None
        if role is None:
            role = rc_role
    if role is None or is_alloc is None:
        return None
    shape = guarded_case_value_or_none(decl.shape, guard, arena)
    if not isinstance(shape, ShapeSpec) or not shape.dimensions:
        return None
    if any(fc.value is ShapeForm.ASSUMED_RANK for fc in shape.form.cases):
        return None
    if is_alloc:
        if not any(fc.value is ShapeForm.DEFERRED_SHAPE for fc in shape.form.cases):
            return None
    else:
        if not shape.form.cases or any(
            fc.value is not ShapeForm.EXPLICIT_SHAPE for fc in shape.form.cases
        ):
            return None
    type_expr = guarded_case_value_or_none(decl.type, guard, arena) if decl.type.cases else None
    if type_expr is None:
        return None
    cpp_t = decl_cpp_type(type_expr, shape, role, int_width, real_width, program=program)
    if not isinstance(cpp_t, CppArrayType):
        return None
    if is_alloc:
        if cpp_t.owning_descriptor:
            return (cpp_t, True)
        return None
    if (
        cpp_t.owning_descriptor
        or cpp_t.is_c_array
        or cpp_t.is_assumed_size
        or cpp_t.is_assumed_shape
        or cpp_t.is_assumed_rank
        or cpp_t.is_cray_pointee
        or cpp_t.view_base
        or _array_shape_is_compile_time(cpp_t)
    ):
        return None
    return (cpp_t, False)


def resolve_omp_private_arrays(
    program: "BoundProgram",
    arena: "GuardArena",
    node_id: "NodeID",
    state: "BoundLoweringState",
    payload: str,
    int_width: int,
    real_width: int,
) -> tuple[CppOmpPrivateArray, ...]:
    """Resolve local array items in *payload*'s ``private(...)`` clauses.

    OpenMP Fortran semantics for a private list item: the construct creates
    a new list item per implicit task; an ALLOCATABLE item that is allocated
    on entry is allocated in the new item with the same bounds (the value is
    undefined), an unallocated one stays unallocated (OpenMP 5.2 §2.21.3.5),
    and a runtime-sized automatic array preserves its entry-time bounds.
    Default-constructing either a ``fortran_array`` descriptor or an
    ``f2c::arr`` leaves it empty, so the lowering wraps each such item in a
    ``firstprivate`` helper whose per-thread copy allocates fresh storage
    with the prototype's bounds.
    """
    words = _omp_construct_words(payload)
    if "end" in words:
        return ()
    items: list[str] = []
    for _kw, op, cl in _iter_clause_spans(payload, ("private",)):
        for part in payload[op + 1:cl].split(","):
            tok = part.strip().lower()
            if _IDENTIFIER_RE.match(tok) and tok not in items:
                items.append(tok)
    if not items:
        return ()
    scope = state.scope_id
    if scope is None:
        return ()
    guard = program.node(node_id).source_guard
    local_vars = state.local_vars or {}
    wanted = set(items)
    found: dict[str, tuple[str, str]] = {}
    cur: ScopeID | None = scope
    while cur is not None and len(found) < len(wanted):
        for ent in program.entities_in_scope(cur):
            if len(found) >= len(wanted):
                break
            eid = ent.entity_id
            name = _entity_declared_name(program, eid)
            if name not in wanted or name in found or name in local_vars:
                continue
            spec = _private_array_cpp_type(
                program, eid, arena, guard, int_width, real_width,
            )
            if spec is None:
                continue
            cpp_t, is_alloc = spec
            np = _resolve_entity_name_plan(program, eid, guard, arena)
            if np is None or np.module_name:
                continue
            var_name = np.emitted_name
            if not var_name or not _IDENTIFIER_RE.match(var_name):
                continue
            from alforce.abi.names import (
                omp_private_array_type_name,
                omp_private_auto_array_type_name,
            )
            from alforce.abi.types import descriptor_element_name

            type_name_fn = (
                omp_private_array_type_name
                if is_alloc
                else omp_private_auto_array_type_name
            )
            found[name] = (
                var_name,
                type_name_fn(
                    descriptor_element_name(cpp_t), len(cpp_t.extents),
                ),
            )
        cur = cur.parent
    if not found:
        return ()
    result: list[CppOmpPrivateArray] = []
    for token in items:
        resolved = found.get(token)
        if resolved is None:
            continue
        var_name, type_name = resolved
        state.omp_tmp_counter += 1
        prefix = f"_f2c_omp_priv_{var_name}_{state.omp_tmp_counter}"
        result.append(CppOmpPrivateArray(
            source_name=token,
            var_name=var_name,
            prefix=prefix,
            type_name=type_name,
        ))
    return tuple(result)


def _rewrite_omp_array_reduction_clauses(
    clauses: CppOmpClauseSet,
    specs: Sequence[CppOmpArrayReduction],
) -> CppOmpClauseSet:
    """Structurally rewrite reduced array items into packed array-section reductions."""
    token_to_prefix: dict[str, str] = {}
    for spec in specs:
        for tok in (
            spec.source_name.lower(),
            spec.var_name.lower(),
            _safe_ident(spec.source_name.lower()),
        ):
            if tok:
                token_to_prefix.setdefault(tok, spec.prefix)
    new_reductions: list[CppOmpReductionClause] = []
    for red in clauses.reductions:
        new_items: list[str] = []
        for item in red.items:
            prefix = token_to_prefix.get(item.strip().lower())
            if prefix is not None:
                new_items.append(f"{prefix}_p[0:{prefix}_len]")
            else:
                new_items.append(item)
        new_reductions.append(replace(red, items=tuple(new_items)))
    updated = replace(clauses, reductions=tuple(new_reductions))
    extra: list[str] = []
    for spec in specs:
        extra.append(f"{spec.prefix}_proto")
        extra.append(f"{spec.prefix}_len")
    return _add_clause_items(updated, "shared", extra)


def _omp_array_reduction_prologue(
    specs: Sequence[CppOmpArrayReduction],
) -> list[CppStatement]:
    stmts: list[CppStatement] = []
    for spec in specs:
        proto = f"{spec.prefix}_proto"
        buf = f"{spec.prefix}_buf"
        ptr = f"{spec.prefix}_p"
        length = f"{spec.prefix}_len"
        stmts.append(CppVarDecl(
            name=proto,
            type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
            init_expr=CppVariableRef(name=spec.var_name),
        ))
        stmts.append(CppVarDecl(
            name=buf,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(
                name=omp_array_reduction_pack_fn_name(),
                args=[CppVariableRef(name=proto)],
            ),
        ))
        stmts.append(CppVarDecl(
            name=ptr,
            type=CppPointerType(pointee_type=CppFundamentalType("auto", 0)),
            init_expr=CppMethodCall(
                target=CppVariableRef(name=buf),
                method="data",
                args=[],
            ),
        ))
        stmts.append(CppVarDecl(
            name=length,
            type=CppFundamentalType("long long", 8),
            is_const=True,
            init_expr=CppStaticCast(
                target_type="long long",
                inner=CppMethodCall(
                    target=CppVariableRef(name=buf),
                    method="size",
                    args=[],
                ),
            ),
        ))
    return stmts


def _omp_array_reduction_shadows(
    specs: Sequence[CppOmpArrayReduction],
) -> list[CppStatement]:
    return [
        CppVarDecl(
            name=spec.var_name,
            type=CppFundamentalType("auto", 0),
            is_shadow=True,
            init_expr=CppFunctionCall(
                name=omp_array_reduction_view_fn_name(),
                args=[
                    CppVariableRef(name=f"{spec.prefix}_proto"),
                    CppVariableRef(name=f"{spec.prefix}_p"),
                ],
            ),
        )
        for spec in specs
    ]


def _omp_array_reduction_epilogue(
    specs: Sequence[CppOmpArrayReduction],
) -> list[CppStatement]:
    return [
        CppExprStmt(expr_obj=CppFunctionCall(
            name=omp_array_reduction_unpack_fn_name(),
            args=[
                CppVariableRef(name=spec.var_name),
                CppVariableRef(name=f"{spec.prefix}_buf"),
            ],
        ))
        for spec in specs
    ]


def _expand_omp_stmt_children(
    stmt: object,
    expand: Callable[[list[CppStatement]], list[CppStatement]] | None = None,
) -> None:
    fn = expand if expand is not None else _expand_omp_array_reductions
    if isinstance(stmt, (CppPreprocessorArm, CppCase, CppElsewhere)):
        stmt.body = fn(stmt.body)
        return
    for attr in cpp_stmt_body_attrs(stmt):
        children = getattr(stmt, attr, None)
        if not children:
            continue
        if attr == "arms":
            for arm in children:
                arm.body = fn(arm.body)
        elif attr == "cases":
            for case in children:
                if hasattr(case, "body"):
                    case.body = fn(case.body)
        else:
            setattr(stmt, attr, fn(children))


def _expand_omp_array_reductions(stmts: list[CppStatement]) -> list[CppStatement]:
    """Expand array reductions into pack/view/unpack around their construct."""
    result: list[CppStatement] = []
    i = 0
    n = len(stmts)
    while i < n:
        st = stmts[i]
        if isinstance(st, CppOmpDirective) and st.array_reductions:
            j = i + 1
            while j < n and isinstance(stmts[j], CppOmpDirective):
                j += 1
            if j < n and not any(
                isinstance(m, CppOmpDirective) and m.array_reductions
                for m in stmts[i + 1:j]
            ):
                target = stmts[j]
                middle = stmts[i + 1:j]
                specs = st.array_reductions
                new_clauses = _rewrite_omp_array_reduction_clauses(_ensure_clauses(st), specs)
                new_dir = replace(
                    st,
                    clauses=new_clauses,
                    payload=render_omp_clauses(new_clauses),
                    array_reductions=(),
                )
                prologue = _omp_array_reduction_prologue(specs)
                shadows = _omp_array_reduction_shadows(specs)
                epilogue = _omp_array_reduction_epilogue(specs)
                result.extend(prologue)
                result.append(new_dir)
                result.extend(middle)
                if isinstance(target, CppFor):
                    target.body = _expand_omp_array_reductions([*shadows, *target.body])
                    result.append(target)
                elif isinstance(target, CppCompound):
                    target.stmts = _expand_omp_array_reductions([*shadows, *target.stmts])
                    result.append(target)
                else:
                    result.append(CppCompound(stmts=[*shadows, target]))
                result.extend(epilogue)
                i = j + 1
                continue
        _expand_omp_stmt_children(st)
        result.append(st)
        i += 1
    return result


def _omp_private_array_prologue(
    specs: Sequence[CppOmpPrivateArray],
) -> list[CppStatement]:
    return [
        CppVarDecl(
            name=spec.prefix,
            type=CppNamedType(name=spec.type_name),
            init_expr=CppVariableRef(name=spec.var_name),
        )
        for spec in specs
    ]


def _omp_private_array_shadows(
    specs: Sequence[CppOmpPrivateArray],
) -> list[CppStatement]:
    return [
        CppVarDecl(
            name=spec.var_name,
            type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
            is_shadow=True,
            init_expr=CppMethodCall(
                target=CppVariableRef(name=spec.prefix),
                method="get",
                args=[],
            ),
        )
        for spec in specs
    ]


def _expand_omp_private_arrays(stmts: list[CppStatement]) -> list[CppStatement]:
    """Expand private allocatable arrays into per-thread ``firstprivate`` helpers.

    The pragma keeps the Fortran ``private`` item; a prototype helper is
    constructed before the construct, named ``firstprivate`` so OpenMP
    copy-constructs it once per implicit task, and the name is shadowed in
    the construct's body by a reference to the helper's allocated descriptor.
    """
    result: list[CppStatement] = []
    i = 0
    n = len(stmts)
    while i < n:
        st = stmts[i]
        if isinstance(st, CppOmpDirective) and st.private_arrays:
            j = i + 1
            while j < n and isinstance(stmts[j], CppOmpDirective):
                j += 1
            if j < n and not any(
                isinstance(m, CppOmpDirective)
                and (m.private_arrays or m.array_reductions)
                for m in stmts[i + 1:j]
            ):
                target = stmts[j]
                middle = stmts[i + 1:j]
                specs = st.private_arrays
                new_clauses = _add_clause_items(
                    _ensure_clauses(st),
                    "firstprivate",
                    [spec.prefix for spec in specs],
                )
                new_dir = replace(
                    st,
                    clauses=new_clauses,
                    payload=render_omp_clauses(new_clauses),
                    private_arrays=(),
                )
                prologue = _omp_private_array_prologue(specs)
                shadows = _omp_private_array_shadows(specs)
                result.extend(prologue)
                result.append(new_dir)
                result.extend(middle)
                if isinstance(target, CppFor):
                    target.body = _expand_omp_private_arrays([*shadows, *target.body])
                    result.append(target)
                elif isinstance(target, CppCompound):
                    target.stmts = _expand_omp_private_arrays([*shadows, *target.stmts])
                    result.append(target)
                else:
                    result.append(CppCompound(stmts=[*shadows, target]))
                i = j + 1
                continue
        _expand_omp_stmt_children(st, _expand_omp_private_arrays)
        result.append(st)
        i += 1
    return result


def resolve_omp_scope_names(
    program: "BoundProgram",
    arena: "GuardArena",
    node_id: "NodeID",
    state: "BoundLoweringState",
) -> dict[str, str]:
    """Build a lowercase Fortran-name -> emitted C++ identifier map for OMP clauses.

    Consults ``NamePlan.emitted_name`` for ``DATA`` entities visible in the
    enclosing scope chain (so intrinsic-name escaping and unique-suffix
    disambiguation match the procedure body) and layers ``state.local_vars``
    shadows on top.
    """
    from alforce.hir.semantic_values import EntityKind

    names: dict[str, str] = {}
    scope = state.scope_id
    if scope is not None:
        guard = program.node(node_id).source_guard
        cur: ScopeID | None = scope
        while cur is not None:
            for ent in program.entities_in_scope(cur):
                eid = ent.entity_id
                if eid.kind is not EntityKind.DATA:
                    continue
                name = _entity_declared_name(program, eid)
                if not name or name in names:
                    continue
                np = _resolve_entity_name_plan(program, eid, guard, arena)
                if np is None or np.module_name:
                    continue
                emitted = np.emitted_name
                if emitted and _IDENTIFIER_RE.match(emitted):
                    names[name] = emitted
            cur = cur.parent
    if state.local_vars:
        for raw, mapped in state.local_vars.items():
            key = raw.lower()
            if mapped and _IDENTIFIER_RE.match(mapped):
                names[key] = mapped
    return names


def is_omp_function_directive(stmt: CppStatement) -> bool:
    """Return True for OpenMP declarative pragmas that attach to a function.

    In C/C++, ``#pragma omp declare simd`` must immediately precede a function
    declaration or definition rather than appearing inside its body.
    """
    return (
        isinstance(stmt, CppOmpDirective)
        and _omp_construct_words(stmt.payload)[:2] == ("declare", "simd")
    )


def extract_function_omp_directives(
    stmts: Sequence[CppStatement],
) -> tuple[list[CppOmpDirective], list[CppStatement]]:
    """Split function-level OpenMP directives out of *stmts*."""
    fn_dirs: list[CppOmpDirective] = []
    rest: list[CppStatement] = []
    for st in stmts:
        if isinstance(st, CppOmpDirective) and is_omp_function_directive(st):
            fn_dirs.append(st)
        else:
            rest.append(st)
    return fn_dirs, rest


def lower_omp_directive(
    payload: str,
    array_reductions: Sequence[CppOmpArrayReduction] = (),
    private_arrays: Sequence[CppOmpPrivateArray] = (),
    name_map: Mapping[str, str] | None = None,
) -> list[CppStatement]:
    """Lower an OpenMP sentinel directive payload into ``CppOmpDirective`` nodes."""
    words = _omp_construct_words(payload)
    if len(words) >= 2 and words[0] == "end":
        end_words = words[1:]
        if not (set(end_words) & _OMP_LOOP_NAMES):
            return [_CppOmpEndMarker(construct=end_words)]
        return []
    c_payload, mapped = omp_payload_to_c(payload, name_map=name_map)
    if c_payload is None:
        return []
    clauses = parse_omp_clauses(c_payload)
    return [CppOmpDirective(
        payload=render_omp_clauses(clauses),
        mapped=mapped,
        clauses=clauses,
        array_reductions=tuple(array_reductions),
        private_arrays=tuple(private_arrays),
    )]


def _insert_before_last_loop(
    pragmas: list[CppStatement],
    stmt: CppStatement,
) -> list[CppStatement] | None:
    if isinstance(stmt, (CppFor, CppWhile, CppForallStmt)):
        return [*pragmas, stmt]
    if isinstance(stmt, CppCompound):
        for idx in range(len(stmt.stmts) - 1, -1, -1):
            inner = _insert_before_last_loop(pragmas, stmt.stmts[idx])
            if inner is not None:
                if isinstance(stmt.stmts[idx], (CppFor, CppWhile, CppForallStmt)):
                    insert_at = idx
                    while insert_at > 0 and isinstance(stmt.stmts[insert_at - 1], CppOmpDirective):
                        insert_at -= 1
                    stmt.stmts = [
                        *stmt.stmts[:insert_at],
                        *pragmas,
                        *stmt.stmts[insert_at:idx],
                        stmt.stmts[idx],
                        *stmt.stmts[idx + 1:],
                    ]
                else:
                    stmt.stmts = [*stmt.stmts[:idx], *inner, *stmt.stmts[idx + 1:]]
                return [stmt]
    return None


def _find_single_loop_insert_idx(body: list[CppStatement]) -> int | None:
    """If *body* executes a single loop (with only prelude/preproc/omp around it), return insert index."""
    loop_idx = -1
    for idx, s in enumerate(body):
        if isinstance(s, (CppFor, CppWhile, CppForallStmt)):
            if loop_idx >= 0:
                return None
            loop_idx = idx
        elif isinstance(s, CppPreprocDirective):
            continue
        elif loop_idx < 0 and (_is_loop_prelude_stmt(s) or isinstance(s, CppOmpDirective)):
            continue
        else:
            return None
    if loop_idx < 0:
        return None
    insert_at = loop_idx
    while insert_at > 0 and isinstance(body[insert_at - 1], CppOmpDirective):
        insert_at -= 1
    return insert_at


def _is_loop_prelude_stmt(stmt: CppStatement) -> bool:
    """Return True for DoLoop hoisted bound/step declarations and assignments."""
    if isinstance(stmt, CppVarDecl):
        return True
    if isinstance(stmt, CppExprStmt) and isinstance(stmt.expr_obj, CppBinaryOp) and stmt.expr_obj.op == " = ":
        lhs = stmt.expr_obj.left
        if isinstance(lhs, CppVariableRef) and lhs.name.startswith("_do_"):
            return True
    return False


def _extract_omp_choice(choice: CppPreprocessorChoice) -> tuple[str, list[CppStatement]]:
    """Classify a preprocessor choice wrapping OpenMP directives."""
    if all(not arm.body for arm in choice.arms):
        return "empty", []
    if all(isinstance(s, (CppOmpDirective, _CppOmpEndMarker)) for arm in choice.arms for s in arm.body):
        if (
            choice.arms
            and _OPENMP_GUARD_RE.match(choice.arms[0].directive.strip())
            and all(not arm.body for arm in choice.arms[1:])
        ):
            return "unwrap", list(choice.arms[0].body)
        filtered = CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(
                    directive=arm.directive,
                    body=[s for s in arm.body if not isinstance(s, _CppOmpEndMarker)],
                )
                for arm in choice.arms
            ],
            end_directive=choice.end_directive,
        )
        if all(not arm.body for arm in filtered.arms):
            return "empty", []
        return "choice", [filtered]
    return "other", []


@dataclass(frozen=True)
class OmpEntitySymbol:
    """Mapping from a Fortran entity identity to its emitted C++ name and category."""

    entity_id: "EntityID"
    fortran_name: str
    cpp_name: str
    category: str  # "parameter" | "dummy_procedure" | "variable"
    abi_companions: tuple[str, ...] = ()


@dataclass(frozen=True)
class OmpScopeContext:
    """Scope-wide symbol classification used by OpenMP data-sharing resolution."""

    symbols_by_cpp_lower: Mapping[str, OmpEntitySymbol] = field(default_factory=dict)
    symbols_by_entity: Mapping["EntityID", OmpEntitySymbol] = field(default_factory=dict)
    constant_names: frozenset[str] = frozenset()
    dummy_proc_names: frozenset[str] = frozenset()
    abi_companions: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


_OMP_UNIT_SYMBOLS_CACHE: dict[tuple[object, object, object], OmpScopeContext] = {}
_COLLAPSE_RE = re.compile(r"\bcollapse\s*\(\s*(\d+)\s*\)", re.IGNORECASE)
_OMP_RUNTIME_PREFIXES = (
    RUNTIME_NAMESPACE_PREFIX, "std::", "omp_", "F2C_ABI_PROC(", "_f2c_omp_",
)


def _scope_unit_node(scope_id: "ScopeID | None") -> "NodeID | None":
    """Return the owner node of the program unit enclosing *scope_id*."""
    from alforce.hir.semantic_values import ScopeKind

    cur: "ScopeID | None" = scope_id
    unit_kinds = (
        ScopeKind.PROCEDURE, ScopeKind.PROGRAM, ScopeKind.MODULE,
        ScopeKind.SUBMODULE, ScopeKind.BLOCK_DATA,
    )
    while cur is not None:
        if cur.kind in unit_kinds:
            return cur.owner_node
        cur = cur.parent
    return None


def _is_dummy_procedure_entity(eid: "EntityID", roles: Sequence["Role"]) -> bool:
    """True for a non-pointer Fortran dummy procedure (not a variable)."""
    from alforce.hir.semantic_values import EntityKind

    return (
        all(role.dummy for role in roles)
        and not any(role.pointer for role in roles)
        and (
            eid.kind is EntityKind.PROCEDURE
            or all(role.external for role in roles)
        )
    )


def _build_unit_scope_context(
    program: "BoundProgram",
    scope_id: "ScopeID | None",
) -> OmpScopeContext:
    """Build and cache entity-to-C++ symbol classification for *scope_id*'s unit."""
    if scope_id is None:
        return OmpScopeContext()
    unit_node = _scope_unit_node(scope_id)
    if unit_node is None:
        return OmpScopeContext()
    key = (program.compilation_id, unit_node, scope_id)
    cached = _OMP_UNIT_SYMBOLS_CACHE.get(key)
    if cached is not None:
        return cached

    from alforce.abi.target import DEFAULT_TARGET
    from alforce.hir.bound_program import MissingBoundRecord
    from alforce.hir.semantic_values import EntityKind, ScopeKind
    from alforce.lowering._expr_helpers import local_mod_param_array_eids

    local_mpa = local_mod_param_array_eids(program)
    owner_path = unit_node.structural_path[2:]
    unit_file = unit_node.origin.file_id
    param_names: set[str] = set()
    dummy_proc_names: set[str] = set()
    var_names: set[str] = set()
    symbols_by_cpp_lower: dict[str, OmpEntitySymbol] = {}
    symbols_by_entity: dict[EntityID, OmpEntitySymbol] = {}

    def _record_entity(eid: "EntityID", category: str) -> None:
        try:
            plans = program.names_for(eid)
        except MissingBoundRecord:
            return
        fname = _entity_declared_name(program, eid)
        for plan in plans:
            if not plan.emitted_name:
                continue
            if plan.module_name and eid not in local_mpa and category == "parameter":
                cpp_name = DEFAULT_TARGET.module_symbol(
                    plan.module_name, plan.emitted_name,
                )
            elif plan.module_name and eid not in local_mpa:
                cpp_name = DEFAULT_TARGET.module_symbol(
                    plan.module_name, plan.emitted_name,
                )
            else:
                cpp_name = plan.emitted_name.lower()
            cpp_lower = cpp_name.lower()
            sym = OmpEntitySymbol(
                entity_id=eid,
                fortran_name=fname,
                cpp_name=cpp_name,
                category=category,
            )
            symbols_by_entity.setdefault(eid, sym)
            prev = symbols_by_cpp_lower.get(cpp_lower)
            if prev is None or (prev.category != "variable" and category == "variable"):
                symbols_by_cpp_lower[cpp_lower] = sym
            if category == "parameter":
                param_names.add(cpp_lower)
            elif category == "dummy_procedure":
                dummy_proc_names.add(cpp_lower)
            else:
                var_names.add(cpp_lower)

    from alforce.lowering._stmt_decls import _program_ref_index

    refs_by_file = _program_ref_index(program)[1]
    for rid, ref in refs_by_file.get(unit_file, ()):
        nid = rid.node_id
        r_sp = nid.structural_path
        if len(r_sp) < 2 + len(owner_path):
            continue
        if r_sp[2:2 + len(owner_path)] != owner_path:
            continue
        if "contains" in r_sp[2 + len(owner_path):]:
            continue
        for tcase in ref.targets.cases:
            eid = tcase.value
            if eid.kind is not EntityKind.DATA or not program.has_entity(eid):
                continue
            ent = program.entity(eid)
            if not ent.declarations:
                continue
            roles = [
                rc.value
                for decl in ent.declarations
                for rc in decl.role.cases
            ]
            if not roles:
                continue
            if eid.scope.kind is ScopeKind.BLOCK:
                continue
            if all(role.parameter for role in roles):
                _record_entity(eid, "parameter")
            elif _is_dummy_procedure_entity(eid, roles):
                _record_entity(eid, "dummy_procedure")
            else:
                _record_entity(eid, "variable")

    cur_scope: ScopeID | None = scope_id
    while cur_scope is not None:
        if cur_scope.kind in (ScopeKind.PROCEDURE, ScopeKind.PROGRAM, ScopeKind.BLOCK):
            for ent in program.entities_in_scope(cur_scope):
                eid = ent.entity_id
                if not ent.declarations:
                    continue
                roles = [
                    rc.value
                    for decl in ent.declarations
                    for rc in decl.role.cases
                ]
                if not roles:
                    continue
                if _is_dummy_procedure_entity(eid, roles):
                    _record_entity(eid, "dummy_procedure")
                elif eid.kind is EntityKind.DATA and all(role.parameter for role in roles):
                    if cur_scope.kind is ScopeKind.BLOCK:
                        _record_entity(eid, "parameter")
                elif eid.kind is EntityKind.DATA:
                    _record_entity(eid, "variable")
        cur_scope = cur_scope.parent

    # Shadowing safety: any C++ base also emitted for a variable stays a variable.
    safe_constants = frozenset(param_names - var_names)
    safe_dummy_procs = frozenset(dummy_proc_names - var_names)
    result = OmpScopeContext(
        symbols_by_cpp_lower=symbols_by_cpp_lower,
        symbols_by_entity=symbols_by_entity,
        constant_names=safe_constants,
        dummy_proc_names=safe_dummy_procs,
        abi_companions={},
    )
    if len(_OMP_UNIT_SYMBOLS_CACHE) > 2048:
        _OMP_UNIT_SYMBOLS_CACHE.clear()
    _OMP_UNIT_SYMBOLS_CACHE[key] = result
    return result


def build_omp_scope_context(
    program: "BoundProgram",
    scope_id: "ScopeID | None",
    optional_bindings: "OptionalBindings | None" = None,
) -> OmpScopeContext:
    """Build an ``OmpScopeContext`` combining unit symbols and ABI companions."""
    base = _build_unit_scope_context(program, scope_id)
    companions = omp_abi_companions(program, optional_bindings)
    if not companions:
        return base
    updated_by_cpp = {
        k: replace(sym, abi_companions=companions.get(k, ()))
        if k in companions
        else sym
        for k, sym in base.symbols_by_cpp_lower.items()
    }
    updated_by_eid = {
        eid: updated_by_cpp.get(sym.cpp_name.lower(), sym)
        for eid, sym in base.symbols_by_entity.items()
    }
    return replace(
        base,
        symbols_by_cpp_lower=updated_by_cpp,
        symbols_by_entity=updated_by_eid,
        abi_companions=companions,
    )


def omp_constant_names_for_scope(
    program: "BoundProgram",
    scope_id: "ScopeID | None",
) -> frozenset[str]:
    """C++ reference bases of non-variable entities referenced in *scope_id*'s unit."""
    ctx = _build_unit_scope_context(program, scope_id)
    return ctx.constant_names | ctx.dummy_proc_names


_OMP_PRIVATE_ENTITY_CACHE: dict[tuple[object, object], frozenset["EntityID"]] = {}


def _omp_scope_indexes(
    program: "BoundProgram",
) -> "tuple[dict[NodeID, ScopeID], dict[ScopeID | None, list[ScopeID]]]":
    """Return cached (unit_scopes_by_node, child_scopes_by_parent) for *program*."""
    def _build() -> "tuple[dict[NodeID, ScopeID], dict[ScopeID | None, list[ScopeID]]]":
        from alforce.hir.semantic_values import ScopeKind

        unit_kinds = (
            ScopeKind.PROCEDURE, ScopeKind.PROGRAM, ScopeKind.MODULE,
            ScopeKind.SUBMODULE, ScopeKind.BLOCK_DATA,
        )
        unit_scopes: dict[NodeID, ScopeID] = {}
        seen_scopes: set[ScopeID] = set()
        children_by_parent: dict[ScopeID | None, list[ScopeID]] = {}
        for ent in program.entities:
            sc = ent.entity_id.scope
            if sc.kind in unit_kinds and sc.owner_node not in unit_scopes:
                unit_scopes[sc.owner_node] = sc
            cur: ScopeID | None = sc
            while cur is not None and cur not in seen_scopes:
                seen_scopes.add(cur)
                children_by_parent.setdefault(cur.parent, []).append(cur)
                cur = cur.parent
        return (unit_scopes, children_by_parent)

    return program.cached_analysis("_omp_scope_indexes", _build)


def _omp_unit_scopes(program: "BoundProgram") -> "dict[NodeID, ScopeID]":
    """Map each program-unit owner node to its ScopeID."""
    return _omp_scope_indexes(program)[0]


def _omp_unit_private_tokens(
    program: "BoundProgram",
    unit_scope: "ScopeID",
) -> frozenset[str]:
    """Lowercased identifiers named in ``private(...)`` clauses of a unit's directives."""
    from alforce.hir.bound_program import MissingBoundRecord
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.source_model import (
        SourceNode,
        SourceSyntaxClass,
        SourceUnitBodySyntax,
        iter_source_nested_stmt_ids,
    )

    unit_node = program.node(unit_scope.owner_node)
    body = source_single_field(unit_node.syntax.source, "body")
    if not isinstance(body, SourceUnitBodySyntax):
        return frozenset()

    def _get_node(nid: "NodeID") -> SourceNode | None:
        try:
            return program.node(nid).syntax.source
        except MissingBoundRecord:
            return None

    tokens: set[str] = set()
    for item in body.source_order:
        for nid in iter_source_nested_stmt_ids(item.child, _get_node):
            try:
                syn = program.node(nid).syntax.source
            except MissingBoundRecord:
                continue
            if syn.syntax_class is not SourceSyntaxClass.OMPDIRECTIVE:
                continue
            payload = source_scalar_str(syn, "payload")
            words = _omp_construct_words(payload)
            if "end" in words:
                continue
            for _kw, op, cl in _iter_clause_spans(payload, ("private",)):
                for part in payload[op + 1:cl].split(","):
                    tok = part.strip().lower()
                    if _IDENTIFIER_RE.match(tok):
                        tokens.add(tok)
    return frozenset(tokens)


def _scope_is_descendant_scope(scope: "ScopeID", ancestor: "ScopeID") -> bool:
    cur: "ScopeID | None" = scope
    while cur is not None:
        if cur == ancestor:
            return True
        cur = cur.parent
    return False


def omp_private_entity_ids(
    program: "BoundProgram",
    scope_id: "ScopeID | None",
) -> frozenset["EntityID"]:
    """Entities an OpenMP ``private(...)`` clause privatizes for *scope_id*.

    A private list item is privatized by DEFAULT-constructing a fresh C++
    object in each thread (OpenMP 5.2 §2.21.3.5; the C++ implementation calls
    the default constructor).  For a fixed-shape Fortran array the bounds are
    part of the declaration, not a value, so they survive privatization only
    when the shape is part of the C++ type.  Lowering reads this set to
    declare such an array with the shape-carrying inline-storage type.

    Directives in program units CONTAINED in *scope_id*'s unit can name
    host-associated variables of *scope_id*, so their directives are scanned
    too.
    """
    if scope_id is None:
        return frozenset()
    key = (program.compilation_id, scope_id)
    cached = _OMP_PRIVATE_ENTITY_CACHE.get(key)
    if cached is not None:
        return cached

    unit_scopes, children_by_parent = _omp_scope_indexes(program)
    unit_node = _scope_unit_node(scope_id)
    target_scope = unit_scopes.get(unit_node) if unit_node is not None else None
    if target_scope is None:
        return frozenset()

    # Traverse only scopes descending from target_scope via cached parent->children index.
    descendant_scopes: list[ScopeID] = []
    pending_sc: list[ScopeID] = [target_scope]
    while pending_sc:
        cur_sc = pending_sc.pop()
        descendant_scopes.append(cur_sc)
        pending_sc.extend(children_by_parent.get(cur_sc, ()))

    unit_scope_set = set(unit_scopes.values())
    tokens: set[str] = set()
    for scope in descendant_scopes:
        if scope in unit_scope_set:
            tokens |= _omp_unit_private_tokens(program, scope)
    frozen: frozenset[EntityID]
    if not tokens:
        frozen = frozenset()
    else:
        # Candidate entities: the unit's own locals, host-associated entities
        # in enclosing scopes, and block-local entities nested inside the unit.
        candidate_scopes: set[ScopeID] = set(descendant_scopes)
        cur: ScopeID | None = target_scope.parent
        while cur is not None:
            candidate_scopes.add(cur)
            cur = cur.parent
        found: set[EntityID] = set()
        for cscope in candidate_scopes:
            for ent in program.entities_in_scope(cscope):
                eid = ent.entity_id
                if _entity_declared_name(program, eid) in tokens:
                    found.add(eid)
        frozen = frozenset(found)

    if len(_OMP_PRIVATE_ENTITY_CACHE) > 2048:
        _OMP_PRIVATE_ENTITY_CACHE.clear()
    _OMP_PRIVATE_ENTITY_CACHE[key] = frozen
    return frozen


def _split_top_level_comma_items(content: str) -> list[str]:
    """Split a comma-separated clause list at parenthesis depth 0."""
    items: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(content):
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif ch == "," and depth == 0:
            items.append(content[start:idx])
            start = idx + 1
    items.append(content[start:])
    return items


def omp_abi_companions(
    program: "BoundProgram",
    optional_bindings: "OptionalBindings | None",
) -> dict[str, tuple[str, ...]]:
    """Map lowercased emitted dummy names to ABI companion parameter names."""
    if optional_bindings is None:
        return {}
    from alforce.abi.target import DEFAULT_TARGET
    from alforce.hir.bound_program import MissingBoundRecord

    companions: dict[str, list[str]] = {}
    for mapping in (
        optional_bindings.optional_ptr_names,
        optional_bindings.optional_value_flags,
    ):
        for eid, cname in mapping.items():
            if not cname:
                continue
            try:
                base = DEFAULT_TARGET.safe_ident(
                    program.single_name_for(eid).emitted_name
                ).lower()
            except MissingBoundRecord:
                continue
            bucket = companions.setdefault(base, [])
            if cname not in bucket:
                bucket.append(cname)
    return {k: tuple(v) for k, v in companions.items()}


def _fallback_scope_context(
    constant_names: frozenset[str],
    abi_companions: Mapping[str, tuple[str, ...]],
) -> OmpScopeContext:
    norm_constants = frozenset(n.lower() for n in constant_names)
    return OmpScopeContext(
        symbols_by_cpp_lower={},
        symbols_by_entity={},
        constant_names=norm_constants,
        dummy_proc_names=frozenset(),
        abi_companions=abi_companions,
    )


def _collapse_depth_of_clauses(clauses: CppOmpClauseSet) -> int:
    depth = 1
    for ex in clauses.extra_clauses:
        for match in _COLLAPSE_RE.finditer(ex):
            depth = max(depth, int(match.group(1)))
    return depth


def _max_collapse_depth(stmts: Sequence[CppStatement]) -> int:
    """Return the maximum ``collapse(N)`` depth across loop directives in *stmts*."""
    depth = 1
    for st in stmts:
        if isinstance(st, CppOmpDirective):
            depth = max(depth, _collapse_depth_of_clauses(_ensure_clauses(st)))
        elif isinstance(st, CppPreprocessorChoice):
            for arm in st.arms:
                depth = max(depth, _max_collapse_depth(arm.body))
    return depth


def _is_do_bound_prelude_stmt(stmt: CppStatement) -> bool:
    """Return True for compiler-generated DoLoop ``_do_*`` decls and init assigns."""
    if isinstance(stmt, CppVarDecl):
        return stmt.name.startswith("_do_")
    if isinstance(stmt, CppExprStmt) and isinstance(stmt.expr_obj, CppBinaryOp) and stmt.expr_obj.op == " = ":
        lhs = stmt.expr_obj.left
        if isinstance(lhs, CppVariableRef) and lhs.name.startswith("_do_"):
            return True
    return False


def _do_prelude_decl_names(stmts: Sequence[CppStatement]) -> set[str]:
    return {
        st.name
        for st in stmts
        if isinstance(st, CppVarDecl) and st.name.startswith("_do_")
    }


def _hoist_collapsed_loop_preludes(
    pending: list[CppStatement],
    target: CppStatement,
) -> list[CppStatement]:
    """Lift intervening ``_do_*`` bound preludes out of ``collapse(N)`` loop nests."""
    depth = _max_collapse_depth(pending)
    if depth < 2:
        return []
    attached = _find_attached_loop(target)
    if not isinstance(attached, CppFor):
        return []
    from alforce.cpp_ir.analysis import collect_cpp_reference_bases

    hoisted: list[CppStatement] = []
    hoisted_decl_names: set[str] = set()
    outer_vars: set[str] = {attached.iter_var} if attached.iter_var else set()
    cur: CppFor = attached
    rem = depth - 1
    while rem > 0 and cur.body:
        inner = cur.body[-1]
        if not isinstance(inner, CppFor):
            break
        prelude = cur.body[:-1]
        if prelude:
            if not all(_is_do_bound_prelude_stmt(s) for s in prelude):
                break
            decl_names = _do_prelude_decl_names(prelude)
            if decl_names & hoisted_decl_names:
                break
            if collect_cpp_reference_bases(list(prelude)) & outer_vars:
                break
            hoisted.extend(prelude)
            hoisted_decl_names |= decl_names
            cur.body = [inner]
        if inner.iter_var:
            outer_vars.add(inner.iter_var)
        cur = inner
        rem -= 1
    return hoisted


# Constructs whose region establishes the data-sharing environment that makes
# a sequential loop's iteration variable private (OpenMP 4.5 §2.15.1.1: "A
# loop iteration variable for a sequential loop in a parallel or task
# generating construct is private in the innermost such construct that
# encloses the loop").  The C++ loop index is declared in the enclosing
# function scope, so under ``default(none)`` the pragma must name it.
_OMP_PRIVATIZING_CONSTRUCTS = frozenset(("parallel", "task", "taskloop", "teams"))


def _omp_words_privatize(words: Sequence[str]) -> bool:
    return bool(set(words) & _OMP_PRIVATIZING_CONSTRUCTS)


def _omp_directive_stmts(stmt: object) -> list[CppOmpDirective] | None:
    """The pragmas *stmt* carries, when it is a pragma or a pragma-only choice."""
    if isinstance(stmt, CppOmpDirective):
        return [stmt]
    if isinstance(stmt, CppPreprocessorChoice):
        found: list[CppOmpDirective] = []
        for arm in stmt.arms:
            for s in arm.body:
                inner = _omp_directive_stmts(s)
                if inner is None:
                    return None
                found.extend(inner)
        return found
    return None


def _find_attached_loop(
    stmt: CppStatement,
) -> CppFor | CppWhile | CppForallStmt | None:
    """The loop statement a loop pragma placed before *stmt* attaches to.

    Mirrors ``_insert_before_last_loop``'s selection so the caller excludes
    exactly the loop the pragma governs.
    """
    if isinstance(stmt, (CppFor, CppWhile, CppForallStmt)):
        return stmt
    if isinstance(stmt, CppCompound):
        for idx in range(len(stmt.stmts) - 1, -1, -1):
            inner = _find_attached_loop(stmt.stmts[idx])
            if inner is not None:
                return inner
    return None


def _associated_loops(
    clauses: CppOmpClauseSet,
    target: CppStatement,
) -> tuple[set[str], list[CppStatement]]:
    """Return ``(associated_iter_vars, remaining_inner_stmts)`` for a loop pragma."""
    words = _omp_construct_words(clauses.construct)
    if not (set(words) & _OMP_LOOP_NAMES):
        return set(), []
    loop = _find_attached_loop(target)
    if loop is None:
        return set(), [target]
    depth = _collapse_depth_of_clauses(clauses)
    assoc_vars: set[str] = set()
    extra_stmts: list[CppStatement] = []
    cur: CppFor | CppWhile | CppForallStmt = loop
    rem = depth
    while rem > 0:
        if isinstance(cur, CppFor) and cur.iter_var:
            assoc_vars.add(cur.iter_var)
        rem -= 1
        if rem > 0 and isinstance(cur, CppFor) and cur.body:
            nxt = cur.body[-1]
            if isinstance(nxt, CppFor):
                extra_stmts.extend(cur.body[:-1])
                cur = nxt
                continue
        if isinstance(cur, CppFor):
            extra_stmts.extend(cur.body)
        break
    return assoc_vars, extra_stmts


def _collect_sequential_loop_vars(
    stmts: Sequence[CppStatement],
    scope_locals: frozenset[str] = frozenset(),
) -> set[str]:
    """Iteration variables of sequential loops in a construct's statement list.

    A pragma at index *i* governs the statement at *i + 1*.  A privatizing
    construct (``parallel``/``task``/``taskloop``/``teams``) opens its own
    data-sharing environment, so its target's loops belong to that pragma, not
    to the enclosing region.  A loop construct supplies the indices of its
    associated loop(s) (respecting ``collapse(N)``) as predetermined private
    variables (OpenMP 4.5 §2.15.1.1), so the construct skips those indices but
    its inner sequential loops are still collected for the enclosing region.
    Other directives (``single``, ``critical``, ...) do not create a
    data-sharing environment; their target is walked normally.

    ``scope_locals`` tracks variables declared in enclosing lexical scopes of
    the current region so a block-local loop variable is excluded without
    shadowing an outer loop of the same name after the block exits.
    """
    names: set[str] = set()
    cur_locals = set(scope_locals)
    i = 0
    n = len(stmts)
    while i < n:
        st = stmts[i]
        directives = _omp_directive_stmts(st)
        if directives is None:
            if isinstance(st, CppVarDecl):
                if st.name:
                    cur_locals.add(st.name.lower())
                i += 1
                continue
            names |= _collect_stmt_loop_vars(st, frozenset(cur_locals))
            i += 1
            continue
        i += 1
        while i < n:
            more = _omp_directive_stmts(stmts[i])
            if not more:
                break
            directives.extend(more)
            i += 1
        if i >= n:
            break
        target = stmts[i]
        i += 1
        clauses_seq = [_ensure_clauses(d) for d in directives]
        words_seq = [_omp_construct_words(c.construct) for c in clauses_seq]
        if any(_omp_words_privatize(w) for w in words_seq):
            continue
        loop_clauses = [
            c for c, w in zip(clauses_seq, words_seq) if set(w) & _OMP_LOOP_NAMES
        ]
        if loop_clauses:
            max_clause = max(loop_clauses, key=_collapse_depth_of_clauses)
            assoc, inner_stmts = _associated_loops(max_clause, target)
            if inner_stmts:
                inner_locals = frozenset(cur_locals) | frozenset(
                    v.lower() for v in assoc
                )
                names |= _collect_sequential_loop_vars(inner_stmts, inner_locals)
            else:
                names |= _collect_stmt_loop_vars(target, frozenset(cur_locals))
            continue
        names |= _collect_stmt_loop_vars(target, frozenset(cur_locals))
    return names


def _collect_stmt_loop_vars(
    stmt: CppStatement,
    scope_locals: frozenset[str] = frozenset(),
) -> set[str]:
    """Iteration variables of sequential loops nested inside *stmt*."""
    from alforce.cpp_ir.analysis import _FOR_LOCAL_DECL_RE

    names: set[str] = set()
    if isinstance(stmt, CppLambda):
        return names
    if isinstance(stmt, CppCompound):
        return _collect_sequential_loop_vars(stmt.stmts, scope_locals)
    if isinstance(stmt, CppFor):
        child_locals = set(scope_locals)
        if stmt.iter_var:
            if stmt.iter_var.lower() not in scope_locals:
                names.add(stmt.iter_var)
        else:
            m = _FOR_LOCAL_DECL_RE.match(stmt.init.strip())
            if m is not None:
                child_locals.add(m.group(1).lower())
        names |= _collect_sequential_loop_vars(stmt.body, frozenset(child_locals))
        return names
    if isinstance(stmt, CppPreprocessorChoice):
        for arm in stmt.arms:
            names |= _collect_sequential_loop_vars(arm.body, scope_locals)
        return names
    for attr in cpp_stmt_body_attrs(stmt):
        children = getattr(stmt, attr, None)
        if not children:
            continue
        if attr == "cases":
            for case in children:
                body = getattr(case, "body", None)
                if body:
                    names |= _collect_sequential_loop_vars(body, scope_locals)
        else:
            names |= _collect_sequential_loop_vars(children, scope_locals)
    return names


def _directive_loop_vars(
    clauses: CppOmpClauseSet,
    target: CppStatement,
) -> set[str]:
    """Sequential loop indices a privatizing pragma must give private storage."""
    words = _omp_construct_words(clauses.construct)
    if not _omp_words_privatize(words):
        return set()
    if set(words) & _OMP_LOOP_NAMES:
        assoc, inner_stmts = _associated_loops(clauses, target)
        assoc_locals = frozenset(v.lower() for v in assoc)
        return _collect_sequential_loop_vars(inner_stmts, assoc_locals)
    return _collect_stmt_loop_vars(target, frozenset())


def _is_runtime_helper_name(name: str) -> bool:
    return name.startswith(_OMP_RUNTIME_PREFIXES)


def _resolve_omp_region_clauses(
    stmt: CppOmpDirective,
    target: CppStatement,
    *,
    scope_ctx: OmpScopeContext,
    hoisted_prelude_names: frozenset[str] = frozenset(),
) -> CppOmpDirective:
    """Resolve explicit, predetermined, synthesized, and unclassified OMP clauses.

    Never auto-adds unclassified free variables to ``shared(...)``: under
    ``default(none)`` they are recorded on ``clauses.unclassified_refs`` so
    they stay diagnosable while ``g++ -fopenmp`` enforces the contract.
    """
    from alforce.cpp_ir.analysis import collect_cpp_region_refs

    orig_clauses = _ensure_clauses(stmt)
    clauses = orig_clauses
    region_stmts = target.stmts if isinstance(target, CppCompound) else [target]
    region_refs = collect_cpp_region_refs(list(region_stmts))
    assoc_vars, _ = _associated_loops(clauses, target)
    assoc_lower = {v.lower() for v in assoc_vars}

    # Step 1/2: explicit attributes stay untouched; predetermined sequential
    # loop iteration variables inside a privatizing construct become private.
    # ``_directive_loop_vars`` already excludes lexically bound local loops,
    # so only associated loop indices are filtered here.
    seq_loop_vars = _directive_loop_vars(clauses, target)
    if seq_loop_vars:
        filtered_loops = sorted(
            v for v in seq_loop_vars if v.lower() not in assoc_lower
        )
        if filtered_loops:
            clauses = _add_clause_items(clauses, "private", filtered_loops)

    explicit_lower = _explicit_clause_names_lower(clauses)
    # ``region_refs.external_refs`` / ``proc_calls`` already exclude references
    # bound by enclosing local declarations at their reference point, so a
    # region-wide flat local set must not mask outer names shadowed in a BLOCK.
    covered_lower = explicit_lower | assoc_lower

    unclassified: tuple[str, ...] = ()
    if clauses.default == "none":
        synthesized: list[str] = []
        refs_by_lower: dict[str, str] = {}
        for ref in region_refs.external_refs:
            refs_by_lower.setdefault(ref.lower(), ref)
        calls_by_lower: dict[str, str] = {}
        for callee in region_refs.proc_calls:
            calls_by_lower.setdefault(callee.lower(), callee)

        hoisted_lower = {h.lower() for h in hoisted_prelude_names}
        # Hoisted _do_* loop prelude temporaries referenced in the region.
        for ref_lower, ref in refs_by_lower.items():
            if ref_lower in hoisted_lower and ref_lower not in covered_lower:
                synthesized.append(ref)

        # Materialized Fortran named constants (PARAMETERs).
        for ref_lower, ref in refs_by_lower.items():
            if ref_lower in scope_ctx.constant_names and ref_lower not in covered_lower:
                synthesized.append(ref)

        # Non-pointer dummy procedure lambdas.
        for name_lower, name in (*refs_by_lower.items(), *calls_by_lower.items()):
            if name_lower in scope_ctx.dummy_proc_names and name_lower not in covered_lower:
                synthesized.append(name)

        # ABI companion parameters of explicitly listed optional dummies.
        for var_lower in explicit_lower:
            for comp in scope_ctx.abi_companions.get(var_lower, ()):
                actual = refs_by_lower.get(comp.lower())
                if actual and actual.lower() not in covered_lower:
                    synthesized.append(actual)

        if synthesized:
            clauses = _add_clause_items(clauses, "shared", synthesized)
            covered_lower |= {s.lower() for s in synthesized}

        # Record remaining unclassified free references without mutating shared().
        missing: set[str] = set()
        for ref in region_refs.external_refs:
            ref_lower = ref.lower()
            if ref_lower in covered_lower or _is_runtime_helper_name(ref):
                continue
            missing.add(ref)
        for callee in region_refs.proc_calls:
            callee_lower = callee.lower()
            if callee_lower in covered_lower or _is_runtime_helper_name(callee):
                continue
            sym = scope_ctx.symbols_by_cpp_lower.get(callee_lower)
            if sym is not None and sym.category == "variable":
                missing.add(callee)
        unclassified = tuple(sorted(missing))

    clauses = replace(clauses, unclassified_refs=unclassified)
    new_payload = render_omp_clauses(clauses)
    if stmt.clauses is None and clauses == orig_clauses and new_payload == stmt.payload:
        return stmt
    if stmt.clauses == clauses and stmt.payload == new_payload:
        return stmt
    return replace(stmt, clauses=clauses, payload=new_payload)


def _resolve_pending_omp_clauses(
    stmt: CppStatement,
    target: CppStatement,
    *,
    scope_ctx: OmpScopeContext,
    hoisted_prelude_names: frozenset[str] = frozenset(),
) -> CppStatement:
    if isinstance(stmt, CppOmpDirective):
        return _resolve_omp_region_clauses(
            stmt,
            target,
            scope_ctx=scope_ctx,
            hoisted_prelude_names=hoisted_prelude_names,
        )
    if isinstance(stmt, CppPreprocessorChoice):
        return CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(
                    directive=arm.directive,
                    body=[
                        _resolve_pending_omp_clauses(
                            s,
                            target,
                            scope_ctx=scope_ctx,
                            hoisted_prelude_names=hoisted_prelude_names,
                        )
                        for s in arm.body
                    ],
                )
                for arm in stmt.arms
            ],
            end_directive=stmt.end_directive,
        )
    return stmt


def _wrap_omp_blocks(
    stmts: list[CppStatement],
    scope_ctx: OmpScopeContext,
) -> list[CppStatement]:
    """Wrap paired Fortran ``!$omp <block> ... !$omp end <block>`` bodies in ``CppCompound``."""
    expanded: list[CppStatement] = []
    for st in stmts:
        if isinstance(st, CppPreprocessorChoice):
            kind, items = _extract_omp_choice(st)
            if kind == "empty":
                continue
            if kind == "unwrap":
                expanded.extend(items)
                continue
        expanded.append(st)

    frames: list[tuple[tuple[str, ...], CppOmpDirective, list[CppStatement]]] = []
    result: list[CppStatement] = []
    for st in expanded:
        cur = frames[-1][2] if frames else result
        if isinstance(st, CppOmpDirective):
            words = _omp_construct_words(st.payload)
            if (
                words
                and words[0] not in _OMP_STANDALONE_DIRECTIVES
                and words[0] != "declare"
                and not (set(words) & _OMP_LOOP_NAMES)
            ):
                frames.append((words, st, []))
            else:
                cur.append(st)
        elif isinstance(st, _CppOmpEndMarker):
            match_idx = -1
            for k in range(len(frames) - 1, -1, -1):
                if frames[k][0] == st.construct:
                    match_idx = k
                    break
            if match_idx >= 0:
                while len(frames) - 1 > match_idx:
                    _, inner_d, inner_body = frames.pop()
                    frames[-1][2].append(inner_d)
                    frames[-1][2].extend(inner_body)
                _, d, body = frames.pop()
                body = reattach_pending_omp_directives(body, scope_ctx=scope_ctx)
                dst = frames[-1][2] if frames else result
                loop_insert_at = _find_single_loop_insert_idx(body)
                if len(body) == 1 and isinstance(body[0], CppCompound) and (
                    inner_insert_at := _find_single_loop_insert_idx(body[0].stmts)
                ) is not None:
                    prelude = body[0].stmts[:inner_insert_at]
                    region_stmts = body[0].stmts[inner_insert_at:]
                    resolved = _resolve_omp_region_clauses(
                        d,
                        CppCompound(stmts=region_stmts),
                        scope_ctx=scope_ctx,
                        hoisted_prelude_names=frozenset(_do_prelude_decl_names(prelude)),
                    )
                    placed = _insert_before_last_loop([resolved], body[0])
                    if placed is not None:
                        dst.extend(placed)
                    else:
                        dst.append(resolved)
                        dst.extend(body)
                elif loop_insert_at is not None:
                    prelude = body[:loop_insert_at]
                    region_stmts = body[loop_insert_at:]
                    resolved = _resolve_omp_region_clauses(
                        d,
                        CppCompound(stmts=region_stmts),
                        scope_ctx=scope_ctx,
                        hoisted_prelude_names=frozenset(_do_prelude_decl_names(prelude)),
                    )
                    dst.extend(prelude)
                    dst.append(resolved)
                    dst.extend(region_stmts)
                elif _is_single_omp_target(body):
                    resolved = _resolve_omp_region_clauses(
                        d,
                        CppCompound(stmts=body),
                        scope_ctx=scope_ctx,
                    )
                    dst.append(resolved)
                    dst.extend(body)
                else:
                    resolved = _resolve_omp_region_clauses(
                        d,
                        CppCompound(stmts=body),
                        scope_ctx=scope_ctx,
                    )
                    dst.append(resolved)
                    dst.append(CppCompound(stmts=body))
        else:
            cur.append(st)

    for _, d, body in frames:
        result.append(d)
        result.extend(body)
    return result


def reattach_pending_omp_directives(
    stmts: list[CppStatement],
    *,
    scope_ctx: OmpScopeContext | None = None,
    constant_names: frozenset[str] = frozenset(),
    abi_companions: Mapping[str, tuple[str, ...]] | None = None,
) -> list[CppStatement]:
    """Pass pending OpenMP pragmas through preprocessor markers and loop bound declarations."""
    eff_scope_ctx = (
        scope_ctx
        if scope_ctx is not None
        else _fallback_scope_context(constant_names, abi_companions or {})
    )
    stmts = _wrap_omp_blocks(stmts, eff_scope_ctx)
    out: list[CppStatement] = []
    pending: list[CppStatement] = []
    i = 0
    n = len(stmts)
    while i < n:
        st = stmts[i]
        if isinstance(st, CppOmpDirective):
            pending.append(st)
            i += 1
            continue
        if isinstance(st, CppPreprocDirective):
            out.append(st)
            i += 1
            continue
        if isinstance(st, CppPreprocessorChoice):
            kind, items = _extract_omp_choice(st)
            if kind == "empty":
                i += 1
                continue
            if kind == "unwrap":
                pending.extend(items)
                i += 1
                continue
            if kind == "choice":
                if (
                    pending
                    and isinstance(pending[-1], CppPreprocessorChoice)
                    and pending[-1].end_directive == st.end_directive
                    and len(pending[-1].arms) == len(st.arms)
                    and all(a.directive == b.directive for a, b in zip(pending[-1].arms, st.arms))
                ):
                    pending[-1] = CppPreprocessorChoice(
                        arms=[
                            CppPreprocessorArm(
                                directive=a.directive,
                                body=[*a.body, *b.body],
                            )
                            for a, b in zip(pending[-1].arms, st.arms)
                        ],
                        end_directive=st.end_directive,
                    )
                else:
                    pending.append(st)
                i += 1
                continue
            st = CppPreprocessorChoice(
                arms=[
                    CppPreprocessorArm(
                        directive=arm.directive,
                        body=reattach_pending_omp_directives(
                            arm.body, scope_ctx=eff_scope_ctx,
                        ),
                    )
                    for arm in st.arms
                ],
                end_directive=st.end_directive,
            )
        if pending:
            if any(_is_loop_omp(p) for p in pending):
                # Skip over hoisted DoLoop trip/bound VarDecls and init ExprStmts
                # so pragmas land directly on the loop statement rather than a decl.
                j = i
                while j < n and _is_loop_prelude_stmt(stmts[j]):
                    j += 1
                if j < n and isinstance(stmts[j], (CppFor, CppWhile, CppForallStmt, CppCompound)):
                    hoisted_collapse = _hoist_collapsed_loop_preludes(pending, stmts[j])
                    prelude_do_names = frozenset(
                        _do_prelude_decl_names(stmts[i:j])
                        | _do_prelude_decl_names(hoisted_collapse)
                    )
                    pending = [
                        _resolve_pending_omp_clauses(
                            p,
                            stmts[j],
                            scope_ctx=eff_scope_ctx,
                            hoisted_prelude_names=prelude_do_names,
                        )
                        for p in pending
                    ]
                    placed = _insert_before_last_loop([*hoisted_collapse, *pending], stmts[j])
                    if placed is not None:
                        out.extend(stmts[i:j])
                        out.extend(placed)
                        pending = []
                        i = j + 1
                        continue
            pending = [
                _resolve_pending_omp_clauses(p, st, scope_ctx=eff_scope_ctx)
                for p in pending
            ]
            out.extend(pending)
            pending = []
        out.append(st)
        i += 1
    out.extend(pending)
    return _expand_omp_private_arrays(_expand_omp_array_reductions(out))
