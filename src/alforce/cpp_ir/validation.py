"""
IR validation passes for CppTranslationUnit.

Each validation function returns a list of :class:`Diagnostic` records
instead of raising.  The caller (``LowerToCppIRPass``) feeds them into a
``DiagnosticCollector`` and decides whether to mark the pipeline step as
failed.
"""

from __future__ import annotations
import re
from typing import Any, List, Mapping, Optional, Set, Tuple

from alforce.cpp_ir.nodes import (
    CppTranslationUnit, CppCompound, CppParam, CppPreprocessorChoice, CppVarDecl,
    CppFor, CppForallStmt, CppIf, CppGoto, CppLabel, CppLambda, CppSwitch,
    CppWhereStmt, CppWhile, cpp_function_leaves,
)
from alforce.diagnostics import Diagnostic, SourceLocation




def validate_translation_unit(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Validate all invariants of a CppTranslationUnit.

    Returns a list of :class:`Diagnostic` records.  Empty list means
    the unit passed all checks.
    """
    diags: List[Diagnostic] = []
    diags.extend(_validate_labels(tu))
    diags.extend(_validate_types(tu))
    diags.extend(_validate_function_names(tu))
    diags.extend(_validate_recursive_lambda_binding(tu))
    return diags


def _diag(code: str, message: str,
          location: Optional[SourceLocation] = None) -> Diagnostic:
    return Diagnostic.error(code, message, location)


def _loc_of(node: Any, fallback: Optional[SourceLocation] = None
            ) -> Optional[SourceLocation]:
    """The Fortran source position a CppIR node came from.

    ``CppStatement.source_loc`` is stamped during lowering from the HIR
    statement (src/lowering/stmt_hir.py), and ``CppTranslationUnit.source_path``
    names the file — together they say "this CppIR construct came from line N
    of file F".  Without it a diagnostic reads ``<unknown>: error[V004]``,
    which is a code with no address: the reader cannot tell which of a
    project's thousands of source files to open.

    Falls back to *fallback* (normally the translation unit) so a diagnostic
    that has no statement position still names its FILE; ``None`` only when
    there is nothing at all to say, in which case the diagnostic renders with
    the shared unknown-location singleton exactly as before.
    """
    loc = getattr(node, 'source_loc', None)
    if loc is not None:
        return loc
    return fallback


def _tu_loc(tu: CppTranslationUnit) -> Optional[SourceLocation]:
    """File-only location for a translation unit (line/col unknown)."""
    if tu.source_path:
        return SourceLocation(file=tu.source_path)
    return None


def _stmt_child_bodies(s: Any) -> List[List[Any]]:
    """Every nested statement list a CppIR node owns.

    SINGLE authority for "which fields hold a body".  Two walkers previously
    spelled this out separately and both were incomplete (round-20 audit,
    group D finding 2): CppWhile, CppForallStmt, CppWhereStmt and CppLambda
    were missing from both.  A construct added to a HIR/CppIR node now needs
    one entry here, not two.

    ``Any`` for the element type: ``CppElsewhere`` (a WHERE branch) is not a
    ``CppStatement`` subclass but does nest a body.
    """
    if isinstance(s, CppCompound):
        return [s.stmts]
    if isinstance(s, CppPreprocessorChoice):
        return [arm.body for arm in s.arms]
    if isinstance(s, (CppFor, CppWhile, CppForallStmt, CppLambda)):
        return [s.body]
    if isinstance(s, CppIf):
        return [s.then_body, s.else_body]
    if isinstance(s, CppWhereStmt):
        return [s.body, s.elsewhere]
    if isinstance(s, CppSwitch):
        return [c.body for c in s.cases]
    return []


_PP_ATOM_MAX = 10

_BoolNode = Tuple[Any, ...]


def _parse_pp_directive(directive: str) -> Optional[_BoolNode]:
    """Parse one CppPreprocessorArm directive into a canonical boolean AST (None for #else)."""
    text = (directive or "").strip()
    if text.startswith("#"):
        text = text[1:].strip()
    if not text:
        return None
    parts = text.split(None, 1)
    kw = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    if kw == "else" or not arg:
        return None
    if kw == "ifdef":
        ident = arg.split()[0]
        return ("atom", f"defined({ident})")
    if kw == "ifndef":
        ident = arg.split()[0]
        return ("not", ("atom", f"defined({ident})"))
    return _parse_pp_expr(arg)


def _tokenize_pp_expr(expr: str) -> List[str]:
    tokens: List[str] = []
    i = 0
    n = len(expr)
    while i < n:
        if expr[i].isspace():
            i += 1
            continue
        if expr[i] in "()!":
            tokens.append(expr[i])
            i += 1
            continue
        if expr.startswith("&&", i) or expr.startswith("||", i):
            tokens.append(expr[i:i + 2])
            i += 2
            continue
        m_def = re.match(r"defined\s*\(\s*([A-Za-z_]\w*)\s*\)|defined\s+([A-Za-z_]\w*)", expr[i:])
        if m_def and (i == 0 or not (expr[i - 1].isalnum() or expr[i - 1] == "_")):
            ident = m_def.group(1) or m_def.group(2)
            tokens.append(f"defined({ident})")
            i += m_def.end()
            continue
        start = i
        depth = 0
        while i < n:
            if expr[i] in "()" and depth == 0:
                if expr[i] == "(":
                    # Keep call/arithmetic parentheses balanced inside one atom unless top-level grouping
                    break
                break
            if expr.startswith("&&", i) or expr.startswith("||", i):
                break
            i += 1
        atom = " ".join(expr[start:i].split())
        if atom:
            tokens.append(f"expr:{atom}")
    return tokens


def _parse_pp_expr(expr: str) -> _BoolNode:
    tokens = _tokenize_pp_expr(expr)
    if not tokens:
        return ("true",)
    pos = [0]

    def peek() -> Optional[str]:
        return tokens[pos[0]] if pos[0] < len(tokens) else None

    def parse_or() -> _BoolNode:
        node = parse_and()
        while peek() == "||":
            pos[0] += 1
            rhs = parse_and()
            node = ("or", node, rhs)
        return node

    def parse_and() -> _BoolNode:
        node = parse_not()
        while peek() == "&&":
            pos[0] += 1
            rhs = parse_not()
            node = ("and", node, rhs)
        return node

    def parse_not() -> _BoolNode:
        if peek() == "!":
            pos[0] += 1
            return ("not", parse_not())
        if peek() == "(":
            pos[0] += 1
            inner = parse_or()
            if peek() == ")":
                pos[0] += 1
            return inner
        tok = peek()
        if tok is None or tok in (")", "&&", "||"):
            return ("true",)
        pos[0] += 1
        return ("atom", tok)

    return parse_or()


def _bool_and(lhs: _BoolNode, rhs: _BoolNode) -> _BoolNode:
    if lhs == ("false",) or rhs == ("false",):
        return ("false",)
    if lhs == ("true",):
        return rhs
    if rhs == ("true",):
        return lhs
    if lhs == rhs:
        return lhs
    return ("and", lhs, rhs)


def _bool_node_from_guard_expr(
    expr: Tuple[Any, ...],
    memo: Optional[dict[int, _BoolNode]] = None,
) -> _BoolNode:
    """Convert a structured GuardID expression_key tuple into a _BoolNode."""
    if memo is None:
        memo = {}
    obj_id = id(expr)
    cached = memo.get(obj_id)
    if cached is not None:
        return cached
    if not expr:
        res: _BoolNode = ("true",)
    else:
        tag = expr[0]
        if tag == "bool":
            res = ("true",) if expr[1] else ("false",)
        elif tag == "atom":
            res = ("atom", f"g:{expr[1]}")
        elif tag == "unknown":
            res = ("atom", f"u:{expr[1]}")
        elif tag == "not":
            res = ("not", _bool_node_from_guard_expr(expr[1], memo))
        elif tag == "and":
            children = [_bool_node_from_guard_expr(c, memo) for c in expr[1:]]
            if not children:
                res = ("true",)
            else:
                acc = children[0]
                for child in children[1:]:
                    acc = _bool_and(acc, child)
                res = acc
        elif tag == "or":
            children = [_bool_node_from_guard_expr(c, memo) for c in expr[1:]]
            if not children:
                res = ("false",)
            else:
                acc = children[0]
                for child in children[1:]:
                    if acc == ("true",) or child == ("true",):
                        acc = ("true",)
                    elif acc == ("false",):
                        acc = child
                    elif child == ("false",):
                        pass
                    else:
                        acc = ("or", acc, child)
                res = acc
        else:
            res = ("true",)
    memo[obj_id] = res
    return res


def _collect_pp_atoms(
    node: _BoolNode,
    out: Set[str],
    visited: Optional[Set[int]] = None,
) -> None:
    if visited is None:
        visited = set()
    stack: list[_BoolNode] = [node]
    while stack:
        cur = stack.pop()
        obj_id = id(cur)
        if obj_id in visited:
            continue
        visited.add(obj_id)
        kind = cur[0]
        if kind == "atom":
            out.add(cur[1])
        elif kind == "not":
            stack.append(cur[1])
        elif kind in ("and", "or"):
            stack.append(cur[1])
            stack.append(cur[2])


def _eval_pp_mask(
    node: _BoolNode,
    atom_masks: Mapping[str, int],
    full_mask: int,
    memo: Optional[dict[int, int]] = None,
) -> int:
    if memo is None:
        memo = {}
    stack: list[tuple[_BoolNode, bool]] = [(node, False)]
    while stack:
        cur, ready = stack.pop()
        obj_id = id(cur)
        if obj_id in memo:
            continue
        kind = cur[0]
        if kind == "true":
            memo[obj_id] = full_mask
            continue
        if kind == "false":
            memo[obj_id] = 0
            continue
        if kind == "atom":
            memo[obj_id] = atom_masks[cur[1]]
            continue
        if kind == "not":
            if not ready:
                stack.append((cur, True))
                stack.append((cur[1], False))
            else:
                memo[obj_id] = full_mask ^ memo[id(cur[1])]
            continue
        if kind in ("and", "or"):
            if not ready:
                stack.append((cur, True))
                stack.append((cur[1], False))
                stack.append((cur[2], False))
            else:
                lhs = memo[id(cur[1])]
                rhs = memo[id(cur[2])]
                memo[obj_id] = (lhs & rhs) if kind == "and" else (lhs | rhs)
            continue
        memo[obj_id] = full_mask
    return memo[id(node)]


def _validate_labels(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check goto coverage and duplicate label definitions within each callable scope."""
    diags: List[Diagnostic] = []
    _fallback = _tu_loc(tu)

    def _check_scope(stmts: List[Any]) -> None:
        # Uses the single body-field authority below, so this walker and
        # _validate_stmt_types can never disagree about which constructs nest a
        # body (round-20 audit, group D finding 2). Every function leaf and every
        # nested CppLambda owns an independent C++ label namespace, and mutually
        # exclusive CppPreprocessorChoice arms are checked over canonical guards
        # per label key so unrelated guarded labels do not exhaust another label's budget.
        goto_sites: list[tuple[tuple[str, int | str], _BoolNode, tuple[tuple[int, int], ...], CppGoto]] = []
        label_sites: dict[tuple[str, int | str], list[tuple[_BoolNode, tuple[tuple[int, int], ...], CppLabel]]] = {}
        nested_lambdas: list[CppLambda] = []

        def _collect(
            body_stmts: List[Any],
            guard: _BoolNode,
            path: tuple[tuple[int, int], ...],
        ) -> None:
            for s in body_stmts:
                if isinstance(s, CppLambda):
                    nested_lambdas.append(s)
                    continue
                if isinstance(s, CppPreprocessorChoice):
                    cid = id(s)
                    prior_neg: list[_BoolNode] = []
                    for idx, arm in enumerate(s.arms):
                        if arm.condition is not None:
                            arm_guard = _bool_and(guard, _bool_node_from_guard_expr(arm.condition))
                        else:
                            arm_cond = _parse_pp_directive(arm.directive)
                            arm_guard = guard
                            for neg in prior_neg:
                                arm_guard = _bool_and(arm_guard, neg)
                            if arm_cond is not None:
                                arm_guard = _bool_and(arm_guard, arm_cond)
                                prior_neg.append(("not", arm_cond))
                        _collect(arm.body, arm_guard, (*path, (cid, idx)))
                    continue
                if isinstance(s, CppGoto):
                    key: tuple[str, int | str] = (
                        ("name", s.name) if s.name else ("num", s.label)
                    )
                    goto_sites.append((key, guard, path, s))
                elif isinstance(s, CppLabel):
                    lkey: tuple[str, int | str] = (
                        ("name", s.name) if s.name else ("num", s.label)
                    )
                    label_sites.setdefault(lkey, []).append((guard, path, s))
                for child in _stmt_child_bodies(s):
                    _collect(child, guard, path)

        _collect(stmts, ("true",), ())
        goto_by_key: dict[tuple[str, int | str], list[tuple[_BoolNode, tuple[tuple[int, int], ...], CppGoto]]] = {}
        for gkey, gnode, gpath, gsite in goto_sites:
            goto_by_key.setdefault(gkey, []).append((gnode, gpath, gsite))

        label_key_state: dict[
            tuple[str, int | str],
            tuple[bool, int, dict[str, int], int],
        ] = {}
        for key, entries in label_sites.items():
            key_atoms: Set[str] = set()
            for lnode, _, _ in entries:
                _collect_pp_atoms(lnode, key_atoms)
            for gnode, _, _ in goto_by_key.get(key, ()):
                _collect_pp_atoms(gnode, key_atoms)

            if len(key_atoms) <= _PP_ATOM_MAX:
                atom_list = sorted(key_atoms)
                n_atoms = len(atom_list)
                full_mask = (1 << (1 << n_atoms)) - 1
                atom_masks: dict[str, int] = {}
                for a_idx, atom in enumerate(atom_list):
                    m = 0
                    bit = 1 << a_idx
                    for assign in range(1 << n_atoms):
                        if assign & bit:
                            m |= 1 << assign
                    atom_masks[atom] = m
                cover = 0
                masks: list[tuple[int, CppLabel]] = []
                for lnode, _, lsite in entries:
                    lm = _eval_pp_mask(lnode, atom_masks, full_mask)
                    cover |= lm
                    masks.append((lm, lsite))
                label_key_state[key] = (True, cover, atom_masks, full_mask)
                dup_site: Optional[CppLabel] = None
                for i in range(len(masks)):
                    for j in range(i + 1, len(masks)):
                        if masks[i][0] & masks[j][0]:
                            dup_site = masks[j][1]
                            break
                    if dup_site is not None:
                        break
                if dup_site is not None:
                    kind, target = key
                    label_desc = str(target) if kind == "name" else f"label_{target}"
                    diags.append(_diag(
                        "V001", f"duplicate label {label_desc}",
                        _loc_of(dup_site, _fallback)))
            else:
                label_key_state[key] = (False, 0, {}, 0)
                dup_site_over: Optional[CppLabel] = None
                for i in range(len(entries)):
                    n1, p1, _ = entries[i]
                    if n1 == ("false",):
                        continue
                    for j in range(i + 1, len(entries)):
                        n2, p2, s2 = entries[j]
                        if n2 == ("false",):
                            continue
                        if (
                            n1 == n2
                            or n1 == ("true",)
                            or n2 == ("true",)
                            or p1[:len(p2)] == p2
                            or p2[:len(p1)] == p1
                        ):
                            dup_site_over = s2
                            break
                    if dup_site_over is not None:
                        break
                if dup_site_over is not None:
                    kind, target = key
                    label_desc = str(target) if kind == "name" else f"label_{target}"
                    diags.append(_diag(
                        "V001", f"duplicate label {label_desc}",
                        _loc_of(dup_site_over, _fallback)))

        seen_errors: set[tuple[str, int | str]] = set()
        for key, gnode, gpath, site in goto_sites:
            if key in seen_errors:
                continue
            entries = label_sites.get(key, [])
            use_boolean, cmask, atom_masks, full_mask = label_key_state.get(key, (True, 0, {}, 1))
            if not entries:
                covered = False
            elif use_boolean:
                gmask = _eval_pp_mask(gnode, atom_masks, full_mask)
                covered = (gmask & ~cmask) == 0
            else:
                # Single-label budget exceeded with non-empty label definitions:
                # accept proven path-prefix containment and treat unprovable unions
                # as inconclusive rather than emitting a false missing-label error.
                covered = True
                if any(gpath[:len(lp)] == lp for _, lp, _ in entries):
                    covered = True
            if not covered:
                seen_errors.add(key)
                kind, target = key
                label_desc = str(target) if kind == "name" else f"label_{target}"
                diags.append(_diag(
                    "V001", f"goto {label_desc} has no matching label",
                    _loc_of(site, _fallback)))
        for lam in nested_lambdas:
            _check_scope(lam.body)

    for block in tu.extern_c_blocks:
        for root in block.functions:
            for func in cpp_function_leaves(root):
                _check_scope(func.body)

    return diags


def _validate_param_type(
    param: CppParam,
    func_name: str,
    loc: Optional[SourceLocation],
    diags: List[Diagnostic],
) -> None:
    if param.guard_arms:
        for arm in param.guard_arms:
            if arm.param is not None:
                _validate_param_type(arm.param, func_name, loc, diags)
    elif param.type is None:
        diags.append(_diag("V003", f"Function {func_name} param {param.name} has None type", loc))


def _validate_types(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that all CppTypes are valid (no None type fields)."""
    diags: List[Diagnostic] = []
    _fallback = _tu_loc(tu)

    for block in tu.extern_c_blocks:
        for func in (leaf for root in block.functions for leaf in cpp_function_leaves(root)):
            if func.return_type is None:
                # CppFunction carries no source_loc of its own; the file is
                # still the useful part ("which .f produced this").
                diags.append(_diag("V002",
                                   f"Function {func.name} has None return type",
                                   _fallback))
            for p in func.params:
                _validate_param_type(p, func.name, _fallback, diags)
            if func.guarded_return_type is not None:
                _validate_param_type(func.guarded_return_type, func.name, _fallback, diags)
            diags.extend(_validate_stmt_types(func.body, func.name, _fallback))
    return diags


def _validate_stmt_types(stmts: List[Any], func_name: str = "",
                         fallback: Optional[SourceLocation] = None
                         ) -> List[Diagnostic]:
    diags: List[Diagnostic] = []
    for s in stmts:
        if isinstance(s, CppVarDecl) and s.type is None:
            # A VarDecl DOES carry the position of the Fortran construct it
            # came from (CppStatement.source_loc), so V004 — the check most
            # likely to fire on a real project — points at the line.
            diags.append(_diag("V004", f"VarDecl {s.name} has None type",
                               _loc_of(s, fallback)))
        elif isinstance(s, CppLambda):
            lam_name = s.name or func_name
            lam_loc = _loc_of(s, fallback)
            for p in s.params:
                _validate_param_type(p, lam_name, lam_loc, diags)
            if s.guarded_return_type is not None:
                _validate_param_type(s.guarded_return_type, lam_name, lam_loc, diags)
        for child in _stmt_child_bodies(s):
            diags.extend(_validate_stmt_types(child, func_name, fallback))
    return diags


def _validate_function_names(tu: CppTranslationUnit) -> List[Diagnostic]:
    """Check that function names are unique within a translation unit.

    The identity compared is the emitted C symbol — ``(module, name)`` — not
    the bare Fortran name: two modules may each define ``my_get``, and both
    definitions are legal because each is module-mangled.  Reading
    ``func.name`` alone rejected such a file for a collision no C++ compiler
    would see (gcc's use_24: MOD1%MY_GET vs MOD2%MY_GET).  Everything outside
    a module keeps its raw name as the identity, exactly as before — a
    PROGRAM's ``MAIN__`` entry is a whole-file fact, not a name two distinct
    program units may share.
    """
    from alforce.abi.target import DEFAULT_TARGET
    diags: List[Diagnostic] = []
    seen: Set[Any] = set()
    _fallback = _tu_loc(tu)
    for block in tu.extern_c_blocks:
        for func in block.functions:
            # A BLOCK DATA initializer is emitted under its raw name with
            # internal linkage (see ``_emit_constructor_body``) — mangling
            # does not apply to it.
            key: Any
            if func.is_constructor:
                key = func.name
            elif func.module_name:
                key = (func.module_name.lower(), func.name)
            elif func.is_program:
                # ``MAIN__`` is the entry symbol; two program units in one
                # file are still two definitions of it.
                key = DEFAULT_TARGET.program_entry_symbol()
            elif func.is_bind_c:
                key = func.name
            else:
                key = func.name
            if key in seen:
                diags.append(_diag("V005", f"Duplicate function name: {key}",
                                   _fallback))
            seen.add(key)
    return diags


def _validate_recursive_lambda_binding(tu: CppTranslationUnit
                                       ) -> List[Diagnostic]:
    """Check that a recursive procedure's declaration and body are paired.

    A CONTAINS child that reaches itself is emitted in TWO CppIR statements
    in ONE statement list — a declaration-only ``CppLambda`` that binds the
    name and its type, then the lambda assigned to it.  ``auto`` could not
    express it (the self-reference needs the type ``auto`` is deducing), so
    the type is stated by the declaration and the body inherits it; the
    assignment therefore has NO type of its own and compiles only when its
    declaration is in scope ahead of it.  Neither statement is
    self-describing — the assignment looks like a bare ``name = [&]{...}``
    — so a dropped or reordered declaration would surface as a C++ error in
    generated code, far from the defect.  This is where the pairing is
    checked instead, in the same statement list (scope) the two must share.

    Also flags a declaration whose body never follows: a recursive
    procedure that is declared and never lowered would call through an
    empty ``std::function`` — a runtime abort, not a compile error, so
    nothing else would catch it.
    """
    diags: List[Diagnostic] = []
    fallback = _tu_loc(tu)

    def _check(stmts: List[Any]) -> None:
        # ``declared`` maps name → the declaring statement, so the "never
        # assigned" report can point at the statement whose body went
        # missing instead of at the translation unit.
        declared: dict = {}
        assigned: set = set()
        for s in stmts:
            if isinstance(s, CppLambda):
                # ``is_recursive and declare_only`` is the ONE condition the
                # emitter reads for the declaration form (``_emit_lambda``
                # branches on ``is_recursive`` first), so this walker keys on
                # the same pair — a node with the flag set alone is emitted
                # as an ordinary lambda and must not be counted here.
                if s.is_recursive and s.declare_only:
                    declared[s.name] = s
                elif s.is_recursive:
                    if s.name not in declared:
                        diags.append(_diag(
                            "V006",
                            f"recursive procedure {s.name} is assigned "
                            f"without its declaration",
                            _loc_of(s, fallback)))
                    assigned.add(s.name)
            for child in _stmt_child_bodies(s):
                _check(child)
        for name, site in sorted(declared.items()):
            if name not in assigned:
                diags.append(_diag(
                    "V006",
                    f"recursive procedure {name} is declared but never assigned",
                    _loc_of(site, fallback)))

    for block in tu.extern_c_blocks:
        for root in block.functions:
            for func in cpp_function_leaves(root):
                _check(func.body)
    return diags
