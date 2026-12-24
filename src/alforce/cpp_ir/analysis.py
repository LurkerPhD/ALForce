"""
CppIR-level analysis utilities — pure functions operating on CppIR trees.

These are NOT passes — they are general-purpose helper functions
for traversing and analyzing CppIR node structures.  Placed here
rather than in lowering/ or passes/ to avoid circular dependencies
and maintain clear layer separation.
"""

from __future__ import annotations
import re
from dataclasses import dataclass, fields, is_dataclass
from typing import Any, List, Sequence, Set

from alforce.cpp_ir.expressions import (
    CppExpression, CppNamedBase, CppVariableRef, CppFortranArrayRef, CppArrayRef,
    CppSubstringRef, CppSubstringWrite, CppSliceRef, CppRowRef,
    CppColRef, CppVoidPtrRef, CppFunctionCall, CppLambdaExpr,
)
from alforce.cpp_ir.nodes import (
    CppStatement, CppCompound, CppPreprocessorChoice, CppGoto, CppLabel, CppWriteStmt, CppReadStmt, CppOpenStmt,
    CppCloseStmt, CppInquireStmt, CppRewindStmt, CppBackspaceStmt,
    CppEndfileStmt, CppVarDecl, CppFor, CppLambda, CppOmpDirective,
    CppForallStmt, CppWhile, cpp_stmt_body_attrs,
)


_VAR_DECL_SKIP_FIELDS = frozenset({"name"})
_CASE_LIST_FIELDS = frozenset({"cases"})


def body_has_goto_to(stmts: List[CppStatement], target_label: int) -> bool:
    """Check if any CppGoto (recursive) targets the given label.

    Every container is reached through ``cpp_stmt_body_attrs`` — the CppIR
    authority — rather than a hand-written list.  The list that used to be
    here covered CppCompound/CppFor/CppWhile/CppIf/CppSwitch and omitted
    CppWhereStmt, CppForallStmt and CppLambda, so a GOTO inside a WHERE arm
    was invisible; the caller (``_lower_hir_do``) then stripped the DO's
    terminal label while the emitted C++ still jumped to it:

        error: label 'label_30' used but not defined

    and the unit was reported as converted without error (round-24 audit,
    F-6 — reproduced end to end through the ENTRY loader).

    ``cpp_ir`` may not import ``src.hir`` (layer contract, pyproject.toml), so
    this reads the CppIR authority; that is same-layer and free.
    """
    for s in stmts:
        if isinstance(s, CppGoto) and s.label == target_label:
            return True
        if isinstance(s, CppPreprocessorChoice) and any(
                body_has_goto_to(arm.body, target_label) for arm in s.arms):
            return True
        for _attr in cpp_stmt_body_attrs(s):
            _block = getattr(s, _attr, None)
            if _block and body_has_goto_to(_block, target_label):
                return True
    return False


def body_defines_label(stmts: List[CppStatement], target_label: int) -> bool:
    """Whether the tree already EMITS *target_label* (recursive).

    A Fortran DO's terminal statement may be SHARED by several loops
    (F2018 11.1.7.4.3): ``DO 60 J ... / DO 60 I ... / 60 CONTINUE``.  The
    terminal statement exists ONCE, in the innermost body, so only that loop
    may emit its label — each enclosing loop that also names it would emit a
    second ``label_60:`` in the same function, which no C++ compiler accepts
    (gap_dmfgr_2: "duplicate label 'label_60'").

    The scan recurses through ``cpp_stmt_body_attrs``, the same container
    authority :func:`body_has_goto_to` reads, so "does a GOTO target this
    label" and "is this label already emitted" cannot disagree about which
    blocks they looked in.
    """
    for s in stmts:
        if isinstance(s, CppLabel) and s.label == target_label:
            return True
        if isinstance(s, CppPreprocessorChoice) and any(
                body_defines_label(arm.body, target_label) for arm in s.arms):
            return True
        for _attr in cpp_stmt_body_attrs(s):
            _block = getattr(s, _attr, None)
            if _block and body_defines_label(_block, target_label):
                return True
    return False


