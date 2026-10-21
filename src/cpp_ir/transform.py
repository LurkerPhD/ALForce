"""
CppIR-level transformations (pure functions, no pass dependencies).

ALL CppIR tree rewrites, constant folding, alias dedup, and
pattern-matched optimizations live here — NOT in passes/ or lowering/.

Rationale:
  - passes/ may read ctx fields and schedule transforms, but must not
    construct CppIR nodes or regex-match rendered text.
  - lowering/ translates Fortran constructs to CppIR one node at a time
    and must not do cross-node optimization.

Every function in this module is a pure function: given a CppIR tree,
return a transformed CppIR tree.  No mutable state, no pass context.
"""

from __future__ import annotations
from dataclasses import fields, is_dataclass
import itertools
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from src.cpp_ir.expressions import (
    CppExpression, CppStringLiteral, CppBinaryOp, CppFunctionCall,
    CppVariableRef, CppLiteral, CppDataRef,
    CppReinterpretCast, CppArrayRef, CppFortranArrayRef,
    CppUnaryOp, CppStaticCast, CppDeref, CppAddrOf,
    CppMemberAccess, CppTemplateInstantiation, CppPtrAdd,
    CppF2CCommonBind, CppLambdaExpr, CppF2CAbiCall,
    CppSubstringRef, CppSubstringWrite, CppSliceRef,
)
from src.abi.names import F2C_INTEGER_CTOR, F2C_INTEGER_NAME, F2C_PTR_INT
from src.abi.target import DEFAULT_TARGET
from src.cpp_ir.nodes import (CppStatement, CppVarDecl, CppExprStmt,
                               CppFor, CppWhile, CppIf, CppCompound,
                               CppFunction, CppWriteStmt, CppSwitch,
                               CppForallStmt, CppGoto, CppLabel,
                               CppCommonBlock,
                               # The body-field authority for this layer.
                               cpp_stmt_body_attrs)
from src.cpp_ir.cpp_types import (CppType, CppFundamentalType, CppArrayType,
                                   CppReferenceType, CppTemplateType,
                                   CppNamedType, KIND_COMMON_REF)
from src.intrinsics import runtime_name as _runtime_name
from src.abi.mangle import safe_ident as _safe_ident
from src.pipeline_utils import try_int as _try_int
from src.symbol_table import ScopedSymbolTable
from src.abi.types import type_to_string
from src.type_mapping import (
    common_ref_type_name,
    int_type_name,
    module_array_is_farrs,
)


# ── Module-alias binding ──────────────────────────────────────────

_MODULE_NAMED_REFS = (CppVariableRef, CppArrayRef, CppSubstringRef,
                      CppSubstringWrite, CppSliceRef, CppFortranArrayRef)


def bind_module_aliases(stmts: List[CppStatement],
                        bindings: dict) -> List[CppStatement]:
    """Rewrite mangled ``F2C_ABI_MODULE(mod, name)`` refs to bound aliases.

    ``bindings`` maps ``(module, orig_name)`` → local alias name (the local
    spelling the using unit's ``USE`` statement gives the imported variable).
    Every named reference carrying that ``(module, orig_name)`` — the base of
    a scalar ref, array subscript, substring, or slice — has its
    ``module_name`` cleared and its ``name`` replaced by the alias, keeping
    the ``safe_name`` cache in sync.  The caller emits one
    ``auto &alias = F2C_ABI_MODULE(module, orig);`` declaration per binding
    at the top of the unit body, so the rewritten refs resolve against the
    local alias instead of re-rendering the mangled symbol at every use.

    Pure function: walks the CppIR tree (statements + expressions) via
    dataclass reflection, exactly like ``analysis.collect_cpp_var_names``.

    A module symbol reaches the emitted text by TWO routes, and both are
    rewritten here because they are the same reference:

    * as a **reference node** carrying ``module_name`` (``CppVariableRef``,
      ``CppArrayRef``, ...) — the ``_MODULE_NAMED_REFS`` branch; and
    * as **rendered text inside a string field** — an array extent
      (``CppArrayType.extents``), a slice bound (``CppSliceRange.lo/hi``),
      an I/O unit number (``CppWriteStmt.unit``).  Those strings are built by
      ``AbiTarget.module_symbol`` during type resolution and lowering, long
      before this pass, and a reference-node walk cannot see them: the
      reflection recursion stops at a ``str``.  The substitution search text
      therefore comes from that SAME authority (never a hand-written
      pattern), so the producer and this rewriter cannot drift apart.
    """
    def _rebind_text(text: str) -> str:
        for (module, orig), local in bindings.items():
            mangled = DEFAULT_TARGET.module_symbol(module, orig)
            if mangled in text:
                text = text.replace(mangled, local)
        return text

    def _visit(val: Any) -> None:
        if val is None:
            return
        if isinstance(val, _MODULE_NAMED_REFS) and val.module_name:
            local = bindings.get((val.module_name, val.name))
            if local is not None:
                val.module_name = ""
                val.name = local
                # ``safe_name`` is a per-class cache, not a contract: the
                # reference nodes that precompute one declare the field, the
                # rest (CppArrayRef, CppFortranArrayRef) render from ``name``
                # directly.  Keep the cache in sync only where it exists; the
                # write goes through setattr because the guard is a runtime
                # hasattr across a union of unrelated classes.
                if hasattr(val, 'safe_name'):
                    from src.abi.mangle import safe_ident
                    setattr(val, 'safe_name', safe_ident(local))
        if is_dataclass(val):
            for f in fields(val):
                child = getattr(val, f.name)
                if isinstance(child, str):
                    new = _rebind_text(child)
                    if new != child:
                        setattr(val, f.name, new)
                else:
                    _visit(child)
        elif isinstance(val, list):
            for i, item in enumerate(val):
                if isinstance(item, str):
                    new = _rebind_text(item)
                    if new != item:
                        val[i] = new
                else:
                    _visit(item)

    for s in stmts:
        _visit(s)
    return stmts

def as_string_literal(expr: CppExpression) -> Optional[CppStringLiteral]:
    """*expr* viewed as a C++ string literal, or ``None`` when it is not one.

    This IR spells a C++ string literal two ways, and the folder has to know
    both — its whole job is to keep invalid ``const char* + const char*`` out
    of the generated C++, which it can only do for literals it recognises:

    * ``CppStringLiteral`` — what a CHARACTER literal lowered from Fortran
      source becomes (``_lower_char_literal``);
    * a generic ``CppLiteral`` whose value is the quoted literal text, which
      is how an inlined USE-imported CHARACTER PARAMETER arrives
      (``external_module_var_ref`` hands over the constant renderer's text).
      ``CppLiteral`` is documented as "A literal value (number, string,
      etc.)", so a quoted value IS its string case.

    The second spelling carries no type tag that can be trusted for this
    question: ``lit_type`` labels the INITIALIZER, so it is empty on a
    constant whose value was folded from a constant expression
    (``character(len=*), parameter :: pair = 'a'//'b'``).  The rendering is
    what decides — a double-quoted C++ literal is a string literal whatever
    produced it.  A single-quoted value is a C++ character constant (a
    different type), and is not one.

    The returned node is the same literal in the canonical spelling; it is a
    view, so callers that need the original node must keep their own
    reference.
    """
    if isinstance(expr, CppStringLiteral):
        return expr
    if (isinstance(expr, CppLiteral)
            and len(expr.value) >= 2
            and expr.value.startswith('"') and expr.value.endswith('"')):
        return CppStringLiteral(value=expr.value)
    return None


