"""Post-seal OpenMP sentinel directive lowering and loop attachment."""

from __future__ import annotations

from dataclasses import dataclass
import re

from alforce.abi.mangle import safe_ident as _safe_ident
from alforce.cpp_ir.expressions import CppBinaryOp, CppVariableRef
from alforce.cpp_ir.nodes import (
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
        return bool(set(_omp_construct_words(stmt.payload)) & _OMP_LOOP_NAMES)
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

        tail = _translate_reduction_operators(tail)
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
    words = _omp_construct_words(payload)
    if len(words) >= 2 and words[0] == "end":
        end_words = words[1:]
        if not (set(end_words) & _OMP_LOOP_NAMES):
            return [_CppOmpEndMarker(construct=end_words)]
        return []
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


def _wrap_omp_blocks(stmts: list[CppStatement]) -> list[CppStatement]:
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
            if words and words[0] not in _OMP_STANDALONE_DIRECTIVES and not (set(words) & _OMP_LOOP_NAMES):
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
                body = reattach_pending_omp_directives(body)
                dst = frames[-1][2] if frames else result
                loop_insert_at = _find_single_loop_insert_idx(body)
                if len(body) == 1 and isinstance(body[0], CppCompound) and _find_single_loop_insert_idx(body[0].stmts) is not None:
                    placed = _insert_before_last_loop([d], body[0])
                    if placed is not None:
                        dst.extend(placed)
                    else:
                        dst.append(d)
                        dst.extend(body)
                elif loop_insert_at is not None:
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


def reattach_pending_omp_directives(stmts: list[CppStatement]) -> list[CppStatement]:
    """Pass pending OpenMP pragmas through preprocessor markers and loop bound declarations."""
    stmts = _wrap_omp_blocks(stmts)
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
            if any(_is_loop_omp(p) for p in pending):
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