def collect_cpp_var_names(stmts: List[CppStatement]) -> Set[str]:
    """Collect all variable reference names from a CppIR statement list.

    Recursively traverses the CppIR tree (statements and expressions) and
    returns the ``name`` of every referenced variable — covering scalar
    references (``CppVariableRef``), array references (``CppFortranArrayRef``
    / ``CppArrayRef``), character substrings (``CppSubstringRef`` /
    ``CppSubstringWrite``), slice/row/column references, and I/O statement
    variables (unit, internal file, IOSTAT).  Used by ENTRY lowering to
    determine which COMMON members an entry function body actually references,
    so that only those members receive F2C_COMMON bindings (a COMMON member
    used only in an array expression or I/O context never appears as a local
    ``CppVarDecl``).
    """
    names: Set[str] = set()
    for s in stmts:
        _visit_cpp_stmt(s, names)
    return names


def _visit_cpp_value(val: Any, names: Set[str]) -> None:
    """Recursively collect names from a dataclass field value."""
    if val is None:
        return
    if isinstance(val, CppExpression):
        _visit_cpp_expr(val, names)
    elif isinstance(val, CppStatement):
        _visit_cpp_stmt(val, names)
    elif isinstance(val, list):
        for item in val:
            _visit_cpp_value(item, names)


def _visit_cpp_expr(expr: Any, names: Set[str]) -> None:
    """Collect the name of one CppExpression (and its children)."""
    if isinstance(expr, _NAMED_EXPRS):
        if expr.name:
            names.add(expr.name)
    if is_dataclass(expr):
        for f in fields(expr):
            _visit_cpp_value(getattr(expr, f.name), names)


def _visit_cpp_stmt(stmt: Any, names: Set[str]) -> None:
    """Collect variable names from one CppStatement (and its children)."""
    if isinstance(stmt, _IO_STMTS):
        # unit may be a numeric literal ("6") or a variable; internal_file
        # may carry array-subscript syntax ("buf(1)").  Extract only the
        # leading identifier so variable names are collected either way.
        for field_name in ('unit', 'internal_file', 'iostat_var'):
            v = getattr(stmt, field_name, None)
            if isinstance(v, str) and v:
                m = _IDENT_RE.match(v)
                if m:
                    names.add(m.group(0))
    if is_dataclass(stmt):
        for f in fields(stmt):
            _visit_cpp_value(getattr(stmt, f.name), names)



_NAMED_EXPRS = (CppVariableRef, CppFortranArrayRef, CppArrayRef,
                CppSubstringRef, CppSubstringWrite, CppSliceRef,
                CppRowRef, CppColRef, CppVoidPtrRef)

_IO_STMTS = (CppWriteStmt, CppReadStmt, CppOpenStmt, CppCloseStmt,
             CppInquireStmt, CppRewindStmt, CppBackspaceStmt,
             CppEndfileStmt)

_IDENT_RE = re.compile(r'^[A-Za-z_]\w*')


def collect_cpp_reference_bases(stmts: List[CppStatement]) -> Set[str]:
    """Collect every named object base a CppIR statement list references.

    The value is the identifier the reference actually renders under (via
    ``CppNamedBase.reference_base()``), so callers that reason about the
    generated C++ names OpenMP sees — e.g. the data-sharing environment of a
    ``default(none)`` region — do not have to inspect rendered text.
    """
    bases: Set[str] = set()

    def _walk(val: Any) -> None:
        if val is None:
            return
        if isinstance(val, CppNamedBase):
            base = val.reference_base()
            if base:
                bases.add(base)
        elif isinstance(val, CppVoidPtrRef):
            if val.name:
                bases.add(val.name)
        elif isinstance(val, CppFunctionCall) and not val.is_intrinsic:
            if val.name:
                bases.add(val.name)
        if isinstance(val, (list, tuple)):
            for item in val:
                _walk(item)
        elif is_dataclass(val) and not isinstance(val, type):
            for f in fields(val):
                _walk(getattr(val, f.name))

    for s in stmts:
        _walk(s)
    return bases


@dataclass(frozen=True)
class CppRegionRefs:
    """Scope-aware classification of identifiers referenced in a CppIR region."""

    local_decls: frozenset[str]
    external_refs: frozenset[str]
    proc_calls: frozenset[str]