def constant_fold_string_concat(
    left: CppExpression, right: CppExpression, op: str
) -> Optional[CppExpression]:
    """Fold two consecutive string literals into one at compile time.

    ``"Open" // "AI"`` → ``CppStringLiteral("OpenAI")``.
    Avoids invalid C++ ``const char* + const char*``.

    When folding is not possible (not both literals), wraps string
    literals in ``std::string(...)`` so mixed-type concatenation
    (e.g. ``const char* + fstring<N>``) resolves via overloads.  "Is this
    operand a string literal?" is answered by ``as_string_literal``, the one
    place that knows both node spellings — a literal that this folder does
    not recognise is emitted as a bare operand, and two of those side by side
    do not compile.

    Returns ``None`` if the operation is not string concatenation,
    allowing the caller to fall through to normal binary op lowering.  The
    successful results are a ``CppStringLiteral`` (the folded constant) or a
    ``CppBinaryOp`` (the wrapped operands), so the return type is the
    ``CppExpression`` base rather than the narrower ``CppBinaryOp``.
    """
    if op != "//":
        return None

    l_lit = as_string_literal(left)
    r_lit = as_string_literal(right)

    if l_lit is not None and r_lit is not None:
        # The operands' text is already C-escaped; take each interior with the
        # delimiter-positional accessor, so an escaped quote at the end of
        # either operand survives (`strip('"')` would eat it and the closing
        # delimiter with it).
        l_val = l_lit.interior()
        r_val = r_lit.interior()
        return CppStringLiteral(value=f'"{l_val}{r_val}"')

    wrapped_left: CppExpression = left
    wrapped_right: CppExpression = right
    if l_lit is not None:
        wrapped_left = CppFunctionCall(name="std::string", args=[left])
    if r_lit is not None:
        wrapped_right = CppFunctionCall(name="std::string", args=[right])

    if wrapped_left is not left or wrapped_right is not right:
        return CppBinaryOp(left=wrapped_left, op=" + ", right=wrapped_right)

    return None


def remove_cpp_var_decls(
    body: List[CppStatement], remove_names: Set[str]
) -> List[CppStatement]:
    """Remove ``CppVarDecl`` nodes whose lowercased name is in ``remove_names``.

    Used by EQUIVALENCE lowering: aliased variables get reference aliases
    instead of their own storage, so their declarations must be removed.
    """
    return [
        s for s in body
        if not (isinstance(s, CppVarDecl) and s.name.lower() in remove_names)
    ]


def find_var_decl_insert_pos(body: List[CppStatement]) -> int:
    """Find insertion position after the last ``CppVarDecl`` in the initial block.

    Stops at the first non-declaration statement to avoid being pushed
    past executable statements by later declarations (e.g. DO loop vars).
    Returns index in ``[0, len(body)]``.
    """
    pos = 0
    for i, s in enumerate(body):
        if isinstance(s, CppVarDecl):
            pos = i + 1
        else:
            break
    return pos


def dedup_stmt_by_text(
    stmts: List[CppStatement], match_text: str
) -> bool:
    """True if any statement declares a variable named ``match_text``.

    Structured replacement for the old repr-substring check (audit
    finding 21): ``str(s)`` is a dataclass repr, and a substring match
    could misfire (the name appearing inside some other field's value).
    All callers pass a buffer/variable name and mean 'a declaration with
    this exact name already exists'.
    """
    return any(isinstance(s, CppVarDecl) and s.name == match_text
               for s in stmts)


# ── Cray pointer structured pattern matchers ──────────────────────
#
# These inspect CppIR expression trees directly.  The old text-regex
# matchers were removed: regex-on-render is forbidden (铁律 6) — a
# structured check is equivalent for the simple cases the fixup supports
# and cannot silently mis-parse a rendered string.

_ASSIGN_OP = " = "

# Runtime names come from the single authoritative intrinsic table
# (src/intrinsics.py) — never hardcode "f2c::..." strings here (铁律 2).
_LOC_RUNTIME_NAMES = (_runtime_name("LOC"),)
_MALLOC_RUNTIME_NAMES = (_runtime_name("MALLOC"),)


def match_loc_assignment(expr: CppExpression) -> Optional[Tuple[str, str]]:
    """Match ``name = f2c::loc(var)`` in a structured CppIR expression.

    Returns ``(lhs_name, rhs_name)`` or ``None`` — the matcher only answers
    the matching question.  The loc target's parent module (``module_name``
    on the target ``CppVariableRef``, set by lowering for an own-module /
    external-module PUBLIC variable) is read by the rewrite at the single
    place that needs it, directly off the original expression.
    """
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return None
    rhs = expr.right
    if (isinstance(expr.left, CppVariableRef)
            and isinstance(rhs, CppFunctionCall)
            and rhs.name in _LOC_RUNTIME_NAMES
            and len(rhs.args) == 1
            and isinstance(rhs.args[0], CppVariableRef)):
        t = rhs.args[0]
        return (expr.left.name.lower(), t.name.lower())
    return None


def match_malloc_call(expr: CppExpression, ptr_name: str) -> bool:
    """Check if *expr* is ``ptr_name = f2c::malloc(...)`` (or an alias)."""
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return False
    rhs = expr.right
    return (isinstance(expr.left, CppVariableRef)
            and expr.left.name.lower() == ptr_name.lower()
            and isinstance(rhs, CppFunctionCall)
            and rhs.name in _MALLOC_RUNTIME_NAMES)


def match_any_assignment(
        expr: CppExpression, target_names: set
) -> Optional[Tuple[str, Optional[CppExpression]]]:
    """Match ``name = <expr>`` where ``name`` is in ``target_names``.

    Returns ``(matched_name, rhs_expr)`` or ``None``.  ``rhs_expr`` is itself
    Optional: ``CppBinaryOp.right`` is an optional field, and a matched
    assignment whose right side was never filled in is reported as such
    rather than papered over.
    """
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return None
    if isinstance(expr.left, CppVariableRef) and expr.left.name.lower() in target_names:
        return (expr.left.name.lower(), expr.right)
    return None


def _iter_subexprs(expr: CppExpression) -> Iterator[CppExpression]:
    """Yield *expr* and every descendant ``CppExpression`` node (pre-order)."""
    if expr is None:
        return
    yield expr
    for child in _expr_children(expr):
        yield from _iter_subexprs(child)


def _expr_children(expr: CppExpression) -> List[CppExpression]:
    """Return the immediate child ``CppExpression`` nodes of *expr*.

    Every child SLOT in this IR is an optional field (``CppBinaryOp.left``,
    ``CppUnaryOp.operand``, ``CppDataRef.inner``, ``CppMemberAccess.target``,
    ``CppPtrAdd.base``), but every consumer walks the result as
    ``CppExpression``.  The unset slots are therefore dropped here — the one
    boundary that decides what counts as a child, and the honest answer: an
    unset slot is not a node.
    """
    if isinstance(expr, CppBinaryOp):
        return [c for c in (expr.left, expr.right) if c is not None]
    if isinstance(expr, CppUnaryOp):
        return [expr.operand] if expr.operand is not None else []
    if isinstance(expr, (CppReinterpretCast, CppStaticCast, CppDataRef,
                         CppAddrOf, CppDeref)):
        return [expr.inner] if expr.inner is not None else []
    if isinstance(expr, CppFunctionCall):
        return list(expr.args)
    if isinstance(expr, (CppArrayRef, CppFortranArrayRef)):
        return list(expr.indices)
    if isinstance(expr, CppMemberAccess):
        return [expr.target] if expr.target is not None else []
    if isinstance(expr, CppPtrAdd):
        return [expr.base] if expr.base is not None else []
    if isinstance(expr, CppTemplateInstantiation):
        return list(expr.ctor_args)
    return []


