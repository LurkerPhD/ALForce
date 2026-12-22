"""Post-seal OpenMP sentinel directive lowering and loop attachment."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
import re
from typing import TYPE_CHECKING

from alforce.abi.mangle import safe_ident as _safe_ident
from alforce.abi.names import (
    omp_array_reduction_pack_fn_name,
    omp_array_reduction_unpack_fn_name,
    omp_array_reduction_view_fn_name,
)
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
    CppOmpArrayReduction,
    CppOmpDirective,
    CppOmpPrivateArray,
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
        return " ".join(tokens), True

    return text, all(w in _OMP_SAME_SPELLING for w in name_words) and bool(name_words)


_REDUCTION_CLAUSE_KEYWORDS = ("reduction", "task_reduction", "in_reduction")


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


def _rewrite_omp_array_reduction_payload(
    payload: str,
    specs: Sequence[CppOmpArrayReduction],
) -> str:
    """Rewrite reduced array items into packed array-section reductions."""
    token_to_prefix: dict[str, str] = {}
    for spec in specs:
        for tok in (
            spec.source_name.lower(),
            spec.var_name.lower(),
            _safe_ident(spec.source_name.lower()),
        ):
            if tok:
                token_to_prefix.setdefault(tok, spec.prefix)
    replacements: list[tuple[int, int, str]] = []
    for _kw, op, cl in _iter_clause_spans(payload, _REDUCTION_CLAUSE_KEYWORDS):
        parsed = _parse_reduction_clause_items(payload[op + 1:cl])
        if parsed is None:
            continue
        for token, a, b in parsed:
            prefix = token_to_prefix.get(token)
            if prefix is None:
                continue
            replacements.append((
                op + 1 + a,
                op + 1 + b,
                f"{prefix}_p[0:{prefix}_len]",
            ))
    for a, b, text in sorted(replacements, key=lambda r: r[0], reverse=True):
        payload = payload[:a] + text + payload[b:]
    extra: list[str] = []
    for spec in specs:
        extra.append(f"{spec.prefix}_proto")
        extra.append(f"{spec.prefix}_len")
    if extra:
        shared = next(iter(_iter_clause_spans(payload, ("shared",))), None)
        if shared is not None:
            _kw, _op, cl = shared
            payload = payload[:cl] + ", " + ", ".join(extra) + payload[cl:]
        else:
            payload = payload + " shared(" + ", ".join(extra) + ")"
    return payload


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
                new_payload = _rewrite_omp_array_reduction_payload(st.payload, specs)
                new_dir = replace(st, payload=new_payload, array_reductions=())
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
                new_payload = st.payload
                for spec in specs:
                    new_payload = _add_omp_clause(
                        new_payload, "firstprivate", [spec.prefix],
                    )
                new_dir = replace(st, payload=new_payload, private_arrays=())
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
    return [CppOmpDirective(
        payload=c_payload,
        mapped=mapped,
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


_OMP_DATA_SHARING_CLAUSES = (
    "shared", "private", "firstprivate", "lastprivate", "copyin",
    "copyprivate", "linear", "reduction", "defaultmap", "in_reduction",
    "task_reduction",
)

_DEFAULT_NONE_RE = re.compile(r"\bdefault\s*\(\s*none\s*\)", re.IGNORECASE)

_OMP_CONSTANT_NAMES_CACHE: dict[tuple[object, object], frozenset[str]] = {}
_COLLAPSE_RE = re.compile(r"\bcollapse\s*\(\s*(\d+)\s*\)", re.IGNORECASE)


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


def omp_constant_names_for_scope(
    program: "BoundProgram",
    scope_id: "ScopeID | None",
) -> frozenset[str]:
    """C++ reference bases of non-variable entities referenced in *scope_id*'s unit.

    Fortran named constants (F2018 8.5.13) and non-pointer dummy procedures
    are not variables and need no data-sharing attribute in OpenMP
    ``default(none)`` regions (unlike procedure pointers, which are variables).
    The generated C++ may nevertheless materialize a named constant as a
    ``static`` variable (``_make_cpp_var_decl``) or a module-mangled global
    (``F2C_ABI_MODULE(mod, name)`` for cross-file module PARAMETER arrays), and
    a dummy procedure as a local lambda object (``bound_proc.py``), which g++
    requires to be named in a ``default(none)`` region.  This set is the
    authority those names derive from: only entities whose role is PARAMETER
    throughout or non-pointer dummy procedure throughout qualify;
    module-mangled symbols use ``DEFAULT_TARGET.module_symbol(...)`` to match
    ``CppNamedBase.reference_base()``, while plain identifiers are lowercased;
    a reference base also emitted for a variable entity in the same unit is
    excluded to keep shadowing safe.
    """
    if scope_id is None:
        return frozenset()
    unit_node = _scope_unit_node(scope_id)
    if unit_node is None:
        return frozenset()
    key = (program.compilation_id, unit_node)
    cached = _OMP_CONSTANT_NAMES_CACHE.get(key)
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
    other_names: set[str] = set()
    for rid, ref in program.references:
        nid = rid.node_id
        if nid.origin.file_id != unit_file:
            continue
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
            is_non_var = all(role.parameter for role in roles) or _is_dummy_procedure_entity(eid, roles)
            try:
                plans = program.names_for(eid)
            except MissingBoundRecord:
                continue
            for plan in plans:
                if not plan.emitted_name:
                    continue
                if plan.module_name and eid not in local_mpa:
                    name = DEFAULT_TARGET.module_symbol(
                        plan.module_name, plan.emitted_name,
                    )
                else:
                    name = plan.emitted_name.lower()
                if is_non_var:
                    param_names.add(name)
                else:
                    other_names.add(name)

    cur_scope: ScopeID | None = scope_id
    while cur_scope is not None:
        if cur_scope.kind is ScopeKind.PROCEDURE:
            for ent in program.entities_in_scope(cur_scope):
                eid = ent.entity_id
                if not ent.declarations:
                    continue
                roles = [
                    rc.value
                    for decl in ent.declarations
                    for rc in decl.role.cases
                ]
                if not roles or not _is_dummy_procedure_entity(eid, roles):
                    continue
                try:
                    plans = program.names_for(eid)
                except MissingBoundRecord:
                    continue
                for plan in plans:
                    if not plan.emitted_name:
                        continue
                    param_names.add(plan.emitted_name.lower())
        cur_scope = cur_scope.parent

    result = frozenset(param_names - other_names)
    if len(_OMP_CONSTANT_NAMES_CACHE) > 64:
        _OMP_CONSTANT_NAMES_CACHE.clear()
    _OMP_CONSTANT_NAMES_CACHE[key] = result
    return result


_OMP_PRIVATE_ENTITY_CACHE: dict[tuple[object, object], frozenset["EntityID"]] = {}


def _omp_unit_scopes(program: "BoundProgram") -> "dict[NodeID, ScopeID]":
    """Map each program-unit owner node to its ScopeID."""
    from alforce.hir.semantic_values import ScopeKind

    unit_kinds = (
        ScopeKind.PROCEDURE, ScopeKind.PROGRAM, ScopeKind.MODULE,
        ScopeKind.SUBMODULE, ScopeKind.BLOCK_DATA,
    )
    out: dict[NodeID, ScopeID] = {}
    for ent in program.entities:
        sc = ent.entity_id.scope
        if sc.kind in unit_kinds and sc.owner_node not in out:
            out[sc.owner_node] = sc
    return out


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

    unit_scopes = _omp_unit_scopes(program)
    unit_node = _scope_unit_node(scope_id)
    target_scope = unit_scopes.get(unit_node) if unit_node is not None else None
    if target_scope is None:
        return frozenset()

    tokens: set[str] = set()
    for scope in unit_scopes.values():
        if _scope_is_descendant_scope(scope, target_scope):
            tokens |= _omp_unit_private_tokens(program, scope)
    frozen: frozenset[EntityID]
    if not tokens:
        frozen = frozenset()
    else:
        # Candidate entities: the unit's own locals, host-associated entities
        # in enclosing scopes, and block-local entities nested inside the unit.
        candidate_scopes: set[ScopeID] = set()
        cur: ScopeID | None = target_scope
        while cur is not None:
            candidate_scopes.add(cur)
            cur = cur.parent
        for ent in program.entities:
            if _scope_is_descendant_scope(ent.entity_id.scope, target_scope):
                candidate_scopes.add(ent.entity_id.scope)
        found: set[EntityID] = set()
        for cscope in candidate_scopes:
            for ent in program.entities_in_scope(cscope):
                eid = ent.entity_id
                if _entity_declared_name(program, eid) in tokens:
                    found.add(eid)
        frozen = frozenset(found)

    if len(_OMP_PRIVATE_ENTITY_CACHE) > 64:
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


def _explicit_omp_data_sharing_names(payload: str) -> set[str]:
    """Items already given an explicit data-sharing attribute in *payload*."""
    names: set[str] = set()
    for kw, op, cl in _iter_clause_spans(payload, _OMP_DATA_SHARING_CLAUSES):
        content = payload[op + 1:cl]
        if kw in _REDUCTION_CLAUSE_KEYWORDS:
            parsed = _parse_reduction_clause_items(content)
            if parsed is None:
                continue
            for token, _a, _b in parsed:
                names.add(" ".join(token.split()))
            continue
        if kw == "defaultmap":
            continue
        for raw in _split_top_level_comma_items(content):
            item = raw.strip()
            if not item:
                continue
            if kw == "linear":
                item = item.split(":", 1)[0].strip()
            names.add(" ".join(item.split()).lower())
    return names


def _add_default_none_shared(payload: str, names: Sequence[str]) -> str:
    """Name *names* in the ``shared`` clause of a ``default(none)`` pragma."""
    if not _DEFAULT_NONE_RE.search(payload):
        return payload
    return _add_omp_clause(payload, "shared", names)


def _add_omp_private(payload: str, names: Sequence[str]) -> str:
    """Name *names* in the ``private`` clause of an OpenMP pragma."""
    return _add_omp_clause(payload, "private", names)


def _add_omp_clause(payload: str, clause: str, names: Sequence[str]) -> str:
    """Append *names* as an explicit ``clause(...)`` on the pragma."""
    if not names:
        return payload
    already = _explicit_omp_data_sharing_names(payload)
    extra = sorted(n for n in names if n.lower() not in already)
    if not extra:
        return payload
    return payload + f" {clause}(" + ", ".join(extra) + ")"


def _directive_with_constant_shared(
    stmt: CppOmpDirective,
    names: Sequence[str],
) -> CppOmpDirective:
    new_payload = _add_default_none_shared(stmt.payload, names)
    if new_payload == stmt.payload:
        return stmt
    return replace(stmt, payload=new_payload)


def _with_constant_shared(stmt: CppStatement, names: Sequence[str]) -> CppStatement:
    if isinstance(stmt, CppOmpDirective):
        return _directive_with_constant_shared(stmt, names)
    if isinstance(stmt, CppPreprocessorChoice):
        return CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(
                    directive=arm.directive,
                    body=[_with_constant_shared(s, names) for s in arm.body],
                )
                for arm in stmt.arms
            ],
            end_directive=stmt.end_directive,
        )
    return stmt


def _stmt_has_default_none(stmt: CppStatement) -> bool:
    if isinstance(stmt, CppOmpDirective):
        return bool(_DEFAULT_NONE_RE.search(stmt.payload))
    if isinstance(stmt, CppPreprocessorChoice):
        return any(_stmt_has_default_none(s) for arm in stmt.arms for s in arm.body)
    return False


def _region_ref_bases(target: CppStatement) -> set[str]:
    from alforce.cpp_ir.analysis import collect_cpp_reference_bases

    body = target.stmts if isinstance(target, CppCompound) else [target]
    return collect_cpp_reference_bases(list(body))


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


def _max_collapse_depth(stmts: Sequence[CppStatement]) -> int:
    """Return the maximum ``collapse(N)`` depth across loop directives in *stmts*."""
    depth = 1
    for st in stmts:
        if isinstance(st, CppOmpDirective):
            for match in _COLLAPSE_RE.finditer(st.payload):
                depth = max(depth, int(match.group(1)))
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


def _directive_with_prelude_shared(
    stmt: CppOmpDirective,
    prelude: Sequence[CppStatement],
    region: Sequence[CppStatement],
) -> CppOmpDirective:
    """Add hoisted ``_do_*`` prelude decls referenced in *region* to ``shared(...)``."""
    prelude_do_names = _do_prelude_decl_names(prelude)
    if not prelude_do_names or not _stmt_has_default_none(stmt):
        return stmt
    from alforce.cpp_ir.analysis import collect_cpp_reference_bases

    needed = sorted(collect_cpp_reference_bases(list(region)) & prelude_do_names)
    if not needed:
        return stmt
    return _directive_with_constant_shared(stmt, needed)


def _inject_region_shared(
    pending: list[CppStatement],
    target: CppStatement,
    constant_names: frozenset[str],
    abi_companions: Mapping[str, tuple[str, ...]],
) -> list[CppStatement]:
    """Add referenced named constants and ABI companions to ``default(none)`` pragmas."""
    if not constant_names and not abi_companions:
        return pending
    if not any(_stmt_has_default_none(p) for p in pending):
        return pending
    refs = _region_ref_bases(target)
    out = pending
    if constant_names:
        needed = sorted(refs & constant_names)
        if needed:
            out = [_with_constant_shared(p, needed) for p in out]
    if abi_companions:
        out = [_with_abi_companions(p, refs, abi_companions) for p in out]
    return out


def _directive_with_abi_companions(
    stmt: CppOmpDirective,
    refs_lower: Mapping[str, str],
    abi_companions: Mapping[str, tuple[str, ...]],
) -> CppOmpDirective:
    if not _DEFAULT_NONE_RE.search(stmt.payload):
        return stmt
    declared = _explicit_omp_data_sharing_names(stmt.payload)
    needed: list[str] = []
    for var in declared:
        for comp in abi_companions.get(var, ()):
            actual_ref = refs_lower.get(comp.lower())
            if actual_ref and actual_ref not in needed:
                needed.append(actual_ref)
    if not needed:
        return stmt
    return _directive_with_constant_shared(stmt, needed)


def _with_abi_companions(
    stmt: CppStatement,
    refs: set[str],
    abi_companions: Mapping[str, tuple[str, ...]],
) -> CppStatement:
    refs_lower = {r.lower(): r for r in refs}
    if isinstance(stmt, CppOmpDirective):
        return _directive_with_abi_companions(stmt, refs_lower, abi_companions)
    if isinstance(stmt, CppPreprocessorChoice):
        return CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(
                    directive=arm.directive,
                    body=[_with_abi_companions(s, refs, abi_companions) for s in arm.body],
                )
                for arm in stmt.arms
            ],
            end_directive=stmt.end_directive,
        )
    return stmt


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


def _collect_sequential_loop_vars(stmts: Sequence[CppStatement]) -> set[str]:
    """Iteration variables of sequential loops in a construct's statement list.

    A pragma at index *i* governs the statement at *i + 1*.  A privatizing
    construct (``parallel``/``task``/``taskloop``/``teams``) opens its own
    data-sharing environment, so its target's loops belong to that pragma, not
    to the enclosing region.  A loop construct supplies the index of its
    associated loop as a predetermined private variable (OpenMP 4.5
    §2.15.1.1), so the construct skips that index but its inner sequential
    loops are still collected for the enclosing region.  Other directives
    (``single``, ``critical``, ...) do not create a data-sharing environment;
    their target is walked normally.
    """
    names: set[str] = set()
    i = 0
    n = len(stmts)
    while i < n:
        st = stmts[i]
        directives = _omp_directive_stmts(st)
        if directives is None:
            names |= _collect_stmt_loop_vars(st)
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
        words_seq = [_omp_construct_words(d.payload) for d in directives]
        if any(_omp_words_privatize(w) for w in words_seq):
            continue
        if any(set(w) & _OMP_LOOP_NAMES for w in words_seq):
            loop = _find_attached_loop(target)
            if loop is not None:
                names |= _collect_sequential_loop_vars(loop.body)
            else:
                names |= _collect_stmt_loop_vars(target)
            continue
        names |= _collect_stmt_loop_vars(target)
    return names


def _collect_stmt_loop_vars(stmt: CppStatement) -> set[str]:
    """Iteration variables of sequential loops nested inside *stmt*."""
    names: set[str] = set()
    if isinstance(stmt, CppFor):
        if stmt.iter_var:
            names.add(stmt.iter_var)
        names |= _collect_sequential_loop_vars(stmt.body)
        return names
    if isinstance(stmt, CppPreprocessorChoice):
        for arm in stmt.arms:
            names |= _collect_sequential_loop_vars(arm.body)
        return names
    for attr in cpp_stmt_body_attrs(stmt):
        children = getattr(stmt, attr, None)
        if not children:
            continue
        if attr == "cases":
            for case in children:
                body = getattr(case, "body", None)
                if body:
                    names |= _collect_sequential_loop_vars(body)
        else:
            names |= _collect_sequential_loop_vars(children)
    return names


def _directive_loop_vars(
    stmt: CppOmpDirective,
    target: CppStatement,
) -> set[str]:
    """Sequential loop indices a privatizing pragma must give private storage.

    The Fortran DO variable is emitted as a function-scope C++ variable, so
    C++ would otherwise treat it as shared; OpenMP makes it private only when
    the pragma says so (or, for an associated loop, by the loop construct's
    predetermined rule).
    """
    words = _omp_construct_words(stmt.payload)
    if not _omp_words_privatize(words):
        return set()
    if set(words) & _OMP_LOOP_NAMES:
        loop = _find_attached_loop(target)
        if loop is None:
            return set()
        return _collect_sequential_loop_vars(loop.body)
    if isinstance(target, CppFor):
        own = {target.iter_var} if target.iter_var else set()
        return own | _collect_sequential_loop_vars(target.body)
    return _collect_stmt_loop_vars(target)


def _with_loop_private(
    stmt: CppStatement,
    target: CppStatement,
) -> CppStatement:
    if isinstance(stmt, CppOmpDirective):
        loop_vars = _directive_loop_vars(stmt, target)
        if not loop_vars:
            return stmt
        new_payload = _add_omp_private(stmt.payload, sorted(loop_vars))
        if new_payload == stmt.payload:
            return stmt
        return replace(stmt, payload=new_payload)
    if isinstance(stmt, CppPreprocessorChoice):
        return CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(
                    directive=arm.directive,
                    body=[_with_loop_private(s, target) for s in arm.body],
                )
                for arm in stmt.arms
            ],
            end_directive=stmt.end_directive,
        )
    return stmt


def _inject_region_loop_private(
    pending: list[CppStatement],
    target: CppStatement,
) -> list[CppStatement]:
    """Privatize sequential loop indices of pending OpenMP pragmas."""
    return [_with_loop_private(p, target) for p in pending]


def _wrap_omp_blocks(
    stmts: list[CppStatement],
    constant_names: frozenset[str] = frozenset(),
    abi_companions: Mapping[str, tuple[str, ...]] | None = None,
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
                body = reattach_pending_omp_directives(
                    body, constant_names=constant_names, abi_companions=abi_companions,
                )
                if (constant_names or abi_companions) and _stmt_has_default_none(d):
                    from alforce.cpp_ir.analysis import collect_cpp_reference_bases

                    refs = collect_cpp_reference_bases(list(body))
                    if constant_names:
                        needed = sorted(refs & constant_names)
                        d = _directive_with_constant_shared(d, needed)
                    if abi_companions:
                        refs_lower = {r.lower(): r for r in refs}
                        d = _directive_with_abi_companions(d, refs_lower, abi_companions)
                updated = _with_loop_private(d, CppCompound(stmts=body))
                if isinstance(updated, CppOmpDirective):
                    d = updated
                dst = frames[-1][2] if frames else result
                loop_insert_at = _find_single_loop_insert_idx(body)
                if len(body) == 1 and isinstance(body[0], CppCompound) and (
                    inner_insert_at := _find_single_loop_insert_idx(body[0].stmts)
                ) is not None:
                    hoisted_d = _directive_with_prelude_shared(
                        d, body[0].stmts[:inner_insert_at], body[0].stmts[inner_insert_at:],
                    )
                    placed = _insert_before_last_loop([hoisted_d], body[0])
                    if placed is not None:
                        dst.extend(placed)
                    else:
                        dst.append(d)
                        dst.extend(body)
                elif loop_insert_at is not None:
                    d = _directive_with_prelude_shared(
                        d, body[:loop_insert_at], body[loop_insert_at:],
                    )
                    dst.extend(body[:loop_insert_at])
                    dst.append(d)
                    dst.extend(body[loop_insert_at:])
                elif _is_single_omp_target(body):
                    dst.append(d)
                    dst.extend(body)
                else:
                    dst.append(d)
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
    constant_names: frozenset[str] = frozenset(),
    abi_companions: Mapping[str, tuple[str, ...]] | None = None,
) -> list[CppStatement]:
    """Pass pending OpenMP pragmas through preprocessor markers and loop bound declarations."""
    companions: Mapping[str, tuple[str, ...]] = abi_companions or {}
    stmts = _wrap_omp_blocks(stmts, constant_names=constant_names, abi_companions=companions)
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
                            arm.body, constant_names=constant_names, abi_companions=companions,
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
                    prelude_do_names = (
                        _do_prelude_decl_names(stmts[i:j])
                        | _do_prelude_decl_names(hoisted_collapse)
                    )
                    eff_constants = (
                        constant_names | frozenset(prelude_do_names)
                        if prelude_do_names
                        else constant_names
                    )
                    pending = _inject_region_loop_private(pending, stmts[j])
                    pending = _inject_region_shared(
                        pending, stmts[j], eff_constants, companions,
                    )
                    placed = _insert_before_last_loop([*hoisted_collapse, *pending], stmts[j])
                    if placed is not None:
                        out.extend(stmts[i:j])
                        out.extend(placed)
                        pending = []
                        i = j + 1
                        continue
            pending = _inject_region_loop_private(pending, st)
            pending = _inject_region_shared(pending, st, constant_names, companions)
            out.extend(pending)
            pending = []
        out.append(st)
        i += 1
    out.extend(pending)
    return _expand_omp_private_arrays(_expand_omp_array_reductions(out))