_FOR_LOCAL_DECL_RE = re.compile(
    r"^(?:const\s+)?(?:[\w:<>]+\s+)+([A-Za-z_]\w*)\s*="
)
_OMP_LOOP_WORDS_ANALYSIS = frozenset(("do", "for", "loop", "simd", "distribute", "taskloop"))
_OMP_COLLAPSE_ANALYSIS_RE = re.compile(r"\bcollapse\s*\(\s*(\d+)\s*\)", re.IGNORECASE)
_OMP_PRIVATE_ANALYSIS_RE = re.compile(r"\bprivate\s*\(([^)]*)\)", re.IGNORECASE)
_PARAM_IDENT_RE = re.compile(r"[A-Za-z_]\w*")


def _extract_omp_directives_analysis(stmt: Any) -> list[CppOmpDirective] | None:
    if isinstance(stmt, CppOmpDirective):
        return [stmt]
    if isinstance(stmt, CppPreprocessorChoice):
        found: list[CppOmpDirective] = []
        for arm in stmt.arms:
            for s in arm.body:
                inner = _extract_omp_directives_analysis(s)
                if inner is None:
                    return None
                found.extend(inner)
        return found
    return None


def _find_attached_loop_analysis(
    stmt: CppStatement,
) -> CppFor | CppWhile | CppForallStmt | None:
    if isinstance(stmt, (CppFor, CppWhile, CppForallStmt)):
        return stmt
    if isinstance(stmt, CppCompound):
        for idx in range(len(stmt.stmts) - 1, -1, -1):
            inner = _find_attached_loop_analysis(stmt.stmts[idx])
            if inner is not None:
                return inner
    return None


def _nested_omp_privatized_lower(
    directives: Sequence[CppOmpDirective],
    target: CppStatement,
) -> Set[str]:
    """Names privatized by a nested OpenMP construct (explicit private + assoc loops)."""
    priv: Set[str] = set()
    is_loop = False
    collapse_depth = 1
    for d in directives:
        if d.clauses is not None:
            for item in d.clauses.private:
                stripped = item.strip().lower()
                if stripped:
                    priv.add(stripped)
            head_words = [
                tok.split("(", 1)[0].lower()
                for tok in d.clauses.construct.split()
            ]
            if set(head_words) & _OMP_LOOP_WORDS_ANALYSIS:
                is_loop = True
            for ex in d.clauses.extra_clauses:
                m = _OMP_COLLAPSE_ANALYSIS_RE.search(ex)
                if m:
                    collapse_depth = max(collapse_depth, int(m.group(1)))
        else:
            for m in _OMP_PRIVATE_ANALYSIS_RE.finditer(d.payload):
                for part in m.group(1).split(","):
                    stripped = part.strip().lower()
                    if stripped:
                        priv.add(stripped)
            head_words = [
                tok.split("(", 1)[0].lower()
                for tok in d.payload.split()
            ]
            if set(head_words) & _OMP_LOOP_WORDS_ANALYSIS:
                is_loop = True
            for m in _OMP_COLLAPSE_ANALYSIS_RE.finditer(d.payload):
                collapse_depth = max(collapse_depth, int(m.group(1)))
    if is_loop:
        cur: Any = _find_attached_loop_analysis(target)
        rem = collapse_depth
        while rem > 0 and isinstance(cur, CppFor):
            if cur.iter_var:
                priv.add(cur.iter_var.lower())
            rem -= 1
            if rem > 0 and cur.body:
                cur = cur.body[-1]
            else:
                break
    return priv