def match_reinterpret_to_data(expr: CppExpression) -> Optional[str]:
    """Match ``reinterpret_cast<char*>(var.data())`` anywhere in *expr*.

    The target cast may be nested inside a dereference or a larger
    expression (e.g. ``*reinterpret_cast<T*>(reinterpret_cast<char*>(v.data()) + 0)``),
    so this searches the whole tree rather than only the top-level node —
    matching the previous ``re.search`` semantics on rendered text.

    Returns the variable name or ``None``.
    """
    for e in _iter_subexprs(expr):
        if (isinstance(e, CppReinterpretCast)
                and e.target_type == "char*"
                and isinstance(e.inner, CppDataRef)
                and isinstance(e.inner.inner, CppVariableRef)):
            return e.inner.inner.name.lower()
    return None


def match_equiv_assignment(expr: CppExpression, equiv_name: str) -> bool:
    """Match ``equiv_name(args) = <expr>`` as a structured expression."""
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return False
    lhs = expr.left
    if isinstance(lhs, (CppArrayRef, CppFortranArrayRef)):
        return lhs.name.lower() == equiv_name.lower()
    if isinstance(lhs, CppFunctionCall):
        return lhs.name.lower() == equiv_name.lower()
    return False


# ── DATA initialization rewrite ────────────────────────────────


def dedup_cpp_var_decls(body: List[CppStatement],
                        _seen: Optional[Set[str]] = None) -> List[CppStatement]:
    """Remove duplicate ``CppVarDecl`` nodes (same name, keep first).

    Recursively traverses into ``CppFor.body``, ``CppWhile.body``,
    ``CppIf.then_body``/``else_body``, and ``CppCompound.stmts``
    so that DO loop variable declarations nested inside loop bodies
    are removed when an outer declaration already exists (Fortran
    has no block scoping — all variables are function-scoped).
    """
    if _seen is None:
        _seen = set()
    result = []
    for s in body:
        if (isinstance(s, CppVarDecl) and s.name.lower() in _seen
                and not getattr(s, 'is_shadow', False)):
            # A deliberate inner-scope shadow (a SELECT TYPE branch's
            # guard-typed view of the selector) is not a duplicate: C++
            # block scope is what makes it the right binding, and dropping
            # it would leave the branch reading the descriptor.
            continue
        if isinstance(s, CppVarDecl) and not getattr(s, 'is_shadow', False):
            _seen.add(s.name.lower())
        else:
            # Every nested body, through the shared authority (src/cpp_ir/
            # nodes.py).  The if/elif chain this replaced listed CppFor /
            # CppWhile / CppIf / CppCompound and silently skipped
            # CppWhereStmt, CppForallStmt and CppSwitch (round-21 audit,
            # H-8: a duplicate declaration inside a WHERE body survived).
            # A CppCompound gets a COPY of the seen set: a brace block is the
            # one construct that really does scope, so a name declared in it
            # must not suppress an outer one (preserved from the chain).
            for _attr in cpp_stmt_body_attrs(s):
                _children = getattr(s, _attr, None) or []
                _sub = set(_seen) if isinstance(s, CppCompound) else _seen
                setattr(s, _attr, dedup_cpp_var_decls(_children, _sub))
        result.append(s)
    return result


def build_array_static_init_list(cpp_type: CppType,
                                 pos_vals: dict) -> Optional[str]:
    """Full initializer-list string for a static array's compile-time init.

    ``pos_vals`` maps 0-based flat storage positions to rendered C++ values.
    Unmentioned positions are zero-initialized, matching Fortran's static
    array-initialization rule.  The zero expression is element-type
    dependent: arithmetic elements use ``0``; CHARACTER elements
    (``f2c::fstring<N>``) must value-initialize via the default ctor — an
    int ``0`` literal is ambiguous between ``fstring(char)`` and
    ``fstring(const char*)`` and fails to compile.

    Returns None when the extent is symbolic (no compile-time known size).
    """
    if not isinstance(cpp_type, CppArrayType) or not cpp_type.extents:
        return None
    total = 1
    for e in cpp_type.extents:
        t = _try_int(e)
        if t is None:
            return None
        total *= t
    from src.cpp_ir.cpp_types import CppStringType as _CppStrT
    if isinstance(cpp_type.element_type, _CppStrT):
        hole_zero = f"{type_to_string(cpp_type.element_type)}()"
    else:
        hole_zero = "0"
    vals = [pos_vals.get(pos, hole_zero) for pos in range(total)]
    return "{" + ", ".join(vals) + "}"


def apply_data_inits(
    body: List[CppStatement],
    local_data_inits: Dict[str, str],
    is_commontype_fn: Optional[Callable[[CppType], bool]] = None,
    static_data_inited: Optional[set] = None
) -> List[CppStatement]:
    """Apply DATA initializer values to local variable declarations.

    For each ``CppVarDecl`` whose lowercased name matches a DATA init key:
    - If the variable is a COMMON member (checked by ``is_commontype_fn``):
      emit a separate assignment **after** the declaration.
    - Otherwise: set the declaration's ``init_expr`` to the DATA literal
      and mark it ``is_static=True``.

    Also deduplicates simple ``name = literal;`` statements that are already
    covered by DATA initialization — but only while the variable is still
    provably holding its DATA value (no intervening write).  A later
    identical assignment (e.g. ``X = 5`` after ``X = 7`` with DATA X/5/) is a
    real runtime write restoring the initial state and must be kept.

    ``is_commontype_fn`` is a callable ``(cpp_type) -> bool`` that returns
    True if the type is a COMMON reference type.  Defaults to always False.

    ``static_data_inited`` is a set of lowercased C++ declaration names whose
    DATA value was already applied as a compile-time static initializer of
    the EQUIVALENCE storage carrier — for those, the reference alias must
    NOT emit a runtime write-through assignment (it would reset the SAVE
    state on every call).
    """
    if is_commontype_fn is None:
        def is_commontype_fn(_: Any) -> bool:
            return False
    if not local_data_inits:
        return body
    if static_data_inited is None:
        static_data_inited = set()

    new_body: List[CppStatement] = []
    written: Set[str] = set()  # DATA vars written by an executable statement
    for s in body:
        if isinstance(s, CppVarDecl) and s.name.lower() in local_data_inits:
            # Expanded DATA-init assignments (COMMON/array/reference cases)
            # are initialization, not runtime writes — appended directly and
            # excluded from the dedup/written tracking below.
            new_body.extend(_apply_data_init_to_decl(
                s, local_data_inits[s.name.lower()], is_commontype_fn,
                static_data_inited))
        elif isinstance(s, CppExprStmt):
            eo = s.expr_obj
            if (isinstance(eo, CppBinaryOp) and eo.op == _ASSIGN_OP
                    and isinstance(eo.left, CppVariableRef)
                    and eo.left.name.lower() in local_data_inits):
                vn = eo.left.name.lower()
                dv = local_data_inits[vn]
                # Function-call DATA inits (f2c::hollerith) can't be static
                # initializers — the body assignment must always be kept.
                if (isinstance(eo.right, CppLiteral)
                        and eo.right.value.strip() == dv
                        and vn not in written
                        and '(' not in dv.lstrip()):
                    continue  # redundant — DATA init already sets this value
                written.add(vn)
            else:
                # Array-element assignment `arr(1) = x` writes ONLY `arr` —
                # a deterministic single-variable write.  It must not
                # disqualify DATA dedup for other variables (e.g. a scalar
                # DATA init following an array DATA statement with
                # function-call / Hollerith values).
                if (isinstance(eo, CppBinaryOp) and eo.op == _ASSIGN_OP
                        and isinstance(eo.left, CppFunctionCall)):
                    _aname = eo.left.name.lower()
                    if _aname in local_data_inits:
                        written.add(_aname)
                else:
                    # Side-effecting expression (call, compound assign, ...):
                    # may write a DATA variable — conservatively disqualify
                    # dedup.
                    written.update(local_data_inits.keys())
            new_body.append(s)
        elif isinstance(s, CppWriteStmt):
            # Internal-file WRITE (WRITE(buf, ...)) writes the target
            # variable — track its base name so a later identical restore
            # assignment is not mistaken for a redundant DATA dedup.
            if s.internal_file:
                written.add(s.internal_file.split("(")[0].strip().lower())
            new_body.append(s)  # external WRITE is read-only
        elif isinstance(s, CppVarDecl):
            new_body.append(s)  # fresh declaration — no write tracking
        else:
            # Control flow / READ / other statement: may write a DATA
            # variable — conservatively disqualify dedup.
            written.update(local_data_inits.keys())
            new_body.append(s)
    return new_body


