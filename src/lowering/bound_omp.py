"""Post-seal OpenMP sentinel directive lowering and loop attachment."""

from __future__ import annotations

import re

from src.abi.mangle import safe_ident as _safe_ident
from src.cpp_ir.expressions import CppBinaryOp, CppVariableRef
from src.cpp_ir.nodes import (
    CppCompound,
    CppExprStmt,
    CppFor,
    CppForallStmt,
    CppOmpDirective,
    CppPreprocDirective,
    CppPreprocessorArm,
    CppPreprocessorChoice,
    CppStatement,
    CppVarDecl,
    CppWhile,
)

_OPENMP_GUARD_RE = re.compile(
    r"^#\s*(?:ifdef\s+_OPENMP|if\s+defined\s*\(\s*_OPENMP\s*\)|if\s+defined\s+_OPENMP)\s*$"
)

_OMP_DIRECTIVE_NAMES = frozenset((
    "parallel", "do", "sections", "workshare", "simd", "target", "teams",
    "distribute", "taskloop", "loop", "masked", "scope", "critical",
    "master", "barrier", "atomic", "task", "taskyield", "taskwait",
    "ordered", "single", "flush", "cancel", "end",
))

_OMP_SAME_SPELLING = _OMP_DIRECTIVE_NAMES - frozenset(("workshare", "do", "end"))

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
))


def omp_payload_to_c(payload: str) -> tuple[str | None, bool]:
    """Translate a Fortran OpenMP directive payload into ``(c_payload, mapped)``."""
    text = " ".join(payload.split()).lower()
    if text:
        name_end = 0
        for tok in text.split():
            if tok.split("(", 1)[0] in _OMP_DIRECTIVE_NAMES:
                name_end += len(tok) + 1
            else:
                break
        head, tail = text[:name_end], text[name_end:]

        def _mangle(match: re.Match[str]) -> str:
            word = match.group(0)
            if word in _OMP_CLAUSE_KEYWORDS:
                return word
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


def lower_omp_directive(payload: str) -> list[CppStatement]:
    """Lower an OpenMP sentinel directive payload into ``CppOmpDirective`` nodes."""
    c_payload, mapped = omp_payload_to_c(payload)
    if c_payload is None:
        return []
    return [CppOmpDirective(payload=c_payload, mapped=mapped)]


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
                stmt.stmts = [*stmt.stmts[:idx], *inner, *stmt.stmts[idx + 1:]]
                return [stmt]
    return None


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
    if all(isinstance(s, CppOmpDirective) for arm in choice.arms for s in arm.body):
        if (
            choice.arms
            and _OPENMP_GUARD_RE.match(choice.arms[0].directive.strip())
            and all(not arm.body for arm in choice.arms[1:])
        ):
            return "unwrap", list(choice.arms[0].body)
        return "choice", [choice]
    return "other", []


def reattach_pending_omp_directives(stmts: list[CppStatement]) -> list[CppStatement]:
    """Pass pending OpenMP pragmas through preprocessor markers and loop bound declarations."""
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
                        body=reattach_pending_omp_directives(arm.body),
                    )
                    for arm in st.arms
                ],
                end_directive=st.end_directive,
            )
        if pending:
            # Skip over hoisted DoLoop trip/bound VarDecls and init ExprStmts
            # so pragmas land directly on the loop statement rather than a decl.
            j = i
            while j < n and _is_loop_prelude_stmt(stmts[j]):
                j += 1
            if j < n and isinstance(stmts[j], (CppFor, CppWhile, CppForallStmt, CppCompound)):
                placed = _insert_before_last_loop(pending, stmts[j])
                if placed is not None:
                    out.extend(stmts[i:j])
                    out.extend(placed)
                    pending = []
                    i = j + 1
                    continue
            out.extend(pending)
            pending = []
        out.append(st)
        i += 1
    out.extend(pending)
    return out