def collect_cpp_region_refs(stmts: Sequence[CppStatement]) -> CppRegionRefs:
    """Collect local declarations, free object references, and non-intrinsic calls.

    Walks statements lexically so declarations inside nested blocks, lambda
    parameters, compiler-synthesized ``for``-loop index declarations, and
    variables privatized by nested OpenMP directives do not leak as external
    references of the enclosing region.
    """
    local_decls: Set[str] = set()
    external_refs: Set[str] = set()
    proc_calls: Set[str] = set()

    def _walk_expr(val: Any, scope_locals: Set[str]) -> None:
        if val is None:
            return
        if isinstance(val, CppLambdaExpr):
            child_locals = set(scope_locals)
            for param in val.params:
                tokens = _PARAM_IDENT_RE.findall(param)
                if tokens:
                    ident = tokens[-1]
                    local_decls.add(ident)
                    child_locals.add(ident.lower())
            if val.body is not None:
                _walk_expr(val.body, child_locals)
            return
        if isinstance(val, CppNamedBase):
            base = val.reference_base()
            if base and base.lower() not in scope_locals:
                external_refs.add(base)
        elif isinstance(val, CppVoidPtrRef):
            if val.name and val.name.lower() not in scope_locals:
                external_refs.add(val.name)
        elif isinstance(val, CppFunctionCall) and not val.is_intrinsic:
            if val.name and val.name.lower() not in scope_locals:
                proc_calls.add(val.name)
        if isinstance(val, (list, tuple)):
            for item in val:
                _walk_expr(item, scope_locals)
        elif is_dataclass(val) and not isinstance(val, type):
            for f in fields(val):
                _walk_expr(getattr(val, f.name), scope_locals)

    def _walk_stmt(stmt: Any, scope_locals: Set[str]) -> None:
        if isinstance(stmt, CppVarDecl):
            for f in fields(stmt):
                if f.name in _VAR_DECL_SKIP_FIELDS:
                    continue
                _walk_expr(getattr(stmt, f.name), scope_locals)
            if stmt.name:
                local_decls.add(stmt.name)
                scope_locals.add(stmt.name.lower())
            return
        if isinstance(stmt, CppCompound):
            _walk_seq(stmt.stmts, set(scope_locals))
            return
        if isinstance(stmt, CppFor):
            child_locals = set(scope_locals)
            if stmt.iter_var is None:
                m = _FOR_LOCAL_DECL_RE.match(stmt.init.strip())
                if m is not None:
                    ident = m.group(1)
                    local_decls.add(ident)
                    child_locals.add(ident.lower())
            elif stmt.iter_var.lower() not in scope_locals:
                external_refs.add(stmt.iter_var)
            if stmt.cond_obj is not None:
                _walk_expr(stmt.cond_obj, child_locals)
            _walk_seq(stmt.body, child_locals)
            return
        if isinstance(stmt, CppLambda):
            if stmt.name:
                local_decls.add(stmt.name)
                scope_locals.add(stmt.name.lower())
            child_locals = set(scope_locals)
            for p in stmt.params:
                if p.name:
                    local_decls.add(p.name)
                    child_locals.add(p.name.lower())
            _walk_seq(stmt.body, child_locals)
            return
        if isinstance(stmt, CppPreprocessorChoice):
            for arm in stmt.arms:
                _walk_seq(arm.body, set(scope_locals))
            return
        if isinstance(stmt, CppOmpDirective):
            return
        body_attrs = set(cpp_stmt_body_attrs(stmt))
        if is_dataclass(stmt) and not isinstance(stmt, type):
            for f in fields(stmt):
                if f.name in body_attrs:
                    continue
                val = getattr(stmt, f.name)
                if f.name in _CASE_LIST_FIELDS and isinstance(val, (list, tuple)):
                    continue
                _walk_expr(val, scope_locals)
            for attr in body_attrs:
                children = getattr(stmt, attr, None)
                if not children:
                    continue
                if attr == "cases":
                    for case in children:
                        if hasattr(case, "body"):
                            _walk_seq(case.body, set(scope_locals))
                else:
                    _walk_seq(children, set(scope_locals))

    def _walk_seq(seq: Sequence[CppStatement], scope_locals: Set[str]) -> None:
        idx = 0
        n = len(seq)
        while idx < n:
            st = seq[idx]
            directives = _extract_omp_directives_analysis(st)
            if directives is not None:
                j = idx + 1
                while j < n:
                    more = _extract_omp_directives_analysis(seq[j])
                    if not more:
                        break
                    directives.extend(more)
                    j += 1
                if j < n:
                    nested_priv = _nested_omp_privatized_lower(directives, seq[j])
                    _walk_stmt(seq[j], scope_locals | nested_priv)
                    idx = j + 1
                    continue
                idx = j
                continue
            _walk_stmt(st, scope_locals)
            idx += 1

    _walk_seq(stmts, set())
    return CppRegionRefs(
        local_decls=frozenset(local_decls),
        external_refs=frozenset(external_refs),
        proc_calls=frozenset(proc_calls),
    )