def _apply_data_init_to_decl(s: CppVarDecl, dv: str,
                             is_commontype_fn: Callable[[CppType], bool],
                             static_data_inited: Optional[set] = None) -> list:
    """Apply one DATA init value to a declaration (decl + optional assign)."""
    if is_commontype_fn(s.type) or isinstance(s.type, CppArrayType):
        # For array types with function-call DATA inits (f2c::hollerith),
        # don't create a new assignment here — the original _lower_hir_data
        # assignment is kept.  For CppLiteral inits, create a new assignment.
        if '(' in dv.lstrip():
            return [s]
        return [s, CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=s.name), op=" = ",
            right=CppLiteral(value=dv)))]
    if isinstance(s.type, CppReferenceType):
        # EQUIVALENCE alias (reference): the declaration binds the alias to
        # shared storage; DATA initialization must write through the alias
        # into that storage.  Replacing the alias init would bind a reference
        # to an rvalue (ill-formed).  When the storage carrier already got a
        # compile-time static initializer, no write-through is emitted — the
        # runtime assignment would reset the SAVE state on every call.
        if static_data_inited and s.name.lower() in static_data_inited:
            return [s]
        if '(' in dv.lstrip():
            return [s]  # keep original body assignment (function-call init)
        return [s, CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=s.name), op=_ASSIGN_OP,
            right=CppLiteral(value=dv)))]
    s.is_static = True
    s.init_expr = CppLiteral(value=dv)
    return [s]


def insert_assign_tracking_var(
    body: List[CppStatement], var_name: str, is_static: bool = False
) -> List[CppStatement]:
    """Insert an ASSIGN tracking variable declaration if not already present.

    *is_static* mirrors the ASSIGN'd variable's storage duration: the
    tracking var must outlive the call whenever the variable it stands for
    does, or the assigned label is lost between calls.
    """
    safe = f"_f2c_assign_{var_name}"
    for s in body:
        if isinstance(s, CppVarDecl) and s.name == safe:
            return body  # already present
    body.insert(0, CppVarDecl(
        name=safe,
        type=CppFundamentalType(F2C_INTEGER_CTOR, 4),
        is_static=is_static,
        init="{0}",
    ))
    return body


# ═══════════════════════════════════════════════════════════════════
# COMMON DATA initialization
# (extracted from CommonDataInitPass — audit B2: passes must not construct
# CppIR nodes inline; pure CppIR transforms live here)
# ═══════════════════════════════════════════════════════════════════


def inject_common_data_into_main(func: CppFunction,
                                 common_data: dict,
                                 common_blocks_ir: list,
                                 fortran_compiler: str = "gfortran",
                                 int_width: int = 4) -> None:
    """Inject COMMON DATA declarations and init into a main() body.

    When multiple subprograms declare DATA for the same COMMON variable,
    the effective value is compiler-dependent:
      gfortran → first DATA wins when every statement initializes only
                 COMMON variables (BLOCK DATA style); otherwise the last
                 DATA statement wins
      ifort    → last DATA wins
    """
    body = func.body
    prelude, common_data_names = build_common_data_prelude(
        common_data, fortran_compiler)
    if not common_data_names:
        return

    # Find which COMMON blocks reference these variables.  Check BOTH body
    # and early_decls for existing declarations/bindings (lowering may have
    # moved COMMON bindings to early_decls).
    _all_stmts = list(body) + list(func.early_decls)
    existing_names = {
        s.name.lower() for s in _all_stmts if isinstance(s, CppVarDecl)
    }
    data_common_body = emit_common_data_decls(
        common_blocks_ir, common_data_names, existing_names,
        _all_stmts, int_width)
    inject_common_prelude(body, data_common_body, prelude)


def build_common_data_prelude(common_data: dict,
                              fortran_compiler: str) -> tuple:
    """Build the DATA-init prelude and the set of COMMON data names."""
    prelude: List[CppStatement] = []
    common_data_names: set = set()
    for vname, val_list in common_data.items():
        if not val_list:
            continue
        # Each entry is a (value, mixed) tuple; "mixed" marks DATA
        # statements that also initialized local (non-COMMON) variables.
        if fortran_compiler == "gfortran":
            pick_idx = 0 if all(not m for _, m in val_list) else -1
        else:
            pick_idx = -1
        val_str = val_list[pick_idx][0] \
            if pick_idx < len(val_list) else val_list[-1][0]
        prelude.append(CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=vname),
            op=" = ",
            right=CppLiteral(value=val_str))))
        common_data_names.add(vname.lower())
    return prelude, common_data_names


def emit_common_data_decls(common_blocks_ir: list,
                           common_data_names: set,
                           existing_names: set,
                           all_stmts: list,
                           int_width: int) -> list:
    """Emit declarations/bindings for COMMON members referenced by DATA."""
    data_common_body: List[CppStatement] = []
    for cb in common_blocks_ir:
        if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
            continue
        cb_names = {m.name.lower() for m in cb.members
                    if hasattr(m, 'name') and m.name}
        if not (cb_names & common_data_names):
            continue
        data_common_body.extend(common_member_decls(
            cb, common_data_names, existing_names, int_width))
        data_common_body.extend(common_binding_stmt(
            cb, common_data_names, all_stmts))
    return data_common_body


def common_member_decls(cb: CppCommonBlock, common_data_names: set,
                        existing_names: set, int_width: int) -> list:
    """Declarations for COMMON members referenced by DATA (missing ones)."""
    decls = []
    for m in cb.members:
        mn = _safe_ident(m.name.lower())
        if mn not in common_data_names or mn in existing_names:
            continue
        if m.is_array and m.array_extents:
            elem = m.type or CppFundamentalType(F2C_INTEGER_CTOR, int_width)
            decls.append(CppVarDecl(
                name=mn,
                type=CppArrayType(element_type=elem,
                                 extents=list(m.array_extents))))
        else:
            # Structural: only fundamental / template / named types have
            # a renderable scalar name.
            mt_name = (type_to_string(m.type)
                       if isinstance(
                           m.type,
                           (CppFundamentalType, CppTemplateType,
                            CppNamedType))
                       else F2C_INTEGER_NAME)
            decls.append(CppVarDecl(
                name=mn,
                type=CppTemplateType(kind=KIND_COMMON_REF,
                                     name=common_ref_type_name(mt_name)),
                init="{}"))
    return decls


def common_binding_stmt(cb: CppCommonBlock, common_data_names: set,
                        all_stmts: list) -> list:
    """Emit a single F2C_COMMON binding when one does not already exist.

    Iterate cb.members list (NOT the set) to preserve declaration order
    from the original Fortran COMMON.
    """
    bind_names = [m.name.lower() for m in cb.members
                  if hasattr(m, 'name') and m.name
                  and m.name.lower() in common_data_names]
    if not bind_names:
        return []
    existing_binding = any(
        isinstance(s, CppExprStmt)
        and isinstance(s.expr_obj, CppF2CCommonBind)
        and s.expr_obj.block_name.rstrip('_') == cb.cpp_name.rstrip('_')
        for s in all_stmts)
    if existing_binding:
        return []
    return [CppExprStmt(expr_obj=CppF2CCommonBind(
        block_name=cb.cpp_name, members=list(bind_names)))]


def inject_common_prelude(body: List[CppStatement],
                          data_common_body: list,
                          prelude: list) -> None:
    """Prepend COMMON decls, then inject the DATA init after bindings."""
    if data_common_body:
        body[:] = data_common_body + body
    # Inject DATA init right after the F2C_COMMON bindings.
    split_idx = 0
    for i, s in enumerate(body):
        if isinstance(s, CppExprStmt) \
                and isinstance(s.expr_obj, CppF2CCommonBind):
            split_idx = i + 1
    if split_idx > 0:
        body[split_idx:split_idx] = prelude
    else:
        body[:0] = prelude


# ═══════════════════════════════════════════════════════════════════
# Cray pointer fixups
# (extracted from CrayPointerFixupPass — audit B2: CppIR body transforms
# live here; the pass only schedules them.  ``gs`` is the scoped symbol
# table, threaded explicitly so these stay pure.)
# ═══════════════════════════════════════════════════════════════════


def fixup_cray_pointers(cpp_units: list, gs: ScopedSymbolTable,
                        cray_entries: list) -> None:
    """Apply Cray pointer fixups to every function body in the TUs.

    *cray_entries* is ``[(scope_key, pointee, pointer)]``: each pair belongs
    to the unit that DECLARED it.  A function is fixed up with the pairs of
    its OWN scope only — the scope is also made current while its helpers
    resolve the pointee's type and symbolic extents, so ``dpte1(n)`` in one
    subroutine can never be read with another subroutine's ``dpte1(nnn)``.
    """
    for tu in cpp_units:
        for block in tu.extern_c_blocks:
            for func in block.functions:
                key = ((func.source_file, func.source_unit)
                       if func.source_unit else None)
                entries = [(n, p) for (k, n, p) in cray_entries
                           if key is None or k == key]
                if not entries:
                    continue
                saved = gs.current_unit_context()
                if key is not None:
                    gs.set_current_unit(func.source_unit,
                                        file_id=func.source_file)
                try:
                    fixup_function_body(gs, func.body, entries)
                finally:
                    gs.set_current_unit_context(saved)


def fixup_function_body(gs: ScopedSymbolTable, body: List[CppStatement],
                        cray_entries: list) -> None:
    """Apply Cray pointer fixups to a single function body."""
    if not body:
        return

    # Phase 1: collect loc_targets (ptr_name → target_name)
    loc_targets: dict = {}
    for s in body:
        if isinstance(s, CppExprStmt):
            m = match_loc_assignment(s.expr_obj)
            if m:
                loc_targets[m[0]] = m[1]

    ptr_to_pointee = {pn: n for n, pn in cray_entries}

    # Phase 1a: handle primary pointer fixups
    for pointee_name, ptr_name in cray_entries:
        safe_ptr = _safe_ident(ptr_name)
        safe_pointee = _safe_ident(pointee_name)

        if ptr_name.lower() in loc_targets:
            fixup_loc_pointer(gs, body, safe_ptr, safe_pointee, ptr_name)
        else:
            fixup_malloc_pointer(gs, body, safe_ptr, safe_pointee)

    # Phase 1b: for array pointees with LOC, also insert set_ptr after
    # the malloc statement (if any) BEFORE the first LOC.
    for pointee_name, ptr_name in cray_entries:
        if not is_scalar_pointee(gs, pointee_name) \
                and ptr_name.lower() in loc_targets:
            safe_ptr = _safe_ident(ptr_name)
            safe_pointee = _safe_ident(pointee_name)
            fixup_malloc_pointer(gs, body, safe_ptr, safe_pointee)

    # Phase 2: add set_ptr calls after every cray pointer assignment.
    add_set_ptr_after_assignments(gs, body, ptr_to_pointee)


def add_set_ptr_after_assignments(gs: ScopedSymbolTable, body: list,
                                  ptr_to_pointee: dict) -> None:
    """Add set_ptr after every Cray pointer assignment (reverse scan)."""
    for i in range(len(body) - 1, -1, -1):
        s = body[i]
        if not isinstance(s, CppExprStmt):
            continue
        m = match_any_assignment(s.expr_obj, set(ptr_to_pointee.keys()))
        if not m:
            continue
        pn = m[0]
        if pn not in ptr_to_pointee:
            continue
        ptee_name = ptr_to_pointee[pn]
        if is_scalar_pointee(gs, ptee_name):
            continue
        # Skip if the next statement is already a set_ptr for this pointee.
        if (i + 1 < len(body)) and isinstance(body[i + 1], CppExprStmt):
            next_expr = body[i + 1].expr_obj
            if (isinstance(next_expr, CppFunctionCall)
                    and _safe_ident(ptee_name) in next_expr.name
                    and "set_ptr" in next_expr.name):
                continue
        set_ptr_stmt = build_pointee_set_ptr(gs, ptee_name, _safe_ident(pn))
        if set_ptr_stmt:
            body.insert(i + 1, set_ptr_stmt)


def is_scalar_pointee(gs: ScopedSymbolTable, pointee_name: str) -> bool:
    """Check if a Cray pointee is a scalar (no real array dimensions)."""
    sym = gs.lookup(pointee_name.lower())
    if not sym:
        return True  # Unknown → treat as scalar for safety
    if isinstance(getattr(sym, 'cpp_type', None), CppArrayType):
        return False
    if not getattr(sym, 'dimensions', None):
        return True
    for d in sym.dimensions:
        if d.upper is not None and d.upper > 0:
            return False
    return True  # Only placeholder dimensions → scalar


def is_target_array(gs: ScopedSymbolTable, target_name: str) -> bool:
    """Check if a LOC target is an array type (has .data())."""
    sym = gs.lookup(target_name.lower())
    if not sym:
        return False
    if getattr(sym, 'cpp_type', None) and isinstance(sym.cpp_type, CppArrayType):
        return True
    if getattr(sym, 'is_array', False) and getattr(sym, 'dimensions', None):
        for d in sym.dimensions:
            if d.upper is not None and d.upper > 0:
                return True
    return False


def build_scalar_deref_expr(safe_ptr: str,
                            pointee_type: Optional[str] = None) -> CppExpression:
    """Build *reinterpret_cast<T*>(static_cast<f2c_ptr_int>(p))."""
    elem_name = pointee_type or F2C_INTEGER_NAME
    return CppDeref(
        inner=CppReinterpretCast(
            target_type=f"{elem_name}*",
            inner=CppStaticCast(
                target_type=F2C_PTR_INT,
                inner=CppVariableRef(name=safe_ptr))))


def get_pointee_type_name(gs: ScopedSymbolTable,
                          pointee_name: str) -> Optional[str]:
    """Get the C++ element type name for a pointee variable."""
    from src.cpp_ir.cpp_types import CppStringType
    sym = gs.lookup(pointee_name.lower())
    if not sym or not sym.cpp_type:
        return None
    ct = sym.cpp_type
    if isinstance(ct, CppArrayType):
        ct = ct.element_type
    if isinstance(ct, CppStringType):
        return "char"
    if hasattr(ct, 'name') and ct.name:
        return ct.name
    return F2C_INTEGER_NAME


def resolve_symbolic_dim(gs: ScopedSymbolTable,
                         dim_expr: str) -> Optional[str]:
    """Resolve a symbolic dimension expression to its numeric value."""
    if not dim_expr:
        return None
    sym = gs.lookup(dim_expr.lower())
    if sym and sym.is_parameter and sym.init_value is not None:
        iv = sym.init_value
        if isinstance(iv, (int, str)):
            return str(iv)
    return None


def build_pointee_set_ptr(gs: ScopedSymbolTable, pointee_name: str,
                          safe_ptr: str) -> Optional[CppExprStmt]:
    """Build a.set_ptr(reinterpret_cast<T*>(ptr1), {dims}) expression."""
    sym = gs.lookup(pointee_name.lower())
    if not sym:
        return None
    if is_scalar_pointee(gs, pointee_name):
        return None  # Scalar pointees use dereference, not set_ptr

    elem_name = pointee_elem_type_name(sym)
    pointee_type = getattr(sym, 'cpp_type', None)
    if isinstance(pointee_type, CppArrayType) and pointee_type.extents:
        raw_extents = pointee_type.extents
    else:
        raw_extents = ["0"]
    extents = pointee_extents(gs, sym, raw_extents)

    ptr_expr = CppReinterpretCast(
        target_type=f"{elem_name}*",
        inner=CppStaticCast(
            target_type="std::intptr_t",
            inner=CppVariableRef(name=safe_ptr)))

    dim_expr = CppTemplateInstantiation(
        template_name="std::array",
        template_args=["int", str(len(extents))],
        ctor_args=[CppLiteral(value=e) for e in extents],
        is_aggregate=True)

    safe_pointee = _safe_ident(pointee_name)
    return CppExprStmt(expr_obj=CppFunctionCall(
        name=f"{safe_pointee}.set_ptr",
        args=[ptr_expr, dim_expr]))


def pointee_elem_type_name(sym: Any) -> str:
    """Resolve the array element type name for a pointee's set_ptr cast."""
    from src.abi.types import type_to_string as _type_to_str
    pointee_type = getattr(sym, 'cpp_type', None)
    # ``getattr`` with a None default, so the un-annotated local picks up the
    # optional shape; state it as the CppType it is (or None when the symbol
    # has no resolved type).
    elem_type: Optional[CppType] = (
        pointee_type.element_type if isinstance(pointee_type, CppArrayType)
        else pointee_type)
    if elem_type is not None:
        return _type_to_str(elem_type)
    return F2C_INTEGER_NAME


def pointee_extents(gs: ScopedSymbolTable, sym: Any,
                    raw_extents: list) -> list:
    """Resolve symbolic pointee extents using ``HirDim.dim_expr``."""
    hdims = getattr(sym, 'dimensions', None)
    extents = []
    for i, e in enumerate(raw_extents):
        if e == "0" and hdims and i < len(hdims):
            de = getattr(hdims[i], 'dim_expr', '')
            if de:
                resolved = resolve_symbolic_dim(gs, de)
                if resolved:
                    extents.append(resolved)
                    continue
        extents.append(e)
    return extents


def replace_pointee_refs_in_body(gs: ScopedSymbolTable, body: list,
                                 pointee_name: str, safe_ptr: str) -> None:
    """Replace all CppVariableRef for the pointee with a dereference expr."""
    pointee_lower = pointee_name.lower() if pointee_name else ""
    pointee_type = get_pointee_type_name(gs, pointee_name)
    for i, s in enumerate(body):
        if isinstance(s, CppVarDecl) and s.name.lower() == pointee_lower:
            continue
        if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
            # The statement's expression is a real node (the hasattr guard
            # skips an unset slot), so the rewrite cannot come back None.
            _rewritten = replace_var_ref(s.expr_obj, pointee_lower, safe_ptr,
                                         pointee_type)
            if _rewritten is not None:
                s.expr_obj = _rewritten
        elif isinstance(s, CppWriteStmt):
            s.items = [
                _w for _w in (replace_var_ref(item, pointee_lower, safe_ptr,
                                              pointee_type)
                              for item in s.items) if _w is not None]
        elif isinstance(s, CppVarDecl):
            if hasattr(s, 'init_expr') and s.init_expr:
                s.init_expr = replace_var_ref(s.init_expr, pointee_lower,
                                              safe_ptr, pointee_type)


def replace_var_ref(expr: Optional[CppExpression],
                    pointee_lower: str, safe_ptr: str,
                    pointee_type: Optional[str] = None
                    ) -> Optional[CppExpression]:
    """Recursively replace CppVariableRef for pointee with dereference.

    Both the parameter and the result are optional because every child slot
    this walks is an optional field: an unset slot is passed through as
    ``None`` (the rewrite of "nothing" is "nothing"), and the result is
    assigned straight back into the slot it came from.
    """
    if expr is None:
        return None

    if isinstance(expr, CppVariableRef):
        if expr.name.lower() == pointee_lower:
            return build_scalar_deref_expr(safe_ptr, pointee_type)
        return expr

    if isinstance(expr, CppBinaryOp):
        expr.left = replace_var_ref(expr.left, pointee_lower, safe_ptr, pointee_type)
        expr.right = replace_var_ref(expr.right, pointee_lower, safe_ptr, pointee_type)
    elif isinstance(expr, CppReinterpretCast):
        expr.inner = replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
    elif isinstance(expr, CppStaticCast):
        expr.inner = replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
    elif isinstance(expr, CppDataRef):
        expr.inner = replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
    elif isinstance(expr, CppDeref):
        expr.inner = replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
    elif isinstance(expr, CppAddrOf):
        expr.inner = replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
    elif isinstance(expr, CppUnaryOp):
        expr.operand = replace_var_ref(expr.operand, pointee_lower, safe_ptr, pointee_type)
    elif isinstance(expr, CppFunctionCall):
        # ``replace_var_ref`` returns Optional (its operand can be an unset
        # slot); these fields are non-optional lists, so an unset operand
        # simply drops out — the same convention ``_expr_children`` uses.
        expr.args = [
            _r for _r in (replace_var_ref(a, pointee_lower, safe_ptr, pointee_type)
                          for a in expr.args) if _r is not None]
    elif isinstance(expr, CppArrayRef):
        expr.indices = [
            _r for _r in (replace_var_ref(i, pointee_lower, safe_ptr, pointee_type)
                          for i in expr.indices) if _r is not None]
    elif isinstance(expr, CppTemplateInstantiation):
        expr.ctor_args = [
            _r for _r in (replace_var_ref(a, pointee_lower, safe_ptr, pointee_type)
                          for a in expr.ctor_args) if _r is not None]
    elif isinstance(expr, CppMemberAccess):
        expr.target = replace_var_ref(expr.target, pointee_lower, safe_ptr, pointee_type)
    elif isinstance(expr, CppLambdaExpr):
        if expr.body is not None:
            expr.body = replace_var_ref(expr.body, pointee_lower,
                                        safe_ptr, pointee_type)

    return expr


def fixup_loc_pointer(gs: ScopedSymbolTable, body: list, safe_ptr: str,
                      safe_pointee: str, ptr_name: str) -> None:
    """Fixup a Cray pointer assigned via f2c::loc()."""
    is_scalar = is_scalar_pointee(gs, safe_pointee)

    loc_indices: list = []
    for i, s in enumerate(body):
        if isinstance(s, CppExprStmt):
            m = match_loc_assignment(s.expr_obj)
            if m and m[0] == ptr_name.lower():
                loc_indices.append((i, m[1]))

    if is_scalar:
        for idx, loc_target in loc_indices:
            rewrite_loc_expr(gs, body[idx], safe_ptr, loc_target)
        replace_pointee_refs_in_body(gs, body, safe_pointee, safe_ptr)
        return

    for idx, loc_target in reversed(loc_indices):
        rewrite_loc_expr(gs, body[idx], safe_ptr, loc_target)
        set_ptr_stmt = build_pointee_set_ptr(gs, safe_pointee, safe_ptr)
        if set_ptr_stmt:
            body.insert(idx + 1, set_ptr_stmt)


def rewrite_loc_expr(gs: ScopedSymbolTable, s: CppExprStmt, safe_ptr: str,
                     loc_target: str) -> None:
    """Rewrite one ``p = f2c::loc(target)`` into a reinterpret_cast.

    The loc target's module is read off the original expression being
    rewritten (``s.expr_obj``) — lowering resolved it into the target
    ``CppVariableRef.module_name``, which is what makes the emitter
    produce the Fortran-mangled ``F2C_ABI_MODULE(mod, name)`` symbol.
    A mangled target can never be rebuilt from the bare name: the module
    symbol, not the identifier, is the object the Cray pointer must alias.

    ``s`` is a ``CppExprStmt``, not the ``CppStatement`` base: the rewrite
    reads and replaces ``s.expr_obj``, which only the expression-statement
    node declares — and the caller collects its indices from
    ``isinstance(s, CppExprStmt)`` matches, so that is always what arrives.
    """
    loc_module = ""
    # The statement being rewritten is an ASSIGNMENT (the caller matched it
    # with ``match_loc_assignment``), so its expression is the CppBinaryOp
    # whose right side is the ``f2c::loc(target)`` call.
    _assign = s.expr_obj
    rhs = _assign.right if isinstance(_assign, CppBinaryOp) else None
    if (isinstance(rhs, CppFunctionCall) and len(rhs.args) == 1
            and isinstance(rhs.args[0], CppVariableRef)):
        loc_module = rhs.args[0].module_name
    target_ref = CppVariableRef(name=loc_target, module_name=loc_module)
    target_is_array = is_target_array(gs, loc_target)
    if target_is_array:
        # A module explicit-shape array is flat column-major storage (bare
        # C array, ``extern T F2C_ABI_MODULE(mod, name)[N]`` — no ``.data()``
        # member): the array name itself decays to the data pointer.  The
        # descriptor-vs-flat decision is the SAME structural discriminator
        # the lowering's descriptor path uses (``is_assumed_shape`` on the
        # symbol's cpp_type — never the rendered name); a bare local
        # f2c::arr carries no module and needs ``.data()``.
        # Either the bare name (a module bare C array decays to its data
        # pointer) or an explicit ``.data()`` call: both are CppExpression.
        #
        # A ``f2c::farrs`` module array is NOT in the first group even though
        # it carries a module: it is a class, and a class object does not
        # decay to a pointer, so the bare name would produce
        # ``reinterpret_cast<f2c_i8>(farrs_object)`` — which does not
        # compile.  It has ``data()``, so it takes the same spelling a local
        # ``f2c::arr`` takes.  The declaration decides (one authority:
        # ``type_mapping.module_array_is_farrs``), exactly as it does for the
        # lowering's bare-vs-readable decision.
        _is_farrs_decl = _symbol_is_farrs(gs, loc_target)
        inner_expr: CppExpression = (
            target_ref if (loc_module
                           and not _symbol_is_descriptor_view(gs, loc_target)
                           and not _is_farrs_decl)
            else CppDataRef(inner=target_ref))
    else:
        inner_expr = CppAddrOf(inner=target_ref)
    s.expr_obj = CppBinaryOp(
        left=CppVariableRef(name=safe_ptr),
        op=" = ",
        right=CppReinterpretCast(target_type=int_type_name(8),
                                 inner=inner_expr))


def _symbol_is_farrs(gs: ScopedSymbolTable, name: str) -> bool:
    """True when *name*'s symbol is declared as an inline-storage ``farrs``.

    The structural counterpart of ``_symbol_is_descriptor_view`` above, and
    the reader of the same authority the emitter writes from
    (``type_mapping.module_array_is_farrs``): a class object does not decay to
    a pointer, so every site that used to rely on "the array name IS the
    address" must spell ``.data()`` instead.
    """
    sym = gs.lookup(name.lower())
    return module_array_is_farrs(getattr(sym, 'cpp_type', None))


def _symbol_is_descriptor_view(gs: ScopedSymbolTable, name: str) -> bool:
    """True when *name*'s symbol is the native-Fortran descriptor view.

    The structural counterpart of lowering's ``is_descriptor_view`` (a
    deferred-shape ``CppArrayType`` — ALLOCATABLE/POINTER module array): the
    symbol's cpp_type carries ``is_assumed_shape``, the same single
    discriminator ModuleUsePass records.  cpp_ir must not import lowering
    (layer rule), so the predicate is re-stated here on the CppIR type.
    """
    sym = gs.lookup(name.lower())
    cat = getattr(sym, 'cpp_type', None)
    return isinstance(cat, CppArrayType) and bool(cat.is_assumed_shape)


def fixup_malloc_pointer(gs: ScopedSymbolTable, body: list, safe_ptr: str,
                         safe_pointee: str) -> None:
    """Fixup a Cray pointer assigned via malloc/alloc."""
    pointee_decl = next((s for s in body
        if isinstance(s, CppVarDecl) and s.name.lower() == safe_pointee.lower()), None)
    if not pointee_decl:
        return

    if is_scalar_pointee(gs, safe_pointee):
        replace_pointee_refs_in_body(gs, body, safe_pointee, safe_ptr)
        return

    set_ptr_stmt = build_pointee_set_ptr(gs, safe_pointee, safe_ptr)
    if not set_ptr_stmt:
        return

    insert_pos, pointee_pos = malloc_insert_pos(body, safe_ptr, safe_pointee)
    equiv_alias_idx, equiv_primary_name = equiv_pointer_pos(body, safe_ptr)
    target_pos = set_ptr_target_pos(
        body, safe_pointee, insert_pos, pointee_pos,
        equiv_alias_idx, equiv_primary_name, safe_ptr)
    if target_pos is not None:
        body.insert(target_pos, set_ptr_stmt)


def malloc_insert_pos(body: list, safe_ptr: str,
                      safe_pointee: str) -> tuple:
    """Find the malloc-call and pointee-decl positions in *body*."""
    insert_pos = None
    pointee_pos = None
    for i in range(len(body) - 1, -1, -1):
        s = body[i]
        if isinstance(s, CppVarDecl) \
                and s.name.lower() == safe_pointee.lower():
            pointee_pos = i + 1  # insert right after the pointee decl
        if isinstance(s, CppExprStmt) \
                and match_malloc_call(s.expr_obj, safe_ptr):
            insert_pos = i + 1
            break
    return insert_pos, pointee_pos


def equiv_pointer_pos(body: list, safe_ptr: str) -> tuple:
    """Equivalence-backed pointer info: (alias_idx, primary_name)."""
    ptr_lower = safe_ptr.lower()
    for j, s in enumerate(body):
        if isinstance(s, CppVarDecl) and s.name.lower() == ptr_lower:
            if isinstance(s.type, CppReferenceType):
                _pname = match_reinterpret_to_data(s.init_expr) \
                    if s.init_expr is not None else None
                return j, _pname
            break
    return None, None


def set_ptr_target_pos(body: list, safe_pointee: str,
                       insert_pos: Optional[int],
                       pointee_pos: Optional[int],
                       equiv_alias_idx: Optional[int],
                       equiv_primary_name: Optional[str],
                       safe_ptr: str = "") -> Optional[int]:
    """Compute where the set_ptr statement should be inserted."""
    if insert_pos is not None:
        return insert_pos  # right after the malloc/alloc statement
    if equiv_alias_idx is not None:
        target_pos = equiv_alias_idx + 1
        if equiv_primary_name:
            _last_assign = target_pos
            for _j in range(target_pos, len(body)):
                _s = body[_j]
                if isinstance(_s, CppExprStmt) \
                        and match_equiv_assignment(
                            _s.expr_obj, equiv_primary_name):
                    _last_assign = _j + 1
            return max(target_pos, _last_assign)
        return target_pos
    if pointee_pos is None or not safe_ptr:
        return pointee_pos
    # An initial binding (no malloc, no EQUIVALENCE anchor) reads the POINTER,
    # so it must follow the pointer's own declaration as well as the
    # pointee's.  Anchoring on the pointee alone put the ``set_ptr`` above a
    # local pointer declared further down — ``set_ptr(... ipt ...)`` where
    # ``f2c_i8 ipt`` comes three statements later does not compile (measured:
    # gap_dg_cray_pointers_5, whose Cray pointer is a module pointee aliased
    # by ``auto& var`` before the pointer's declaration).
    _ptr_pos = 0
    for _j in range(len(body)):
        _s = body[_j]
        if isinstance(_s, CppVarDecl) and _s.name.lower() == safe_ptr.lower():
            _ptr_pos = _j + 1
    return max(pointee_pos, _ptr_pos)


# ═══════════════════════════════════════════════════════════════════
# WRITE function-call hoisting
# (extracted from WriteFuncHoistPass — audit B2: CppIR body transforms
# live here; the pass only schedules them)
# ═══════════════════════════════════════════════════════════════════


def hoist_write_func_calls(cpp_units: list) -> None:
    """Hoist non-intrinsic user function calls out of single-item WRITE I/O
    lists into temporaries, so the runtime's nested-I/O depth counter does
    not suppress the function's internal I/O (ifort behavior)."""
    tmp_counter = itertools.count()
    for tu in cpp_units:
        for block in tu.extern_c_blocks:
            for func in block.functions:
                func.body = _process_write_hoist_body(func.body, tmp_counter)


def _is_user_func_call(expr: CppExpression) -> bool:
    """True if expr is a non-intrinsic user function call."""
    if isinstance(expr, CppF2CAbiCall):
        return True
    if isinstance(expr, CppFunctionCall) and not expr.is_intrinsic:
        return True
    return False


def _should_hoist(stmt: CppWriteStmt) -> bool:
    """True if this write should be hoisted: single item, user func call."""
    if stmt.internal_file:
        return False
    if len(stmt.items) != 1:
        return False
    item = stmt.items[0]
    return _is_user_func_call(item)


def _hoist_write(stmt: CppWriteStmt,
                 tmp_counter: Iterator[int]) -> List[CppStatement]:
    """Replace write with temp var decl + write using temp var."""
    tmp_name = f"_f2c_wtmp_{next(tmp_counter)}"
    temp_decl = CppVarDecl(
        name=tmp_name,
        type=CppFundamentalType("auto", 0),
        init_expr=stmt.items[0],
    )
    stmt.items[0] = CppVariableRef(name=tmp_name)
    return [temp_decl, stmt]


def _has_goto_or_label(stmts: List[CppStatement]) -> bool:
    """True if the statement list (recursively) contains any goto/label.

    Recursion goes through the shared body authority (src/cpp_ir/nodes.py).
    The hand-written chain this replaced listed every container EXCEPT
    CppWhereStmt, so a GOTO inside a WHERE body was reported absent — and
    this function is the guard that decides whether a WRITE hoist has to be
    protected from a GOTO crossing it (round-21 audit, H-7).
    """
    for s in stmts:
        if isinstance(s, (CppGoto, CppLabel)):
            return True
        for _attr in cpp_stmt_body_attrs(s):
            _children = getattr(s, _attr, None)
            # ``elsewhere`` holds CppElsewhere objects, not statements — they
            # are containers themselves, so recurse through them the same way
            # (cpp_stmt_body_attrs knows their `body`).
            if _children and _has_goto_or_label(_children):
                return True
    return False


def _process_write_hoist_body(body: List[CppStatement],
                              tmp_counter: Iterator[int]) -> List[CppStatement]:
    """Recursively process statements, hoisting as needed."""
    guard_hoists = _has_goto_or_label(body)
    result: List[CppStatement] = []
    for s in body:
        _walk_write_hoist_children(s, tmp_counter)
        if isinstance(s, CppWriteStmt) and _should_hoist(s):
            hoisted = _hoist_write(s, tmp_counter)
            if guard_hoists:
                result.append(CppCompound(stmts=hoisted))
            else:
                result.extend(hoisted)
        else:
            result.append(s)
    return result


def _walk_write_hoist_children(stmt: CppStatement,
                               tmp_counter: Iterator[int]) -> None:
    """Recurse into compound statements and process their bodies.

    Every nested body comes from the shared authority (src/cpp_ir/nodes.py):
    the hand-written chain this replaced omitted CppWhereStmt, so a WRITE
    inside a WHERE body was never hoisted (round-21 audit, H-7).
    """
    for _attr in cpp_stmt_body_attrs(stmt):
        _children = getattr(stmt, _attr, None)
        if _children:
            setattr(stmt, _attr,
                    _process_write_hoist_body(_children, tmp_counter))
