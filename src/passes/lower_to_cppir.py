"""
HIR → CppIR lowering pass — thin orchestration layer.

Delegates all lowering logic to ``src.lowering.*`` modules:
  - expr_hir.py   — HIR expression → CppExpression
  - stmt_hir.py   — HIR statement → CppStatement
  - call_hir.py   — HIR call → CppStatement (with ABI wrapping)
  - decl_hir.py   — implicit declaration generation
  - common_hir.py — COMMON block bindings

This pass ONLY handles:
  - Iterating HIR units and building CppTranslationUnit
  - Assembling final CppFunction from lowered body + params
  - ENTRY point lowering via delegation to src.lowering.entry_hir
"""

from __future__ import annotations
import re
from typing import (Any, Callable, Dict, Iterator, List, Optional, Set,
                    Tuple, cast)
import os

from src.passes.infrastructure import (
    Pass, PassContext, PassResult, flags_for_file,
)
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.cpp_ir.nodes import (CppTranslationUnit, CppExternBlock,
    CppFunction, CppParam, CppStatement, CppVarDecl, CppExprStmt,
    CppReturn, CppGlobalVar, CppCommonBlock, CppLabel, CppLambda,
    CppWriteStmt)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppType,
    CppArrayType, CppReferenceType, CppStringType,
    CppTemplateType, KIND_COMMON_REF, is_auto_cpp_type, is_void_cpp_type,
    collect_named_type_names, char_kind_of,
    is_numeric_fundamental_cpp_type,
    is_zero_fillable_local_element_type)
from src.cpp_ir.expressions import CppAggregateInit, CppBinaryOp, CppVariableRef, CppLiteral, CppFunctionCall, CppF2CCommonBind, CppTemplateInstantiation, CppMethodCall, contains_call, is_zero_init, CppExpression
from dataclasses import fields as dataclass_fields
from src.cpp_ir.emitter import emit_abi_func_name, emit_fwd_decl
from src.abi.mangle import safe_ident as _safe_ident, unique_suffix as _unique_suffix
from src.symbol_table import ScopedSymbolTable, unit_scope_key

from src.abi.calling import (needs_hidden_char_len, hidden_len_param_name,
                             value_copy_flag)
from src.type_mapping import arr_type_name, ARR_TEMPLATE, f2c_len_type_name
from src.pipeline_utils import try_int as _try_int, PipelineError

# ── New lowering modules ──
from src.lowering.expr_hir import lower_expr, LowerContext, expr_to_str
from src.lowering.stmt_hir import lower_stmt as _lower_stmt
from src.lowering.stmt_hir import attach_omp_directive, unmapped_omp_directives
from src.lowering.stmt_hir import _is_deferred_char_object
from src.lowering.call_hir import lower_call as _lower_call
from src.lowering.final_hir import scope_exit_finalization as _scope_exit_finalization
from src.lowering.final_hir import entry_finalization as _entry_finalization
from src.lowering.final_hir import entry_default_init as _entry_default_init
from src.lowering.intent_hir import entry_initialization as _entry_initialization
from src.lowering.decl_hir import build_implicit_decls as _build_implicit_decls
from src.lowering.common_hir import build_common_bindings as _build_common_bindings
from src.lowering.common_hir import collect_unit_common_order as _collect_unit_common_order
from src.lowering.unit_hir import (
    is_assumed_char_return as _is_assumed_char_return,
    is_deferred_char_return as _is_deferred_char_return,
    build_unit_params as _build_unit_params,
    hidden_ret_params as _hidden_ret_params,
    unit_signature as _unit_signature,
    unit_trailing_return as _unit_trailing_return,
    finalize_params as _finalize_params,
)
from src.hir.bindings import build_struct_bindings
from src.hir.finalize import struct_finals
from src.hir.entries import entry_names_of
from src.hir.struct_ctor import struct_type_map as _struct_type_map
from src.abi.names import F2C_INTEGER_CTOR
from src.param_expr import (
    resolve_hir_param_expr, seed_param_values_from_imports,
)


# A C++ literal that is a valid constant expression: an optional sign, then
# digits with an optional fraction and/or exponent, with an optional
# f/F/l/L suffix.  Anything else — a function call (``f2c::kind(1.0)``), a
# brace constructor (``f2c_c8{1.0, 2.0}``), an identifier — is not.
_CONSTEXPR_LITERAL_RE = re.compile(
    r'^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?[fFlL]?$')

# Integer/character/logical literals constexpr accepts verbatim.
_CONSTEXPR_OTHER_LITERALS = ("true", "false", "nullptr")


class _DeclaredNames(set):
    """A set of names that iterates in INSERTION order, with an item view.

    ``build_implicit_decls`` (src/lowering/decl_hir.py) is annotated ``set`` and
    ITERATES the names it is handed — declaring them in that order, which lands
    in the generated body, so the order must be the source's, not Python's
    per-process string-hash order (a plain ``set`` would make any generated
    .cpp with several implicit names vary run to run).

    This pass also needs the same names with their resolved types (it registers
    them in ``declared`` for SAVE hoisting), hence the wrapped ``_types`` map
    behind ``items()``.  Being a real (sub)class of ``set`` keeps it the exact
    type the callee declares.

    ``CppType`` is the element type of the wrapped name → type map; ``items()``
    yields those pairs as an ordinary list (the caller only iterates them).
    """

    __slots__ = ("_order", "_types")

    def __init__(self, items: Optional[Dict[str, CppType]] = None) -> None:
        # Only ever constructed from the name → type map of one unit's
        # implicit rules (a plain iterable of names would carry no types, and
        # ``items()`` below is what the caller needs).
        super().__init__({} if items is None else items)
        self._types: Dict[str, CppType] = dict(items) if items is not None else {}
        self._order: List[str] = list(self._types)

    def __iter__(self) -> Iterator[str]:
        return iter(self._order)

    def items(self) -> List[Tuple[str, CppType]]:
        """The name → type pairs in insertion order."""
        return [(k, self._types[k]) for k in self._order]


def _param_values_for_unit(ctx: PassContext, hu: Any,
                           file_id: Optional[str] = None) -> Dict[str, str]:
    """The PARAMETER name → value map of one program unit.

    *hu* is either a HIR unit (which carries its own ``file_id``) or the
    unit's lowercase NAME, in which case *file_id* must be supplied.
    ``ctx.param_values_by_unit`` is the declaring-unit table ParamCollectPass
    builds; reading it here (rather than the flat project-wide table) keeps a
    same-named constant from a sibling unit out of the fold.
    """
    if isinstance(hu, str):
        unit_low, fid = hu, file_id
    else:
        unit_low = (getattr(hu, 'name', '') or "").lower()
        fid = getattr(hu, 'file_id', None)
    return dict((ctx.param_values_by_unit or {}).get((fid, unit_low), {}) or {})


def _param_values_in_scope(ctx: PassContext, unit_low: str, file_id: str,
                           symbols: Any) -> Dict[str, str]:
    """``_param_values_for_unit``, extended over HOST ASSOCIATION.

    A CONTAINS child sees every named constant its host declares — and its
    host's host, up to the module — so the constant table a unit's body folds
    against is the chain, not its own bucket alone.  The chain comes from the
    symbol table (``host_chain``, the single authority for host-association
    identity), never from a walk of the HIR's ``contains`` lists (AGENTS.md
    rule #8): that walk cannot tell two same-named hosts apart.

    Resolution is INNERMOST FIRST, so a child's own declaration of a name
    hides the host's, exactly as the symbol table resolves the name itself.
    """
    by_unit = getattr(ctx, 'param_values_by_unit', None) or {}
    out: Dict[str, str] = {}
    for key in [(file_id, unit_low)] + list(symbols.host_chain(unit_low)):
        for k, v in (by_unit.get(key) or {}).items():
            out.setdefault(k, v)
    return out


def _all_param_values(ctx: PassContext) -> Dict[str, str]:
    """Every PARAMETER name → value known to this conversion.

    The file-scope fold cannot ask "which unit declared this name" — the
    declaration it is fixing belongs to no unit — so it accepts the union.
    That is sound because the fold only applies to file-scope objects, whose
    initializers legitimately reference only constants that are themselves
    compile-time values; a name that is a unit-local non-constant in some
    other unit is simply not in this map and is left untouched.
    """
    out: dict = {}
    for _v in (getattr(ctx, 'param_values_by_unit', None) or {}).values():
        for k, v in (_v or {}).items():
            out.setdefault(k.lower(), v)
    for _e in (getattr(ctx, 'param_globals', None) or []):
        if len(_e) > 2 and _e[2]:
            out.setdefault(_e[0].lower(), _e[2])
    return out


def _module_param_values(ctx: PassContext,
                         module: Optional[str]) -> Dict[str, str]:
    """PARAMETER name → value for every constant of *module*.

    Used to fold one module constant's initializer when it names another of
    the same module; a named constant is a compile-time value in Fortran, so
    the reference is not live.
    """
    if not module:
        return {}
    out: dict = {}
    for _e in (getattr(ctx, 'param_globals', None) or []):
        if len(_e) > 6 and _e[6] and _e[2]:
            out.setdefault(_e[0].lower(), _e[2])
    for _v in (getattr(ctx, 'param_values_by_unit', None) or {}).values():
        out.update({k: v for k, v in (_v or {}).items() if k not in out})
    return out


def _fold_param_extents_in_decl(decl: CppVarDecl,
                                param_values: Dict[str, str]) -> CppVarDecl:
    """A CppVarDecl whose array TYPE names unit-scoped PARAMETERs, folded.

    Returns *decl* unchanged when its type has no extents to fold.

    A ``dataclasses.replace`` failure is not swallowed: the declaration is
    being hoisted to FILE scope, where a unit-scoped PARAMETER name does not
    exist, so returning the unfolded declaration would emit an object that
    cannot compile.  Let the error surface with its own context instead
    (audit round 19 finding 19-6).
    """
    _t = getattr(decl, 'type', None)
    if _t is None:
        return decl
    _new = _fold_param_type_extents(_t, param_values)
    if _new is _t:
        return decl
    from dataclasses import replace as _replace
    try:
        return _replace(decl, type=_new)
    except Exception as e:
        raise PipelineError(
            f"cannot fold PARAMETER extents into the type of '{decl.name}' "
            f"while hoisting it to file scope: {e}") from e


def _fold_param_type_extents(cpp_type: CppType,
                             param_values: Dict[str, str]) -> CppType:
    """Rewrite PARAMETER names inside an array type's extents to their values.

    The companion of :func:`_fold_param_refs` for the SHAPE half of a
    declaration that is being hoisted out of its unit: a file-scope object
    cannot name a unit-scoped constant.  Whole-identifier replacement only,
    so a longer name sharing a prefix is untouched.
    """
    if not param_values:
        return cpp_type
    from src.cpp_ir.cpp_types import CppArrayType
    if not isinstance(cpp_type, CppArrayType) or not cpp_type.extents:
        return cpp_type
    new = [_fold_param_refs(e, param_values) for e in cpp_type.extents]
    if new == list(cpp_type.extents):
        return cpp_type
    return CppArrayType(
        element_type=cpp_type.element_type, extents=new,
        lower_bounds=list(cpp_type.lower_bounds),
        is_c_array=cpp_type.is_c_array,
        is_assumed_size=cpp_type.is_assumed_size,
        is_assumed_shape=cpp_type.is_assumed_shape,
        is_assumed_rank=cpp_type.is_assumed_rank,
        view_base=cpp_type.view_base)


def _fold_param_refs(text: str, param_values: Dict[str, str]) -> str:
    """Replace PARAMETER references in rendered C++ *text* with their values.

    A file-scope initializer cannot reference a unit-scoped constant, and
    Fortran does not either — a named constant is a compile-time value, so
    ``DATA R /P/`` initializes R with P's VALUE.

    The substitution is applied ONLY to identifier tokens in CODE.  A
    literal is data, not code: MYSTRAN writes ``'F O R E L E M E N T  T Y P E
    B U S H'``, whose separated letters make ``S`` a standalone word — a
    word-boundary regex over the whole line rewrote it to ``B U (0.0) H``,
    corrupting every deck that printed it.  String/character literals,
    comments and preprocessor lines are therefore copied verbatim.

    Values are wrapped in parentheses so a negative or compound constant
    keeps its precedence (``x + k`` with ``k`` = ``-1`` must not read
    ``x + -1`` and re-associate).
    """
    if not text or not param_values:
        return text
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        # Literals and comments are data — copy them through untouched.
        if c == '"' or c == "'":
            j = i + 1
            while j < n:
                if text[j] == '\\':
                    j += 2
                    continue
                if text[j] == c:
                    j += 1
                    break
                j += 1
            out.append(text[i:j])
            i = j
            continue
        if c == '/' and i + 1 < n and text[i + 1] == '/':
            j = text.find('\n', i)
            j = n if j < 0 else j
            out.append(text[i:j])
            i = j
            continue
        if c == '/' and i + 1 < n and text[i + 1] == '*':
            j = text.find('*/', i + 2)
            j = n if j < 0 else j + 2
            out.append(text[i:j])
            i = j
            continue
        if c.isalpha() or c == '_':
            j = i
            while j < n and (text[j].isalnum() or text[j] == '_'):
                j += 1
            word = text[i:j]
            val = param_values.get(word.lower())
            out.append(f"({val})" if val is not None else word)
            i = j
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _is_literal_constant_text(text: str) -> bool:
    """True when *text* is a C++ literal usable in a ``constexpr`` init.

    ``constexpr`` requires a constant expression and a literal type, so this
    gates PARAMETER-as-constexpr emission: a value that renders to a function
    call or a non-literal-type constructor (``f2c::kind(1.0)``,
    ``f2c_c8{..}``) must keep the object form, which C++ accepts.
    Testing the rendered text decides exactly what the compiler will see.
    """
    s = (text or "").strip()
    if not s:
        return False
    if _CONSTEXPR_OTHER_LITERALS.count(s) or s.startswith('"') or s.startswith("'"):
        return True
    return bool(_CONSTEXPR_LITERAL_RE.match(s))


_IDENTIFIER_TOKEN_RE = re.compile(r"[A-Za-z_]\w*")


def _is_cpp_side_impl(unit_name: str) -> bool:
    """EDD conversion contract: a stem already converted to C++ keeps its
    Fortran source as a ``cpp_``-prefixed stub, and that stub must not bind
    BLOCK DATA-initialized COMMON members (the C++ side owns that storage).

    This is the alforce incremental-conversion naming convention (see
    edd_loop / cpp_candidates), not an arbitrary Fortran rule — kept as a
    single named predicate so the convention is documented in one place
    (audit finding 8).  In single-file conversion the prefix is the only
    signal available that the unit has a C++-side twin.
    """
    return unit_name.startswith('cpp_')


def _extent_is_constant(extents: List[str], ctx: PassContext) -> bool:
    """True when every extent expression is a compile-time constant.

    A constant extent is an integer literal or an expression over PARAMETER
    constants only (``is_parameter`` in the symbol table — the semantic
    authority for "constant", resolved per-unit through ``lookup``).  Any
    extent that reads a non-PARAMETER symbol — dummy/ENTRY argument, module
    variable, COMMON member, unit-local — makes the array automatic:
    gfortran ``-fno-automatic`` does NOT SAVE automatic arrays, they are
    re-allocated at every entry with the current extent value (gfortran
    manual: "-fno-automatic ... does not affect automatic arrays"; verified
    against gfortran 13: a dummy-extent array re-sizes on a second call
    with a larger N).  Hoisting one to file scope reads the extent at
    static-init time — before main(), while a module variable still holds
    its initial value (sized-0 array -> nullptr data -> segfault,
    gap_fno_automatic_module_extent_array) — or references a name that only
    exists inside the body (gap_fno_automatic_dummy_extent_array).
    """
    gs = ctx.global_symbols
    for e in extents:
        for tok in _IDENTIFIER_TOKEN_RE.findall(str(e).lower()):
            sym = gs.lookup(tok)
            if sym is None or not sym.is_parameter:
                return False
    return True


def _contained_address_refs(node: Any) -> Set[str]:
    """Every CONTAINS procedure NAME *node* hands out as a code address.

    A ``procedure(iface)`` dummy is handed a code address (F2018 15.5.2.4),
    which ``CallABIClassifierPass`` stamps on the argument as
    ``HirCallArg.arg_abi == "contained_proc"``.  The stamp is READ here — it
    is the classifier's own answer, computed from the same call association
    authority (``hir.call_args``) the lowering wraps arguments with, and it
    stays correct for an argument of a nested call because the walk below is
    the generic dataclass descent (AGENTS rule #8: one traversal, one
    answer).

    The consumer is ``_order_contains_by_dependency``: a name handed out is
    RESOLVED at the reference point, so the callee's lambda must be declared
    first, exactly as a called one must.  (The capture-default is no longer a
    consumer — a handed-out child keeps ``[&]`` like every other child, since
    the ABI address of a capturing closure is the runtime's business; see
    ``runtime/abi_mangle.h``.)
    """
    from dataclasses import fields, is_dataclass
    from src.hir.nodes import HirCallArg

    found: Set[str] = set()

    def _visit(item: Any) -> None:
        if isinstance(item, HirCallArg) \
                and getattr(item, 'arg_abi', '') == "contained_proc":
            expr = getattr(item, 'expr', None)
            name = (getattr(expr, 'name', '') or '').lower()
            if name:
                found.add(name)
        if not is_dataclass(item):
            return
        for f in fields(item):
            val = getattr(item, f.name)
            if isinstance(val, list):
                for sub in val:
                    _visit(sub)
            elif is_dataclass(val):
                _visit(val)

    _visit(node)
    return found


def _hands_out_contained_address(hu: Any) -> bool:
    """Whether this unit hands out an internal procedure's code address.

    Such a unit declares the runtime's ``f2c::proc_scope`` at its entry, so
    the bindings its activation claims are released when it returns — the
    address of an internal procedure is valid only while its host instance
    is active (F2018 NOTE 12.18), and the next activation of the same host
    must reuse the same bound address.

    The unit's OWN body answers this, because a child's address can only be
    handed out from code inside the unit that declares it — the host owns the
    lambdas of its children, so a child handed out from a SIBLING's body
    (``call consume(pass_cb)`` with both children of one host) is still this
    host's activation.  The answer is ``_contained_address_refs``'s over the
    whole unit: the same ``arg_abi`` stamp, the same walk, so this predicate
    and the dependency ordering can never disagree about which names cross
    the ABI.
    """
    return bool(_contained_address_refs(hu))


def _proc_scope_decl(hu: Any) -> CppVarDecl:
    """The activation scope declaration for a unit handing out an address.

    The name is derived from the unit's own name (lowercased, like every
    other C++ identifier here) so two units in one file — or a unit and its
    CONTAINS child — never collide; the runtime type comes from ``abi/names``
    like every other runtime spelling.
    """
    from src.abi.names import proc_scope_type_name
    name = f"_f2c_proc_scope_{hu.name.lower() if hu.name else 'main'}"
    return CppVarDecl(name=name,
                      type=CppFundamentalType(proc_scope_type_name(), 0))


def _cpp_expr_names(expr: Any, names: Set[str]) -> bool:
    """True when *expr* refers to any of *names* (lowercased).

    A C++-level question, asked where the C++ IR is the only thing in hand:
    a declaration initializer that names a CONTAINS sibling must be emitted
    AFTER that sibling's lambda, because the lambda is the name's only
    declaration.  Both spellings of a reference are read — a call
    (``CppFunctionCall.name``) and a bare designator
    (``CppVariableRef.name``) — since a procedure handed out as an address
    is the second.
    """
    if not names or expr is None:
        return False
    if isinstance(expr, (CppFunctionCall, CppVariableRef)):
        if (getattr(expr, 'name', '') or '').lower() in names:
            return True
    if not isinstance(expr, CppExpression):
        return False  # a raw string or opaque payload — names nothing
    for f in dataclass_fields(expr):
        v = getattr(expr, f.name, None)
        if isinstance(v, CppExpression):
            if _cpp_expr_names(v, names):
                return True
        elif isinstance(v, (list, tuple)):
            if any(_cpp_expr_names(x, names) for x in v):
                return True
    return False


def _contains_sibling_calls(contains: List[Any]) -> Dict[str, Set[str]]:
    """Which CONTAINS siblings each child refers to, by lowercased name.

    ONE traversal of the sibling call graph.  A child's body names a
    sibling either by CALLING it or by handing out its code address
    (``procedure(iface)`` actual); both are references the lambda body
    resolves at its own declaration point, so both are edges here.  The two
    consumers — the declaration ORDER (``_order_contains_by_dependency``)
    and the recursion verdict (``_recursive_contains_names``) — read this
    one map, so they cannot disagree about what calls what.

    A name referenced but not declared among the siblings (an external
    procedure, an array element that looks like a call) is not an edge.
    """
    from src.passes.hir_utils import collect_func_calls as _collect_calls
    names = {c.name.lower() for c in contains if c.name}
    edges: Dict[str, Set[str]] = {}
    for c in contains:
        if not c.name:
            continue
        calls: Set[str] = set()
        for s in c.body:
            _collect_calls(s, calls)
        # A sibling whose NAME this child hands out is a dependency exactly
        # like a sibling it calls: the lambda body resolves that name at its
        # own declaration point, so the callee's lambda must come first.
        calls |= _contained_address_refs(c)
        edges[c.name.lower()] = calls & names
    return edges


def _recursive_contains_names(edges: Dict[str, Set[str]]) -> Set[str]:
    """CONTAINS children that reach THEMSELVES through the sibling graph.

    These are the Fortran procedures that may invoke themselves, and they
    are exactly the ones a C++ ``auto`` lambda cannot express: the
    self-referential call inside the lambda body needs the type ``auto``
    would still be deducing from that body, and no reordering of the
    declarations removes a cycle.

    The CALL GRAPH (``edges``, from ``_contains_sibling_calls``) is the
    authority, not the source ``RECURSIVE`` prefix.  The prefix is an
    incomplete witness in both directions: gfortran accepts ``call p; call
    q`` between two unmarked siblings that call each other (indirect
    recursion needs no prefix — only a DIRECT self-reference does), so a
    prefix-driven answer leaves the mutual case broken; and the prefix is
    also absent on every case the graph does cover.  Reading the graph
    answers both with one rule.

    A child that names itself only in its OWN body is a one-node cycle and
    the same walk finds it, so a direct self-call needs no special case.
    """
    recursive: Set[str] = set()
    for start in edges:
        # Anything reachable from `start` by one or more edges; `start` in
        # that set means the child (transitively) calls itself — a direct
        # self-call included, since `start`'s own edge set is walked first.
        seen: Set[str] = set()
        frontier = list(edges[start])
        while frontier:
            nxt = frontier.pop()
            if nxt in seen:
                continue
            seen.add(nxt)
            frontier.extend(edges.get(nxt, ()))
        if start in seen:
            recursive.add(start)
    return recursive


def _order_contains_by_dependency(
        contains: List[Any],
        edges: Dict[str, Set[str]],
        pre_bound: Set[str]) -> List[Any]:
    """Order CONTAINS subprograms so callee lambdas are declared first.

    Sibling internal subprograms see each other via host association and may
    call one another.  Each is lowered to a C++ lambda, and a lambda body
    resolves sibling names at its own declaration point — so a callee lambda
    must be declared before its callers.  ``edges`` is the sibling call graph
    (``_contains_sibling_calls``), the same map the recursion verdict reads.

    ``pre_bound`` names the cycle members (``_recursive_contains_names``):
    their names are ALREADY BOUND when this order is emitted, by the forward
    declarations the caller hoists ahead of every body.  Seeding the
    satisfied set with them is not an optimisation but the correctness
    condition for everything AROUND the cycle — a caller of a cycle member
    is blocked by the cycle itself, so leaving those edges in force would
    stall the topological walk and dump the caller and its own callees into
    the source-order tail, emitting the caller before the callee it names
    (measured: host → aaa → bbb → ccc, only ccc recursive, emitted
    ``auto aaa`` calling ``bbb`` three statements before ``auto bbb``).
    """
    pending = [c for c in contains if c.name]
    callees_of: Dict[str, Set[str]] = {
        c.name.lower(): set(edges.get(c.name.lower(), ())) for c in pending}
    ordered: List[Any] = []
    done = {n.lower() for n in pre_bound}
    while pending:
        ready = [c for c in pending if not (callees_of[c.name.lower()] - done)]
        if not ready:
            break  # unreachable: every cycle member is in pre_bound
        for c in ready:
            ordered.append(c)
            pending.remove(c)
        done |= {c.name.lower() for c in ready}
    ordered.extend(pending)  # unreachable tail: keep source order
    return ordered


def _fortran_to_cpp_string(s: str) -> str:
    """Convert a Fortran character literal to a C++ string literal.

    Handles single-quoted Fortran strings: strips outer quotes,
    collapses doubled quotes, and wraps in C++ double quotes.
    Returns the original string if it doesn't look like a Fortran literal.
    """
    if len(s) < 2:
        return s
    # Single-quoted Fortran literal: 'hello' → "hello"
    if s[0] == "'" and s[-1] == "'":
        inner = s[1:-1]
        # Collapse doubled single quotes: it''s → it's
        inner = inner.replace("''", "'")
        # Escape backslashes, double quotes
        inner = inner.replace("\\", "\\\\")
        inner = inner.replace('"', '\\"')
        return f'"{inner}"'
    # Double-quoted Fortran literal: "hello" → "hello" (same in C++)
    if s[0] == '"' and s[-1] == '"':
        return s
    return s


def _broadcast_scalar_array_init(cpp_type: Optional[CppType],
                                 scalar_value: str) -> str:
    """Broadcast a scalar module-global init over a whole array.

    ``CHARACTER(LEN=31) :: ERR_SUB_NAM(1000) = ' '`` applies the scalar
    initializer to every element — the F2018 rule that a scalar
    initialization expression in an array declaration initializes each
    element, equivalently to the array constructor ``(/ (' ', I=1,1000) /)``.
    A raw C array has no scalar-init spelling: ``T a[N] = v`` is ill-formed
    C++, and the one-element aggregate ``T a[N] = { v }`` value-initializes
    only element 0 — the remaining elements default-construct (zeros for
    fstring, not Fortran's space padding).  The correct C++ form is the full
    brace-enclosed list ``{ v, v, ... }``, produced through the shared CppIR
    authority (``build_array_static_init_list``) — the same one the DATA and
    array-constructor module-global paths use, so all three forms land on
    identical syntax.  Returns *scalar_value* unchanged when *cpp_type* is
    not an array or any extent is symbolic (no compile-time known size).
    """
    if not isinstance(cpp_type, CppArrayType) or not cpp_type.extents:
        return scalar_value
    total = 1
    for e in cpp_type.extents:
        t = _try_int(e)
        if t is None:
            return scalar_value
        total *= t
    # The authority returns None for a symbolic extent (no compile-time known
    # size); this helper's contract is a string, and it already falls back to
    # the scalar spelling in every case it cannot expand.
    from src.cpp_ir.transform import build_array_static_init_list
    return build_array_static_init_list(
        cpp_type, {pos: scalar_value for pos in range(total)}) or scalar_value


def _build_struct_ptr_defaults(ctx_pass: PassContext
                               ) -> Dict[str, List[tuple]]:
    """``{struct_name: [(component, declared initializer HIR expr), ...]}``.

    The POINTER components whose declaration initializer names a TARGET
    (``integer, pointer :: p => t``) — an ASSOCIATION (F2018 7.5.4.2 with
    10.2.2), not a value.  The target is an ordinary variable of whatever
    scope an OBJECT of the type is declared in, so the association cannot be
    stated as a C++ member initializer: the struct DEFINITION has no access
    to it.  It is replayed where the object is declared
    (``stmt_hir._decl_emit_var``).

    Read from the SAME authority the struct emission reads (the type
    definitions: ``HirStructureDef`` in the HIR, which ``TypeDeclPass``
    turns into ``ctx.struct_defs``), never from a second table of names.  A
    ``=> null()`` default needs no replay — the descriptor's default state
    IS disassociated.
    """
    from src.hir.nodes import HirStructureDef, is_null_init

    def walk(hu: Any, into: Dict[str, List[tuple]]) -> None:
        for stmt in getattr(hu, 'body', None) or []:
            if not isinstance(stmt, HirStructureDef):
                continue
            entries = [(m.name.lower(), m.initial_value)
                       for m in (stmt.members or [])
                       if getattr(m, 'is_pointer', False)
                       and m.initial_value is not None
                       # A PROCEDURE-pointer component's default is the
                       # procedure's ADDRESS and it is stated by the struct
                       # definition itself (``type_mapping`` renders it);
                       # this replay is for DATA-pointer associations.
                       and not str(getattr(m, 'var_type', '')).startswith(
                           "PROCEDURE")
                       and not is_null_init(m.initial_value)]
            if entries:
                # A name two scoping units both define denotes the definition
                # the emitter picked — the LAST one, the same rule
                # ``TypeDeclPass._one_def_per_name`` applies to a collision
                # (``struct_members`` and ``struct_types`` are name-keyed for
                # the same reason).
                into[stmt.name] = entries
        for child in getattr(hu, 'contains', None) or []:
            walk(child, into)

    result: Dict[str, List[tuple]] = {}
    for hu in ctx_pass.hir_units or []:
        walk(hu, result)
    return result
def _init_is_array_value(decl: Any, name: str) -> bool:
    """Whether PARAMETER *name*'s initializer is itself an ARRAY VALUE.

    Read from the initializer's RESOLVED type (``symbol.init_value.cpp_type``,
    ExprTypeResolutionPass) — the same authority the emitted container is
    declared from.  The node class cannot answer it (a call returning an
    array and a call returning a scalar are both calls), and the rendered
    text cannot either, so a text-driven rule had to guess: it broadcast
    ``transfer(r1, 1_4, 2)`` once per declared element, making an
    array-of-arrays initializer out of a single array value (measured:
    gap_dg_transfer_simplify_2).

    ``False`` when the declaration or the symbol is not found: unknown is not
    an array value, and the scalar-expansion rule stays in force.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CppArr
    if decl is None:
        return False
    for sym in getattr(decl, 'variables', None) or []:
        if not sym.name or sym.init_value is None:
            continue
        if name and sym.name.lower() != name.lower():
            continue
        return isinstance(getattr(sym.init_value, 'cpp_type', None), _CppArr)
    return False


def _static_inquiry_text(decl: Any, name: str, ctx: Any) -> Optional[str]:
    """The constant value of a PARAMETER's storage-inquiry initializer, or None.

    ``STORAGE_SIZE(x)``, ``SIZE_OF(x)`` and ``C_SIZEOF(x)`` are INQUIRY
    functions: their result is a property of the ARGUMENT's declared type
    (F2018 16.9.191 / 16.9.180 / 16.9.49), so a named constant initialized
    with one has a compile-time value whenever that type has a static shape.
    Written as an expression instead, the initializer reads a unit object —
    and a unit PARAMETER is declared BEFORE the unit's own declarations, so
    a ``static`` initializer naming one does not even see it (measured:
    gap_dg_pr105954's ``integer, parameter :: k = storage_size(d)`` before
    ``type(t) :: d``).

    The size is asked of the ONE authority for a declared type's ForTRAN
    storage size (``lowering.io_hir._static_storage_size``: kind bytes, a
    CHARACTER's length, an array's element count, a derived type's components
    with no padding).  STORAGE_SIZE counts BITS of one ELEMENT (an array
    argument's element, not the whole array), the other two count bytes of
    the object.

    ``None`` when the initializer is not such a call, when the argument is
    not an object with a declared static type, or when the authority cannot
    state the size — the caller then keeps the expression it had.
    """
    if decl is None:
        return None
    from src.hir.nodes import HirFunctionCall, HirVariable
    from src.hir.storage_size import inquiry_storage_value
    for sym in decl.variables:
        if not sym.name or sym.init_value is None:
            continue
        if name and sym.name.lower() != name.lower():
            continue
        call = sym.init_value
        if not isinstance(call, HirFunctionCall) or not call.args:
            return None
        intrinsic = (call.name or "").upper()
        if intrinsic not in ("STORAGE_SIZE", "SIZEOF", "C_SIZEOF"):
            return None
        arg = call.args[0]
        node = getattr(arg, 'expr', arg)
        if not isinstance(node, HirVariable):
            return None
        value = inquiry_storage_value(intrinsic, getattr(node, 'cpp_type', None),
                                      getattr(ctx, 'struct_members', None))
        return None if value is None else str(value)
    return None


def _build_struct_members(ctx_pass: PassContext
                         ) -> Dict[str, Dict[str, Tuple[CppType, List[str]]]]:
    """Build ``{struct_name: {member_name: (CppType, array_extents)}}``.

    Derived-type array members split into two C++ forms: fixed-size members
    are plain C arrays (``T member[N]`` — ``array_extents`` non-empty) and
    ALLOCATABLE members are ``f2c::arr<T, N>`` (``array_extents`` empty).
    Subscript lowering must know which form a member has (0-based ``[]`` vs
    1-based ``()``), and member-chain resolution (``o%items(2)%flags``) needs
    each member's full CppType to follow the chain — see
    lowering._member_c_array_extents / _resolve_struct_name.
    """
    result: Dict[str, Dict[str, tuple]] = {}
    sd_dict = ctx_pass.struct_defs or {}
    _parents: Dict[str, str] = {}
    for file_defs in sd_dict.values():
        for sd in file_defs:
            result[sd.name] = {
                m.name: (m.type, list(m.array_extents) if m.array_extents else [])
                for m in sd.members
            }
            if getattr(sd, 'extends', ''):
                _parents[sd.name] = sd.extends
    # The EXTENDS(parent) component the emitter declares (F2018 7.5.1): the
    # member chain resolves ``child%parent%...`` through this entry, so it is
    # registered here beside the declared components.
    from src.cpp_ir.cpp_types import CppNamedType
    for name, parent in _parents.items():
        result.setdefault(name, {}).setdefault(
            parent.lower(), (CppNamedType(name=parent), []))
    return result


def _build_struct_component_defaults(ctx_pass: PassContext
                                     ) -> Dict[str, List[tuple]]:
    """``{struct_name: [(component, rendered_default), ...]}`` in declaration order.

    F2018 7.5.9: a component's declared default initializes it when the
    object is CONSTRUCTED.  A derived-type object bound into EQUIVALENCE
    shared storage is never constructed (it is a reference into the
    primary's bytes), so the defaults have to be replayed there — and the
    values come from the same authority the struct emitter declares them
    from (``ctx.struct_defs``), never from a second reading of the source.
    """
    result: Dict[str, List[tuple]] = {}
    for file_defs in (ctx_pass.struct_defs or {}).values():
        for sd in file_defs:
            entries = [(m.name, m.init) for m in sd.members
                       if m.init is not None and not m.array_extents]
            if entries:
                result[sd.name] = entries
    return result


def _pointer_member_table(ctx_pass: PassContext) -> Dict[str, Dict[str, bool]]:
    """``{struct_name: {member_name: is_pointer}}`` — the DATA-pointer components.

    Folded by ``hir.struct_members.pointer_member_table`` from
    ``ctx.hir_units``, the declaration itself.  ``ctx.struct_defs`` cannot
    answer it: the emitted ``CppStructMember`` states the component's
    REPRESENTATION (which already encodes the attribute) but not the
    attribute, so a consumer asking a semantic question about the owner
    object (F2018 19.5.1.6 — what a construct's associate name is associated
    with when the selector is a pointer) has no entry to read.

    CACHED ON THE PassContext, not recomputed per unit.  The table is a
    function of ``hir_units`` alone, which does not change anywhere inside
    this pass, while the LowerContext that consumes it is rebuilt at every
    unit / ENTRY / label-copy boundary.  Recomputing it there meant one full
    walk of EVERY unit body per rebuilt context: measured on NASTRAN-95,
    ``structure_defs`` ran 1232 times over ~15.6k nodes each — 19.3M
    ``_walk`` calls and 82.6s of a 99.7s pass, which is the conversion's
    whole superlinear growth (250→500→1000 files: 33→113→472s).
    """
    cached = getattr(ctx_pass, '_struct_pointer_members_cache', None)
    if cached is not None:
        return cached
    from src.hir.struct_members import pointer_member_table
    table = pointer_member_table(ctx_pass.hir_units)
    ctx_pass._struct_pointer_members_cache = table
    return table


def _alloc_member_table(ctx_pass: PassContext) -> Dict[str, Dict[str, bool]]:
    """``{struct_name: {member_name: is_allocatable}}`` — ALLOCATABLE components.

    Same shape and same reason as ``_pointer_member_table`` above: the emitted
    ``CppStructMember`` states the REPRESENTATION, and an ALLOCATABLE
    component of a derived type is spelled the same ``f2c::arr<T,N>`` /
    ``f2c::fstring_dyn`` as a plain one, so the attribute is not recoverable
    from it.  F2018 7.5.6.3(1)'s "has an allocated allocatable subobject"
    clause needs the attribute.

    Same cache as ``_pointer_member_table`` above, for the same reason.
    """
    cached = getattr(ctx_pass, '_struct_alloc_members_cache', None)
    if cached is not None:
        return cached
    from src.hir.struct_members import allocatable_member_table
    table = allocatable_member_table(ctx_pass.hir_units)
    ctx_pass._struct_alloc_members_cache = table
    return table


def _build_struct_proc_components(ctx_pass: PassContext
                                  ) -> Dict[str, Dict[str, tuple]]:
    """``{struct_name: {member_name: (nopass, init_target, iface, pass_arg)}}``.

    Only the PROCEDURE-POINTER components of each derived type.  A call
    through one of them is an indirect call of a code address the OBJECT
    holds, so the lowering cannot treat it as a type-bound call (that would
    call the declared default instead of the address the object actually
    carries).  What it still must know is the component's own DECLARATION,
    read from the member: whether the call injects the passed-object
    argument — the component's NOPASS spec (F2018 R742) — which procedure
    the declaration names, whose first dummy settles the object's ABI class
    exactly as it does for a type-bound call
    (``call_hir.passed_object_arg_abi``), and the interface the component is
    declared with, whose dummies settle each actual's ABI object the same way
    a procedure dummy's interface does.  All of it comes from
    ``ctx.struct_defs`` — the same authority ``_build_struct_members`` reads.
    """
    result: Dict[str, Dict[str, tuple]] = {}
    for file_defs in (ctx_pass.struct_defs or {}).values():
        for sd in file_defs:
            for m in sd.members:
                if not getattr(m, 'is_proc_component', False):
                    continue
                init_target = (m.proc_init[1] if m.proc_init else '')
                result.setdefault(sd.name, {})[m.name] = (
                    bool(getattr(m, 'nopass', False)), init_target,
                    getattr(m, 'proc_iface', ''),
                    getattr(m, 'pass_arg', '') or '')
    return result


def _build_struct_extends(ctx_pass: PassContext) -> Dict[str, str]:
    """``{struct_name: parent_struct_name}`` — the EXTENDS chain.

    Delegates to ``hir.bindings.build_struct_extends``: the fold already
    exists and every consumer reads it from there (AGENTS.md §8).  Lowering
    needs it because a type INHERITS its parent's type-bound procedures
    (F2018 7.5.1), so a defined-I/O lookup that only reads the type's own
    table misses the generic entirely — ``type, extends(udt) :: more`` has
    no ``read(formatted)`` of its own (measured: gap_dg_dtio_4's
    ``read (10, '(dt)', iostat=ios, iomsg=iomsg) more1``, which fell back to
    transferring ``more1``'s components).
    """
    from src.hir.bindings import build_struct_extends as _bse
    return _bse(ctx_pass)


def _build_struct_modules(ctx_pass: PassContext) -> Dict[str, str]:
    """``{struct_name: owning module}`` from the same ``ctx.struct_defs``.

    The module a derived type is DECLARED in, read from the type definition
    itself (``HirStructureDef.module`` → ``CppStructDef.module``) — the
    scoping unit F2018 C774 makes a type-bound binding's target a module
    procedure of.  Read beside the member table because both answer questions
    about one declaration; a first definition wins, matching how a struct
    name denotes one emitted entity.
    """
    result: Dict[str, str] = {}
    for file_defs in (ctx_pass.struct_defs or {}).values():
        for sd in file_defs:
            owner = getattr(sd, 'module', '') or ''
            if owner:
                result.setdefault(sd.name.lower(), owner.lower())
    return result


def _build_struct_bindings(ctx_pass: PassContext) -> Dict[str, Dict[str, Any]]:
    """``{struct_name: {binding_name: binding}}`` — the shared fold.

    A derived type's type-bound procedures are declared in the type
    definition, beside its members and under the same struct name, so they
    are read from the same authority ``_build_struct_members`` reads — and
    folded by ``hir.bindings.build_struct_bindings``, the ONE fold the
    resolution passes read too.
    """
    return build_struct_bindings(ctx_pass)


def _struct_finals(ctx_pass: PassContext) -> Dict[str, List[str]]:
    """``{struct_name: [final subroutine names]}`` — ``hir.finalize``'s fold.

    The FINAL declarations live on the type definition beside its bindings,
    so the finalization call sites read them from the same authority.  The
    fold itself is shared (``src/hir/finalize.py``) so a future consumer
    cannot answer "which subroutines finalize this type" its own way.
    """
    return struct_finals(ctx_pass)


def _is_equiv_view_alias(s: Any) -> bool:
    """True for an EQUIVALENCE view alias declaration.

    View aliases are emitted as ``auto x = f2c::arr<T, N>(ptr, dims)`` — a
    non-owning wrapper over another variable's storage (``auto`` placeholder
    type, initializer a ``f2c::arr`` template instantiation).  Unlike owning
    ``CppArrayType`` declarations they hold no storage of their own, so they
    are never SAVE storage carriers and must not be hoisted to file scope
    (their anchor expression may reference function-local names).
    """
    if not isinstance(s, CppVarDecl):
        return False
    if not is_auto_cpp_type(s.type):
        return False
    init = s.init_expr
    return (isinstance(init, CppTemplateInstantiation)
            and init.template_name == ARR_TEMPLATE)


# The methods a DECLARATION's lowering emits beside it to fix a run-time
# property the C++ type cannot state (see ``_is_decl_lowering_companion``).
# Anything else is executable code, even when its receiver is a declared
# object.
_DECL_COMPANION_METHODS = frozenset({"resize", "resize_each", "set_lbound"})


class LowerToCppIRPass(Pass):
    """Orchestrate HIR → CppIR lowering via delegation to src.lowering.* modules.

    This class is now a thin orchestration layer.  All expression, statement,
    declaration, and COMMON lowering logic lives in ``src/lowering/``.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: (parse_result, List[CppTranslationUnit])
    """

    name = "lower-to-cppir"
    description = "Lower Fortran AST to CppIR via src.lowering.* modules"
    input_type = dict
    output_type = dict
    requires: Set[str] = {
        "hir_units", "global_symbols", "common_blocks_ir", "file_common_blocks", "equiv_groups",
        "flow_info", "param_globals", "file_includes", "struct_defs",
        "implicit_types", "module_vars", "module_use_map",
        "module_proc_map", "module_rename_map", "module_rename_owner",
        "module_visibility",
        "external_module_use", "external_struct_defs",
        "_external_fwd_decls", "format_labels",
        "call_arg_counts", "call_arg_visible_counts", "call_arg_hidden_counts",
        "blockdata_inits", "blockdata_constructors",
        "callee_signatures", "entry_names",
        "iface_descriptor_dummies", "iface_return_types",
        "iface_param_types",
        "array_result_functions", "array_result_shapes",
        "array_result_dims", "file_id_to_header",
        "func_def_file",
        "assumed_char_returns", "char_return_len_specs",
        "char_dummy_len_specs", "cray_pointer_names",
        "cray_pointee_names", "cray_ptr_to_pointees",
        "cray_ptr_to_pointees_by_unit",
        "bind_c_interface_names", "bind_c_interface_params", "bind_c_results",
        "module_proc_members",
        "module_proc_imports",
    }
    produces: Set[str] = {"_cpp_units", "_shared_headers", "_lower_errors", "_common_data_init", "_local_data_inits", "_array_data_inits", "_equiv_data_inits", "external_module_use"}

    # The active PassContext, installed by run() before any lowering starts.
    # Declared here (rather than in __init__) for the same reason the temp
    # counters below are: the pass is instantiated once at import/registry
    # time and run() is the entry point, so every lower_* helper may read it.
    # It is NOT Optional at any read site — each read happens inside run(),
    # after the assignment; the ``getattr(self, '_ctx', None)`` spellings this
    # replaced only produced ``Any`` and hid that invariant.
    _ctx: PassContext

    def __init__(self) -> None:
        self._dc = DiagnosticCollector()
        # Per-unit LowerContext cache.  The per-unit lowering state
        # (unit name, params, ENTRY names, flow, ...) is set once at the
        # start of each unit and does not change while its body is lowered,
        # so rebuilding the context per statement is wasted work.  The cache
        # is invalidated at every unit/context switch (_invalidate_lctx).
        self._lctx_cache: Optional[LowerContext] = None

        # ── Synthesized-temp counters (AUTHORITATIVE here, not on LowerContext) ──
        # _do_step_/_do_trip_/_do_it_<n> and _f2c_desc_<n>/_f2c_retbuf_<n>
        # names must be unique within the ONE generated C++ function they land
        # in.  LowerContext is REBUILT at unit/ENTRY/label-copy boundaries
        # (audit round 5): an ENTRY's own body and its GOTO-copied tail are
        # lowered under two fresh contexts but assembled into one child()
        # function — a per-ctx counter resets to 1 for each and they collide.
        # The counters therefore live here (per pass run, reset in run()),
        # are harvested from the cached ctx before every rebuild, and are
        # seeded into every fresh ctx (_build_lower_ctx_uncached).
        self._temp_do_trip_counter: int = 0
        self._temp_char_ret_counter: int = 0
        self._temp_select_counter: int = 0
        #: Synthesized finalization temporaries (``_f2c_fin_<n>``) — a
        #: function result of a finalizable type materialized so it can be
        #: finalized after the assignment that consumes it.
        self._temp_fin_counter: int = 0
        # file_id -> the ABI symbols of the procedures that file defines.
        # Built once per run (lazily, on the first file lowered) for the
        # COMMON/procedure name-collision opt-out; see
        # _init_file_lowering_state.
        self._proc_syms_by_file: Optional[Dict[str, Set[str]]] = None

        # ── Per-run PARAMETER index (see _params_by_file / _all_param_values_cached) ──
        # Every consumer below filters ``ctx.param_globals`` by the declaring
        # file, and each one re-derived ``os.path.normpath`` for every entry on
        # every file/unit.  That is O(files x params) — measured 61.8 s of a
        # 103.6 s ``lower-to-cppir`` on LAPACK (23.5 + 21.3 + 17.1), for an
        # index that cannot change during lowering.  Keyed by the identity of
        # the list it was built from, so a second run of the pipeline (unit
        # tests reuse the pass instance) rebuilds rather than serving stale
        # data from a previous context.
        self._param_index: Dict[str, list] = {}
        self._param_index_key: object = None
        self._pv_all: Dict[str, str] = {}
        self._pv_all_key: object = None

    def _harvest_lctx_counters(self) -> None:
        """Copy the cached ctx's temp counters back to the pass authority.

        Call before discarding/rebuilding the cached LowerContext so a fresh
        ctx (e.g. for an ENTRY label-copy phase) continues the sequence instead
        of restarting at 1 inside the same generated function.
        """
        if self._lctx_cache is not None:
            self._temp_do_trip_counter = self._lctx_cache.do_trip_counter
            self._temp_char_ret_counter = self._lctx_cache.char_ret_temp_counter
            self._temp_select_counter = self._lctx_cache.select_counter
            self._temp_fin_counter = self._lctx_cache.temp_fin_counter

    def _invalidate_lctx(self) -> None:
        """Discard the per-unit LowerContext cache.

        Call whenever the per-unit lowering context (_current_unit_name,
        params, ENTRY names, ...) changes, so the next _build_lower_ctx
        rebuilds with the fresh context.
        """
        self._harvest_lctx_counters()
        self._lctx_cache = None

    # Cache of ``ctx.global_symbols`` installed by run() — the scoped symbol
    # table every lowering helper resolves names against.  Declared for the
    # same reason as ``_ctx``: the ``getattr(self, '_global_symbols', {})``
    # spellings produced ``Any | dict[Any, Any]``, which hid both the table's
    # API and its (non-dict) type at every read.
    _global_symbols: ScopedSymbolTable

    # Naming context of the unit currently being lowered (``_enter_unit_context``
    # / ``_enter_child_context`` set them; ``_lower_contains_lambdas`` saves and
    # restores them across a CONTAINS child).  These are NOT Optional — every
    # read happens after a unit/child context was entered (the ``getattr(self,
    # ..., set())`` spellings they replaced made the read ``Any`` and hid the
    # invariant) — but mypy needs the type before the first assignment in a
    # later method, which is what these declarations provide.
    _current_unit_name: str
    _current_entry_names: Set[str]
    # The HOST unit's ENTRY names while a CONTAINS child is being lowered;
    # empty otherwise (see ``LowerContext.parent_entry_names``).
    _current_parent_entry_names: Set[str]
    _current_contained_names: Set[str]
    _current_result_name: str
    _current_array_result_var: str
    _current_unit_param_names: Set[str]
    # The HirUnit currently being lowered — the AUTHORITY for its own scope
    # key, so a CONTAINS child's host key is built from the unit object
    # (``unit_scope_key``) instead of from the unit's name, which several
    # units may share.  ``_enter_unit_context`` sets it; ``_enter_child_context``
    # reads it as the child's host.
    _parent_hu: Any = None

    # ── LowerContext builder ─────────────────────────────────────────

    def _build_lower_ctx(self) -> LowerContext:
        """Return the LowerContext for the current unit, cached per unit."""
        if self._lctx_cache is not None:
            return self._lctx_cache
        # Cache is None only after _invalidate_lctx() (which already harvested
        # the counters) or run()'s cache-clear (which deliberately discards
        # them) — nothing to harvest here.
        ctx = self._build_lower_ctx_uncached()
        self._lctx_cache = ctx
        return ctx

    def _fresh_lower_ctx(self) -> LowerContext:
        """Return the LowerContext, REBUILT from the current pass state.

        Same product as ``_build_lower_ctx`` except that it does not serve the
        per-unit cache: it re-reads ``_current_unit_name`` / params / ENTRY
        names / the temp counters at the point of the call.  That makes the
        returned context a ``LowerContext`` **object** rather than merely a
        reference to one, which is what a callee that *mutates* it needs —
        ``finalize_params`` writes the char-length defaults back into
        ``params`` and is keyed on the unit name, so a cached context from a
        previous unit would read a stale unit identity (the pass calls its
        cache-invalidating sequences before each unit switch, but a helper
        that mutates must not be able to observe the cache at all).

        Used only by the two sites that hand a context to a mutating callee;
        every read-only site keeps the cached ``_build_lower_ctx``.

        The rebuild must HARVEST the discarded context's counters first.
        ``_temp_*`` is the pass-level seed the rebuild starts from, and it is
        written only by ``_harvest_lctx_counters`` — so discarding the cache
        without it restarted the synthesized-temp sequence at 1 while the
        discarded context's temps were already emitted into the SAME function
        (measured: gap_dg_pr69514_2 emitted ``_f2c_arr_1 … _f2c_arr_9`` twice
        in one body — "redeclaration of '_f2c_arr_1'"; the unit's PARAMETER
        initializers are lowered through this rebuilt context, after the body
        has already used the counter).
        """
        self._harvest_lctx_counters()
        self._lctx_cache = None
        return self._build_lower_ctx()

    def _current_flow_state(self) -> tuple:
        """Assigned-GOTO targets and label codes from the unit's flow analysis."""
        unit_flow = getattr(self, '_unit_flow', None)
        assigned_targets: Dict[str, Set[int]] = {}
        assign_label_codes: Dict[str, Set[int]] = {}
        if unit_flow:
            assigned_targets = getattr(unit_flow, 'assigned_targets', {})
            assign_label_codes = getattr(unit_flow, 'assign_label_codes', {}) or {}
        return assigned_targets, assign_label_codes

    def _current_format_labels(self, ctx_pass: PassContext,
                               cur_unit: str,
                               cur_file_id: str = "") -> Dict[int, str]:
        """FORMAT labels for the current unit, falling back to its parent.

        The map is keyed by the integer statement label (that is the key the
        FORMAT lowering resolves against), which is why the return type is
        ``Dict[int, str]`` and not the ``Dict[str, Any]`` the untyped ``ctx``
        field used to force here.  It is looked up by
        ``(file_id, unit_name)`` — the same key ``FormatCollectorPass``
        writes — because a label belongs to one program unit, and two files
        routinely define a same-named unit (``sblat2.f``/``sblat3.f`` both
        have ``SCHK1``).  Keying by the name alone let one file's labels
        answer for the other's.
        """
        from src.passes.format_collector import _labels_key
        labels = ctx_pass.format_labels or {}
        fmt_labels = labels.get(_labels_key(cur_file_id, cur_unit), {})
        if not fmt_labels:
            parent_unit = getattr(self, '_current_parent_unit_name', '')
            if parent_unit:
                fmt_labels = labels.get(
                    _labels_key(cur_file_id, parent_unit), {})
        return fmt_labels

    def _build_lower_ctx_uncached(self) -> LowerContext:
        """Build an immutable LowerContext from current Pass state.

        Called at the start of lowering each unit/entry, so the context
        always reflects the correct current unit name, params, etc.
        """
        ctx_pass: PassContext = self._ctx
        assigned_targets, assign_label_codes = self._current_flow_state()
        cur_unit = getattr(self, '_current_unit_name', '')
        cur_file_id = getattr(self, '_current_file_id', '')
        cur_result_name = getattr(self, '_current_result_name', '')

        fmt_labels = self._current_format_labels(ctx_pass, cur_unit,
                                                 cur_file_id)

        file_flags = flags_for_file(ctx_pass, cur_file_id)

        return LowerContext(
            unit_name=cur_unit,
            file_id=cur_file_id,
            current_hu=getattr(self, '_current_hu', None),
            parent_unit_name=getattr(self, '_current_parent_unit_name', ''),
            as_contained_lambda=getattr(
                self, '_current_as_contained_lambda', False),
            result_name=cur_result_name,
            array_result_var=getattr(self, '_current_array_result_var', ''),
            entry_names=getattr(self, '_current_entry_names', set()).copy(),
            parent_entry_names=getattr(
                self, '_current_parent_entry_names', set()).copy(),
            unit_param_names=getattr(self, '_current_unit_param_names', set()).copy(),
            global_symbols=self._global_symbols,
            contained_names=getattr(self, '_current_contained_names', set()).copy(),
            cray_pointer_names=ctx_pass.cray_pointer_names,
            cray_pointee_names=ctx_pass.cray_pointee_names,
            cray_ptr_to_pointees=ctx_pass.cray_ptr_to_pointees,
            cray_ptr_to_pointees_by_unit=ctx_pass.cray_ptr_to_pointees_by_unit,
            call_arg_counts=ctx_pass.call_arg_counts,
            call_arg_visible_counts=ctx_pass.call_arg_visible_counts,
            call_arg_hidden_counts=ctx_pass.call_arg_hidden_counts,
            int_width=file_flags.int_width,
            real_width=file_flags.real_width,
            finit_local_zero=file_flags.finit_local_zero,
            fortran_compiler=file_flags.compiler,
            has_alt_return=getattr(self, '_current_has_alt_return', False),
            equiv_groups=self._current_unit_equiv_groups(ctx_pass),
            param_globals=ctx_pass.param_globals or [],
            param_values=_param_values_in_scope(ctx_pass, cur_unit, cur_file_id,
                                                self._global_symbols),
            assigned_targets=assigned_targets,
            assign_label_codes=assign_label_codes,
            struct_types=_struct_type_map(ctx_pass.struct_defs),
            struct_ptr_defaults=_build_struct_ptr_defaults(ctx_pass),
            struct_members=_build_struct_members(ctx_pass),
            struct_modules=_build_struct_modules(ctx_pass),
            struct_extends=_build_struct_extends(ctx_pass),
            defined_io_interface=dict(getattr(ctx_pass, 'defined_io_interface', {}) or {}),
            struct_bindings=_build_struct_bindings(ctx_pass),
            struct_finals=_struct_finals(ctx_pass),
            struct_proc_components=_build_struct_proc_components(ctx_pass),
            struct_pointer_members=_pointer_member_table(ctx_pass),
            struct_alloc_members=_alloc_member_table(ctx_pass),
            struct_defs=ctx_pass.struct_defs or {},
            external_struct_defs=ctx_pass.external_struct_defs or {},
            format_labels=fmt_labels,
            module_proc_map=ctx_pass.module_proc_map or {},
            module_proc_members=ctx_pass.module_proc_members or {},
            module_proc_imports=ctx_pass.module_proc_imports or {},
            module_rename_map=ctx_pass.module_rename_map or {},
            module_rename_owner=ctx_pass.module_rename_owner or {},
            external_module_use=ctx_pass.external_module_use or {},
            bind_c_interface_names=ctx_pass.bind_c_interface_names or {},
            bind_c_interface_params=ctx_pass.bind_c_interface_params or {},
            bind_c_interface_results=ctx_pass.bind_c_results or {},
            own_module_vars=getattr(self, '_own_module_vars', {}) or {},
            implicit_types=ctx_pass.implicit_types or {},
            callee_signatures=ctx_pass.callee_signatures or {},
            subroutine_entry_names=ctx_pass.entry_names or set(),
            iface_descriptor_dummies=ctx_pass.iface_descriptor_dummies or {},
            iface_return_types=ctx_pass.iface_return_types or {},
            iface_param_types=ctx_pass.iface_param_types or {},
            assumed_char_returns=ctx_pass.assumed_char_returns,
            char_return_len_specs=ctx_pass.char_return_len_specs or {},
            char_dummy_len_specs=ctx_pass.char_dummy_len_specs or {},
            callee_local_array_dims=(
                getattr(ctx_pass, 'callee_local_array_dims', None) or {}),
            callee_local_params=(
                getattr(ctx_pass, 'callee_local_params', None) or {}),
            hoisted_params=(
                getattr(ctx_pass, 'hoisted_params', None) or {}),
            array_result_functions=ctx_pass.array_result_functions or set(),
            array_result_shapes=ctx_pass.array_result_shapes or {},
            array_result_dims=ctx_pass.array_result_dims or {},
            # Seed the synthesized-temp counters from the pass authority (see
            # the field comment on _temp_do_trip_counter / _temp_char_ret_counter):
            # every fresh ctx continues the run-wide monotonic sequence, so
            # temps stay unique across ctx rebuilds within one generated
            # function (audit round 5 — ENTRY body + label-copy tail).
            do_trip_counter=self._temp_do_trip_counter,
            char_ret_temp_counter=self._temp_char_ret_counter,
            select_counter=self._temp_select_counter,
            temp_fin_counter=self._temp_fin_counter,
        )

    def _equiv_groups_for(self, ctx_pass: PassContext, file_id: str,
                          unit_name: str) -> List[list]:
        """EQUIVALENCE groups of one unit, by its identity.

        Same authority and same key shape as
        :meth:`_current_unit_equiv_groups` (EquivAnalyzerPass keys the table
        by ``(file_id, unit_name)`` in the ORIGINAL case); this form exists
        for the MODULE path, which must ask for a CONTAINS child's groups
        BEFORE that child becomes the current unit.
        """
        for (fid, un), groups in (ctx_pass.equiv_groups or {}).items():
            if fid == file_id and str(un).lower() == (unit_name or "").lower():
                return groups
        return []

    def _module_common_info(self, ctx: PassContext, hu: Any,
                            common_blocks: List[CppCommonBlock],
                            names: Dict[str, Any]
                            ) -> Dict[str, tuple]:
        """A module's COMMON members as ``name → (block symbol, offset)``.

        COMMON membership is the symbol table's own answer (``is_common`` /
        ``common_name``, per-unit scope — the same fact SymbolCollectorPass
        stamps for every unit); a member's byte offset is the block layout's
        (``CppCommonBlock`` members, produced by CommonLoweringPass from the
        COMMON declaration).  Nothing is re-derived here.
        """
        info: Dict[str, tuple] = {}
        gs = ctx.global_symbols
        if gs is None:
            return info
        by_block: Dict[str, CppCommonBlock] = {
            (cb.name or "").lower(): cb for cb in (common_blocks or [])}
        for vname in names:
            sym = gs.lookup_in_unit(hu.name.lower(), vname, hu.file_id or "")
            if sym is None or not getattr(sym, "is_common", False) \
                    or not sym.common_name:
                continue
            cb = by_block.get(sym.common_name.lower())
            if cb is None:
                continue
            member = next((m for m in cb.members
                           if (m.name or "").lower() == vname), None)
            if member is None:
                continue
            info[vname] = (cb.cpp_name, member.offset)
        return info

    def _current_unit_equiv_groups(self, ctx_pass: PassContext) -> List[list]:
        """EQUIVALENCE groups of the unit currently being lowered.

        ``ctx.equiv_groups`` is keyed by ``(file_id, unit_name)`` with the
        ORIGINAL case (EquivAnalyzerPass stores ``hu.name`` verbatim), while
        ``_current_unit_name`` is lowercased — match case-insensitively,
        mirroring ``_lower_file_unit``.

        An ENTRY body lowers under the ENTRY's own name, but EQUIVALENCE
        groups belong to the parent HIR unit — fall back to
        ``_current_parent_unit_name`` (the parent unit, set by
        entry_hir._lower_entry_body) so an ENTRY body sees the parent's
        groups (e.g. DATA init of an EQUIVALENCE member only reached through
        an ENTRY call).
        """
        eq_map = ctx_pass.equiv_groups or {}
        file_id = getattr(self, '_current_file_id', '')
        uname = (getattr(self, '_current_unit_name', '') or '').lower()
        for (fid, un), groups in eq_map.items():
            if fid == file_id and str(un).lower() == uname:
                return groups
        pname = (getattr(self, '_current_parent_unit_name', '') or '').lower()
        if pname and pname != uname:
            for (fid, un), groups in eq_map.items():
                if fid == file_id and str(un).lower() == pname:
                    return groups
        return []

    # ── Analysis: survey HIR units before lowering ────────────────────

    def _survey_units(self, ctx: PassContext, h_units: list) -> None:
        """Pre-lowering survey: cache HIR units and resolve ABI name collisions.

        All unit names / per-unit call targets / shadowed variables live on
        the scoped symbol table (SymbolCollector annotates ``used_as_function``
        / ``used_as_variable`` per unit scope) — nothing here re-derives them
        from the HIR.
        """
        # ── Resolve shadowed-variable collisions with ABI function names ──
        # When a variable that shadows a procedure name has a safe_ident
        # (e.g. "case" → "case_" because "case" is a C++ keyword) colliding
        # with a procedure's ABI-mangled name, rename the variable with a
        # "_var" suffix to avoid the collision.
        gs = ctx.global_symbols
        abi_proc_names = {emit_abi_func_name(n) for n in gs.procedure_names()}
        for _n, _sym in gs.items_global():
            if _sym.is_external:
                abi_proc_names.add(emit_abi_func_name(_n))
        entry_names_by_unit: Dict[str, Set[str]] = {}
        for _hu in h_units:
            _ens = entry_names_of(_hu)
            if _ens:
                entry_names_by_unit.setdefault(_hu.name.lower(), set()).update(_ens)
            for _c in getattr(_hu, 'contains', []):
                _cens = entry_names_of(_c)
                if _cens:
                    entry_names_by_unit.setdefault(_c.name.lower(), set()).update(_cens)
        for _uname, _var_name, _sym in gs.items_each_scope():
            if not _uname:
                continue
            if _var_name == _uname or _var_name in entry_names_by_unit.get(_uname, set()):
                continue
            if not _sym.used_as_variable or _sym.used_as_function:
                continue
            _glob_sym = gs.lookup_global(_var_name)
            if not (gs.is_function(_var_name)
                    or (_glob_sym is not None and _glob_sym.is_external)):
                continue
            _safe_name = _safe_ident(_var_name)
            if _safe_name in abi_proc_names and _sym.cpp_name:
                _sym.cpp_name = _safe_name + "var"

    def _resolve_save_param_collisions(self, ctx: PassContext,
                                       h_units: list) -> None:
        """Pre-lowering: give each FILE-SCOPE local storage a unique cpp_name.

        Several Fortran entities share one flat file-scope C++ namespace: the
        module PARAMETER definitions (hoisted by ``_build_param_globals``,
        already deduped per file by ParamCollectPass) and every local whose
        storage is hoisted out of its function (``_hoist_unit_saves`` for a
        SAVE local, and an EQUIVALENCE group's DATA-initialised primary,
        which is the same storage question).  Two of them landing on one name
        is a C++ redefinition the Fortran source never had -- first seen as
        a SAVE local colliding with a same-file PARAMETER
        (gap_param_save_static_same_file), later as two EQUIVALENCE primaries
        of the same file colliding with each other
        (equiv_data_local_same_name_two_units, where no PARAMETER is
        involved at all).

        So the question asked here is the premise itself -- "is this
        file-scope name already taken?" -- and ``is_save`` is the symbol
        table's answer to "does this local's storage go to file scope?".
        Every body declaration, body reference and the hoisted definition
        read ``cpp_name``, so a rename stays consistent end-to-end.
        """
        # Per-file file-scope PARAMETER definition names — resolved against
        # the DECLARING unit's scope by ParamCollectPass (carried in the
        # entry's cpp_name), exactly as ``_build_param_globals`` names them.
        param_def_names: Dict[str, Set[str]] = {}
        for _entry in (ctx.param_globals or []):
            pname, ptype, pinit, psrc, pcpp_name = _entry[:5]
            _unit, _is_module = (_entry[5], _entry[6]) if len(_entry) > 6 else ("", False)
            # Only MODULE constants live at file scope, so only they can be
            # shadowed by a same-named file-scope SAVE local.
            if not pinit or not _is_module:
                continue
            _resolved = pcpp_name if pcpp_name else pname
            param_def_names.setdefault(
                os.path.normpath(psrc or ""), set()).add(_resolved.lower())

        file_units = self._group_units_by_file(h_units)
        for sf, units in file_units.items():
            # Names already spoken for at FILE scope in this file: the module
            # PARAMETER definitions (their own per-file dedup happens in
            # ParamCollectPass, so these are fixed points).
            taken = set(param_def_names.get(os.path.normpath(sf or ""), set()))
            _all = []
            for hu in units:
                _all.append(hu)
                _all.extend(self._iter_contained_units(hu))
            # Walk every hoisted-to-file-scope local and give it a name
            # nothing else at file scope holds.  The set of such locals is
            # the symbol table's answer -- ``is_save`` -- and NOT a guess
            # about which construct produced the storage: a SAVE local and an
            # EQUIVALENCE group's DATA-initialised primary both end up as
            # file-scope ``static`` definitions, and save_param_pass marks
            # both (DATA confers SAVE on the group's shared storage).
            #
            # Reading only "does it collide with a PARAMETER" was the earlier
            # form, and it is narrower than the premise it serves: the premise
            # is that two Fortran entities must not share one file-scope C++
            # name, and two EQUIVALENCE primaries of the same file collide
            # with each other while no PARAMETER is involved at all
            # (tests/e2e_single/equiv_data_local_same_name_two_units.f).
            # Colliding with a PARAMETER is one instance of the premise, not
            # the premise.
            # ONE entity is named ONCE.  A unit's scope is not a partition of
            # the file's entities: a module variable is reachable from the
            # module's own scope AND from every unit that USE-associates it
            # (``m1``'s ``numclusters`` appears under ``, ``m1``,
            # ``get_nfirst`` and the using program alike), and the scoped
            # table stores the SAME symbol object in each.  Walking scopes
            # therefore visited that one object several times, and since
            # each visit adds its answer to ``taken``, the second visit found
            # its OWN name taken and renamed the entity away from itself —
            # ``numclusters`` → ``numclusters_`` → ``numclusters__``.  Every
            # reference site lowered in the unit that was processed FIRST
            # kept the original spelling and the later ones got the mangled
            # one, so one object was emitted under two names and the file did
            # not compile (measured: gap_dg_use_12's ``nfirst(1:numclusters)
            # = get_nfirst()``, whose result extent read ``numclusters__``).
            # The premise is "two Fortran ENTITIES must not share one name",
            # so the collision test is against other entities — never
            # against this entity's own earlier spelling.
            seen: Set[int] = set()
            for hu in _all:
                if not hu.name:
                    continue
                ctx.global_symbols.set_current_unit(hu.name.lower(),
                    file_id=hu.file_id or "")
                try:
                    for vn in ctx.global_symbols.current_scope_keys():
                        _s = ctx.global_symbols.lookup_current(vn)
                        if _s is None or not _s.is_save:
                            continue
                        if id(_s) in seen:
                            # Same entity, another scope that can see it.
                            continue
                        seen.add(id(_s))
                        # A named constant has no storage and is never
                        # hoisted; COMMON/external storage is global by
                        # another route and keeps its own name.
                        if _s.is_parameter or _s.is_common or _s.is_external:
                            continue
                        _cur = _s.cpp_name or _safe_ident(vn)
                        if _cur.lower() in taken:
                            _cur = _unique_suffix(_cur, taken)
                            _s.cpp_name = _cur
                        taken.add(_cur.lower())
                finally:
                    ctx.global_symbols.set_current_unit(None)

    @classmethod
    def _iter_contained_units(cls, hu: Any) -> List[Any]:
        """Flatten a unit's CONTAINS tree (internal subprograms)."""
        _out = []
        for c in getattr(hu, 'contains', []):
            _out.append(c)
            _out.extend(cls._iter_contained_units(c))
        return _out

    # ── run ──────────────────────────────────────────────────────────

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        self._ctx = ctx  # preserved for _build_lower_ctx
        # Reset the synthesized-temp counter authority: fresh run → fresh
        # monotonic sequence (see the _temp_* field comments).  The cached
        # LowerContext from a PRIOR run must be discarded FIRST: otherwise the
        # first _invalidate_lctx() of this run would _harvest_lctx_counters()
        # from the stale cache and re-seed the prior run's final counter values
        # into this run's head — the reset would be a dead letter and two runs
        # on the shared module-level pass instance would drift (audit round 6
        # A1: unit tests / future in-process reuse run the pipeline twice on
        # the same LowerToCppIRPass).
        self._lctx_cache = None
        self._temp_do_trip_counter = 0
        self._temp_char_ret_counter = 0
        self._temp_select_counter = 0
        self._temp_fin_counter = 0
        self._proc_syms_by_file = None

        # ── Direct HIR lowering (ONLY path) ──
        hir_units = ctx.hir_units or None
        if not hir_units:
            self._dc.error("E040", "No HIR units available — cannot lower",
                           SourceLocation(file="<pipeline>"))
            ctx._cpp_units = []
            ctx._shared_headers = {}
            ctx._lower_errors = [("<pipeline>", "No HIR units")]
            return PassResult.failure(self._dc, partial_output=input_data)

        # Fold every USE-imported array's extents once, before any lowering
        # consumer reads them (subscript stride, slice extents, I/O fills,
        # extern declarations) — they must all see the same shape the defining
        # module's own .cpp emits (gap_module_param_cross_module_shape).
        self._fold_imported_array_extents(ctx)

        cpp_units, errors = self._lower_hir_units(ctx, input_data)

        if errors:
            for sp, err in errors:
                self._dc.error("E030", f"Lowering failed for {sp}: {err}",
                               SourceLocation(file=sp))

        # ── Fix COMMON block sizes for symbolic (PARAMETER-referenced) dims ──
        self._fix_common_symbolic_sizes(ctx)

        # ── Shared headers (COMMON blocks) ──
        shared = self._emit_shared_headers(cpp_units, ctx)

        ctx._cpp_units = cpp_units
        ctx._shared_headers = shared
        ctx._lower_errors = errors
        if errors:
            return PassResult.failure(self._dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=self._dc)

    def _fold_imported_array_extents(self, ctx: PassContext) -> None:
        """Fold USE-imported array extents on the authoritative import records.

        An explicit-shape array's extent is captured as a raw expression
        string (``CppArrayType.extents``).  A USE-imported array whose extent
        references a named constant of ANOTHER module — ``EMG_IFE(MEFE,MEFEI)``
        with MEFE/MEFEI PARAMETERs re-exported through the defining module —
        therefore carries the bare constant name in the using unit's record.
        The defining module's own .cpp folds that shape (module-body path);
        every consumer of the using unit's record (subscript stride, slice
        extents, I/O fills, extern declarations) must see the SAME folded
        shape — otherwise a bare identifier is emitted where the constant is
        not declared in the generated TU (BUILD_FAIL,
        gap_module_param_cross_module_shape).

        This is a lowering-time (transform) concern — Fortran-semantic shape
        names become C++ references — so it runs here, at the start of the
        orchestrating lowering pass, exactly once.  The fold reuses the single
        lowering authority ``mangle_external_module_extents`` (the
        dummy/automatic-array and module-body paths), so the records can never
        diverge from the shapes the module's own .cpp and the local-array
        paths emit.  It queries the DEFINING module unit's USE-import table
        (the same authority the module-body path folds against); a
        native-Fortran defining module has no unit record here, so its arrays
        fall back to the using unit's table (the historical behavior).
        """
        from src.lowering.expr_hir import \
            mangle_external_module_extents as _fold_extents
        module_file_map = {hu.name.lower(): hu.file_id
                           for hu in (ctx.hir_units or []) if hu.name}
        ext_use = ctx.external_module_use or {}
        for (fid, uname), imports in ext_use.items():
            for info in imports.values():
                if info is None:
                    continue
                cpp_type = info.get("cpp_type")
                if not isinstance(cpp_type, CppArrayType) \
                        or not cpp_type.extents:
                    continue
                owner = info.get("module")
                owner_fid = module_file_map.get(owner) if owner else None
                if owner_fid is not None and owner is not None:
                    # ``owner`` is the record's owning module; a record without
                    # one (hand-built imports may legitimately omit it) has no
                    # defining file to mangle against, so it takes the
                    # using-unit branch below.
                    folded = _fold_extents(
                        cpp_type, ext_use, owner_fid, owner)
                else:
                    folded = _fold_extents(
                        cpp_type, ext_use, fid, uname)
                if folded is not cpp_type:
                    info["cpp_type"] = folded

    @staticmethod
    def _fix_common_symbolic_sizes(ctx: PassContext) -> None:
        """Fix COMMON block sizes for symbolic (PARAMETER-referenced) dims."""
        _cb_param_map = {}
        for _entry in (ctx.param_globals or []):
            _pn, _pt, _pi, _psrc = _entry[:4]
            if _pi:
                _iv = _try_int(_pi)
                if _iv is not None:
                    if _pn.lower() not in _cb_param_map:
                        _cb_param_map[_pn.lower()] = _iv
        if not _cb_param_map:
            return
        for _cb in (ctx.common_blocks_ir or []):
            if not hasattr(_cb, 'members'):
                continue
            _new_total = 0
            _fixed = False
            for _m in _cb.members:
                _elem_sz = getattr(_m.type, 'size', 0)
                if _elem_sz <= 0:
                    _elem_sz = 4
                _count = 1
                _new_extents = []
                for _e in _m.array_extents:
                    _ev = _try_int(_e)
                    if _ev is not None:
                        _count *= _ev
                        _new_extents.append(str(_ev))
                    else:
                        _resolved = _cb_param_map.get(_e.lower())
                        if _resolved is not None:
                            _count *= _resolved
                            _new_extents.append(str(_resolved))
                            _fixed = True
                        else:
                            _new_extents.append(_e)
                _new_total += _elem_sz * _count
                if _fixed:
                    _m.array_extents = _new_extents
            if _fixed and _new_total > _cb.size:
                _cb.size = _new_total

    def _emit_shared_headers(self, cpp_units: List[CppTranslationUnit],
                             ctx: PassContext) -> Dict[str, str]:
        """Build shared COMMON headers/source (common_blocks.h/.cpp)."""
        from src.cpp_ir.emitter import CppEmitter
        all_cbs = []
        for tu in cpp_units:
            for cb in tu.common_blocks:
                if hasattr(cb, 'cpp_name'):
                    all_cbs.append(cb)
        if not all_cbs:
            return {}
        emitter = CppEmitter()
        seen = set()
        uq = []
        for cb in all_cbs:
            if cb.cpp_name not in seen:
                seen.add(cb.cpp_name)
                uq.append(cb)
        # BD-initialized COMMON block names come from BlockDataPass.
        bd_inits = ctx.blockdata_inits
        bd_blocks = {entry.get("common_name", "") for entry in bd_inits}
        return {
            "common_blocks.h": emitter.emit_common_blocks_header(uq),
            "common_blocks.cpp": emitter.emit_common_blocks_source(
                uq, bd_blocks),
        }

    # ── Path 1: Direct HIR lowering ──────────────────────────────────

    def _group_units_by_file(self, h_units: List[Any]
                             ) -> Dict[str, List[Any]]:
        """Group HIR units by their source file (normalized key)."""
        file_units: Dict[str, List] = {}
        for hu in h_units:
            sf = hu.source_file or "_unknown_"
            file_units.setdefault(sf, []).append(hu)
        return file_units

    def _file_id_for_source(self, ctx: PassContext, source_path: str) -> str:
        """Map ``source_path`` to its ``file_id`` from ``ctx.hir_units``."""
        for hu in ctx.hir_units:
            if hu.source_file == source_path:
                return hu.file_id
        return ""

    def _init_file_lowering_state(self, ctx: PassContext,
                                  file_id: str) -> Tuple[List[str], List[str], List[CppCommonBlock], List[CppCommonBlock], List[Any]]:
        """Initialize per-file lowering state (includes, COMMON, structs)."""
        cpp_includes = list(ctx.file_includes.get(file_id, {}).get('includes', []))
        forward_decls = list(ctx.file_includes.get(file_id, {}).get('forward_decls', []))
        # COMMON blocks owned by THIS file (per-file view precomputed by
        # CommonLoweringPass — LLVM-style analysis output, lookup here):
        # a unit with no COMMON statements must not emit project-wide
        # COMMON storage declarations (gap_alg01_2).
        file_common_blocks = list((ctx.file_common_blocks or {}).get(file_id, []))
        # Add common_blocks.h if this file has COMMON blocks
        local_commons_all = file_common_blocks
        if local_commons_all and '"common_blocks.h"' not in cpp_includes:
            cpp_includes.append('"common_blocks.h"')
        # ...and opt OUT of any block whose storage symbol this file also
        # uses as a PROCEDURE symbol.  Fortran keeps those namespaces apart
        # (NASTRAN-95 has `SUBROUTINE DRWAXS` and `COMMON /DRWAXS/`, in
        # different files) and one C++ translation unit cannot hold both, so
        # the shared header would otherwise declare `char drwaxs_[48]` beside
        # this file's `void drwaxs_(void*)`.  The file never declares that
        # COMMON (Fortran would not compile it if it did), so skipping it
        # costs nothing.  See emit_common_blocks_header.
        from src.cpp_ir.emitter import emit_abi_func_name
        block_syms = {cb.cpp_name for cb in (ctx.common_blocks_ir or [])}
        if block_syms:
            if self._proc_syms_by_file is None:
                m: Dict[str, Set[str]] = {}
                for hu in (ctx.hir_units or []):
                    if hu.name:
                        m.setdefault(hu.file_id, set()).add(
                            emit_abi_func_name(hu.name))
                self._proc_syms_by_file = m
            for sym in sorted(self._proc_syms_by_file.get(file_id, ())):
                if sym in block_syms:
                    cpp_includes.append(f'!F2C_SKIP_COMMON_{sym}')
        struct_defs = list(ctx.struct_defs.get(file_id, []))
        # Derived-type struct bodies whose defining module stays native
        # Fortran: the using unit's .h must re-emit them (there is no native
        # module header to include).
        struct_defs.extend(ctx.external_struct_defs.get(file_id, []))
        return (cpp_includes, forward_decls, file_common_blocks,
                local_commons_all, struct_defs)

    def _header_struct_includes(self, ctx: PassContext, file_id: str,
                                global_vars: List[CppGlobalVar],
                                file_struct_defs: List[Any]) -> List[str]:
        """Header ``#include`` directives for derived-type structs defined in
        another CONVERTED file.

        A header that declares ``extern output_targets F2C_ABI_MODULE(...)``
        (or a module variable whose type is a USE-imported derived type) must
        be able to name that struct.  When the struct's defining module is
        CONVERTED, its body lives in that module's own header — the using
        header must include it (a converted module emits a header, unlike a
        native-Fortran module whose struct body is re-emitted in place via
        ``external_struct_defs``).  This is the transitive-USE counterpart of
        ``external_struct_defs``: same authority (``ctx.struct_defs`` keyed by
        file_id), different emission (include vs re-emit), so the two paths are
        complementary — never both fired for the same struct.

        A struct body that lands in THIS header is a header-scope declaration
        too, and C++ requires each of its members' types to be COMPLETE where
        the containing struct is defined — so a member's defining header
        belongs here exactly as a global variable's does.  The reference set
        is one thing (types this header must be able to name); where the name
        is written — an ``extern`` global or a struct member — is not what
        decides it.  A member whose own type is a derived type is how a
        USE-imported component reaches the header at all: ``b_mod`` writes
        ``type(ta) :: inner`` with ``ta`` defined in ``a_mod``, so without
        this the emitted ``struct tb { ta inner; };`` names an undeclared
        type (016-json-fortran's ``json_file`` / ``json_core``).
        """
        # A struct defined in THIS file needs no include for its own name.
        own_struct_names = {(sd.name or "").lower()
                            for sd in file_struct_defs}
        all_struct_defs = ctx.struct_defs or {}
        # struct name → defining file_id (first definition wins).
        defining_file: Dict[str, str] = {}
        for fid, defs in all_struct_defs.items():
            for sd in defs:
                name = (sd.name or "").lower()
                if name and name not in defining_file:
                    defining_file[name] = fid
        if not defining_file:
            return []
        file_id_to_header = ctx.file_id_to_header or {}
        referenced: Set[str] = set()
        for gv in global_vars:
            collect_named_type_names(gv.type, referenced)
        for sd in file_struct_defs:
            for member in sd.members:
                collect_named_type_names(member.type, referenced)
        referenced.difference_update(own_struct_names)
        includes: List[str] = []
        for name in sorted(referenced):
            def_fid = defining_file.get(name)
            if not def_fid or def_fid == file_id:
                continue
            hdr = file_id_to_header.get(def_fid)
            if hdr:
                inc = f'"{hdr}"'
                if inc not in includes:
                    includes.append(inc)
        # ── Procedure symbols a struct member's DEFAULT INITIALIZER names ──
        # Same rule, same authority: the header must be able to NAME every
        # symbol its struct definitions spell.  A procedure-pointer
        # component's default initializer is a code address
        # (``void* p = reinterpret_cast<void*>(&F2C_ABI_MODULE(mod, proc))``)
        # and is part of the struct definition, so a CONVERTED procedure from
        # another module must be declared before it — which means including
        # that module's header, exactly as a foreign struct's type is.  A
        # procedure of THIS file needs no include: its ABI declaration is in
        # this header's own forward-declaration block, which the emitter
        # writes before the struct definitions.
        proc_includes = self._proc_init_header_includes(
            ctx, file_id, file_struct_defs, file_id_to_header)
        for inc in proc_includes:
            if inc not in includes:
                includes.append(inc)
        return includes

    @staticmethod
    def _proc_init_header_includes(ctx: PassContext, file_id: str,
                                   file_struct_defs: List[Any],
                                   file_id_to_header: Dict[str, str]
                                   ) -> List[str]:
        """Headers a struct member's default procedure-pointer needs.

        The member carries ``(owning module, procedure name)`` — recorded
        where the address was spelled, so this does not re-derive the owner.
        The defining FILE is the ABI-owning module's declaration of that name
        (``ctx.func_def_file``, whose DefSite also names the module a caller
        must USE — the discriminator when two modules export the same name);
        its header is the file include.  Emitting a reference to a symbol
        nothing declared is a compile error, so a name with no resolvable
        converted definer simply gets no include, exactly as
        ``_header_struct_includes`` treats an unknown struct.
        """
        wanted: Dict[str, str] = {}
        for sd in file_struct_defs:
            for member in sd.members:
                proc_init = getattr(member, 'proc_init', None)
                if not proc_init:
                    continue
                module, proc = proc_init
                key = proc
                if key not in wanted:
                    wanted[key] = module
        if not wanted:
            return []
        func_def_file = ctx.func_def_file or {}
        includes: List[str] = []
        for proc, module in sorted(wanted.items()):
            sites = func_def_file.get(proc) or ()
            for site in sites:
                if getattr(site, 'file_id', '') in ("", file_id):
                    continue
                owner = getattr(site, 'owner_module', '') or ""
                if module and owner and owner.lower() != module.lower():
                    continue
                hdr = file_id_to_header.get(site.file_id)
                if not hdr:
                    continue
                inc = f'"{hdr}"'
                if inc not in includes:
                    includes.append(inc)
                break
        return includes

    def _lower_file_unit(self, ctx: PassContext, hu: Any, file_id: str,
                         source_path: str,
                         file_common_blocks: List[CppCommonBlock],
                         file_level_static_vars: List[CppGlobalVar]
                         ) -> Optional[List[CppExternBlock]]:
        """Lower one HIR unit into extern blocks; None when the unit is skipped."""
        from src.hir.nodes import HirUnitKind as _HirUnitKind
        # Get EQUIVALENCE groups for this unit
        equiv_groups = []
        eq_map = ctx.equiv_groups or {}
        for (fid, uname), groups in eq_map.items():
            if fid == file_id and uname.lower() == hu.name.lower():
                equiv_groups = groups
                break

        # Get COMMON blocks (CppCommonBlock objects from CommonLoweringPass)
        # — this file's own blocks, not the project-wide list.
        local_commons = list(file_common_blocks)

        if hu.kind == _HirUnitKind.BLOCK_DATA:
            return None  # not callable — DATA init emitted as constructor

        funcs = self._lower_hir_unit_full(hu, ctx, equiv_groups, local_commons,
                                          file_level_static_vars, file_id, source_path)
        if not funcs:
            return None
        return [CppExternBlock(functions=[func]) for func in funcs]

    def _lower_file_units(self, ctx: PassContext, units: List[Any],
                          file_id: str, source_path: str,
                          file_common_blocks: List[CppCommonBlock],
                          file_level_static_vars: List[CppGlobalVar],
                          errors: List[Tuple[str, str]]
                          ) -> List[CppExternBlock]:
        """Lower all HIR units of one file, collecting per-unit errors."""
        extern_blocks = []
        for hu in units:
            try:
                blocks = self._lower_file_unit(ctx, hu, file_id, source_path,
                                               file_common_blocks, file_level_static_vars)
                if blocks:
                    extern_blocks.extend(blocks)
            except Exception as e:
                import traceback as _tb
                _tb.print_exc()
                errors.append((source_path, f"HIR lowering: {e}"))
                continue
        return extern_blocks

    def _collect_generated_fwd_decls(self, extern_blocks: List[CppExternBlock],
                                     forward_decls: List[str]
                                     ) -> Tuple[Set[str], Set[str]]:
        """Append emit_fwd_decl signatures for all generated functions.

        Returns ``(seen_fwd, seen_fwd_names)`` for dedup with external decls.
        """
        from src.abi.calling import param_void_ptr_name
        seen_fwd = set()
        seen_fwd_names = set()  # track function names for dedup
        for block in extern_blocks:
            for func in block.functions:
                if func.is_program:
                    continue
                sig = emit_fwd_decl(func, param_void_ptr_name)
                if sig and sig not in seen_fwd:
                    forward_decls.append(sig)
                    seen_fwd.add(sig)
                    # Only F2C_ABI_PROC(name) declarations (plain procedures)
                    # carry the bare name in the symbol — module procedures
                    # use F2C_ABI_MODULE(module, name), BIND(C) a bare C name.
                    if not func.is_bind_c and not func.module_name:
                        seen_fwd_names.add(func.name)
        return seen_fwd, seen_fwd_names

    def _merge_external_fwd_decls(self, ctx: PassContext, source_path: str,
                                  forward_decls: List[str],
                                  seen_fwd: Set[str],
                                  seen_fwd_names: Set[str],
                                  includes: List[str]) -> None:
        """Merge precomputed external/cross-file forward decls (ForwardDeclPass)."""
        curr_source_normalized = os.path.normpath(source_path)
        ext_decls = ctx._external_fwd_decls.get(curr_source_normalized, [])
        # Build set of already-included header base names — these provide
        # properly-typed declarations (emit_fwd_decl), so redundant
        # void*-based ABI decls (emit_abi_fwd_decl) would conflict.
        func_def_file = ctx.func_def_file or {}
        file_id_to_header = ctx.file_id_to_header or {}
        included_headers = {inc.strip('"') for inc in includes}
        for decl, decl_fname in ext_decls:
            if decl not in seen_fwd:
                if "\0" in decl_fname:
                    # ForwardDeclPass derives this pair from a USE-rename
                    # alias; the compound key keeps distinct (name, module)
                    # pairs apart.  The SYMBOL is what must not be declared
                    # twice: an alias fallback for a module procedure this
                    # very file defines would repeat its own declaration with
                    # a different return type ("conflicting declaration of C
                    # function").  ``seen_fwd_names`` cannot serve — it holds
                    # plain procedures only — so compare the mangled symbol.
                    # The symbol is the whole macro INVOCATION, from
                    # ``F2C_ABI_`` through the ``)`` that closes it — not a
                    # whitespace-split token, since the invocation contains a
                    # space (``F2C_ABI_MODULE(a_m, compute)``).  Splitting on
                    # that space reduces the key to the bare procedure name,
                    # a substring of every declaration of a same-named
                    # procedure, and every alias declaration after the first
                    # was silently dropped.
                    _start = decl.find("F2C_ABI_")
                    _end = decl.index(")(", _start) + 1
                    _sym = decl[_start:_end]
                    if any(_sym in other for other in seen_fwd):
                        continue
                    forward_decls.append(decl)
                    seen_fwd.add(decl)
                    continue
                if decl_fname and decl_fname in seen_fwd_names:
                    continue
                # Skip if this function's definition header is already included
                # (the properly-typed decl from that header is authoritative).
                # ANY definer counts: a name may have several, and this is a
                # "would that declaration already be visible" test — the one
                # whose header the include pass chose is among them.
                if decl_fname:
                    def_sites = func_def_file.get(decl_fname) or ()
                    if any(file_id_to_header.get(d.file_id, "") in included_headers
                           for d in def_sites):
                        continue
                forward_decls.append(decl)
                seen_fwd.add(decl)

    def _params_by_file(self, ctx: PassContext) -> Dict[str, list]:
        """``normpath(declaring file)`` → that file's PARAMETER entries.

        Built once per run.  ``ctx.param_globals`` is project-wide while every
        consumer below wants one file's slice, so each used to walk the whole
        list and call ``os.path.normpath`` on every entry — for every file and
        every unit.  The entries are stored as-is (the consumers apply their
        own ``is_module`` / declaring-unit filters, including the
        ``len(_entry) > 6`` default those filters depend on), so this only
        moves the normpath out of the loop; it cannot change which entries a
        consumer sees.

        EVERY entry is indexed, including one whose initializer the constant
        fold could not state (``_e[2] == ""``).  Which of those has a
        definition is a per-consumer question — a file-scope definition needs
        a foldable value, while a unit's own declaration can render the
        initializer expression itself — so the index must not answer it by
        omission.  Consumers that require a value test for one (they all did
        before this index existed, since the entry list is what they read).
        """
        entries = getattr(ctx, 'param_globals', None) or []
        key = id(entries)
        if self._param_index_key == key:
            return self._param_index
        index: Dict[str, list] = {}
        for _e in entries:
            if len(_e) < 5:
                continue
            index.setdefault(os.path.normpath(_e[3] or ""), []).append(_e)
        self._param_index = index
        self._param_index_key = key
        return index

    def _all_param_values_cached(self, ctx: PassContext) -> Dict[str, str]:
        """``_all_param_values(ctx)``, computed once per run.

        The result depends only on ``ctx.param_values_by_unit`` and
        ``ctx.param_globals`` — not on the file being lowered — so the
        per-file call site was rebuilding an identical project-wide dict
        6794 times (17.1 s on LAPACK).
        """
        sources = (getattr(ctx, 'param_values_by_unit', None),
                   getattr(ctx, 'param_globals', None))
        key = (id(sources[0]), id(sources[1]))
        if self._pv_all_key == key:
            return self._pv_all
        self._pv_all = _all_param_values(ctx)
        self._pv_all_key = key
        return self._pv_all

    def _build_param_globals(self, ctx: PassContext,
                             source_path: str) -> List[CppGlobalVar]:
        """Build THIS file's own file-scope PARAMETER constant definitions.

        A PARAMETER is a program-unit-scoped compile-time constant: Fortran
        emits no link-time symbol for it (cross-unit module PARAMETERs are
        inlined at their use sites — ModuleUsePass), so a same-named local
        PARAMETER in another file is an independent entity.  Each entry of
        ``ctx.param_globals`` carries the file that declared it; only entries
        owned by this file get a definition, emitted as an internal-linkage
        static — never an extern reference to another file's definition
        (that would fail to link when the defining file is absent from the
        link set; gap_char_param_global_ref).
        """
        # ── PARAMETER constants → file-scope statics ──
        # Use static globals (not constexpr) so &param yields non-const
        # void* for Fortran ABI compatibility, while internal linkage keeps
        # each file's copy independent (no multiple-definition, no
        # undefined-reference on partial link sets).
        # Must come BEFORE SAVE statics that reference PARAMETER names
        # to avoid static initialization order fiasco.
        global_vars = []
        src_norm = os.path.normpath(source_path)
        for _entry in self._params_by_file(ctx).get(src_norm, ()):
            pname, ptype, pinit, _psrc, pcpp_name = _entry[:5]
            _unit_low, is_module = (_entry[5], _entry[6]) \
                if len(_entry) > 6 else ("", True)
            # A program-unit PARAMETER is scoped to that unit (F2018 19.3.1)
            # and is emitted INSIDE its body by ``_build_unit_param_decls`` —
            # only a MODULE constant belongs at file scope, where the module's
            # other entities can share it.  The exception is a constant a
            # procedure's RESULT-LENGTH SPECIFIER names: that specifier is
            # evaluated at the CALL SITE, so the object has to be nameable
            # from there and from the callee's own body alike — one file-scope
            # object, published by CharLenPass under a unit-qualified name
            # (``hoisted_params``), which the reference below carries instead.
            _hoisted_name = (getattr(ctx, 'hoisted_params', None) or {}).get(
                (_unit_low, pname.lower()))
            if not is_module and not _hoisted_name:
                continue
            if not pinit:
                # A file-scope definition IS its value: an entry the constant
                # fold could not state has nothing to define here — EXCEPT a
                # PUBLISHED one, which this definition is now the only home
                # of.  ``_build_unit_param_decls`` skips it too, so its
                # initializer must be stated from its own declaring
                # declaration here, exactly as that path would have.
                if _hoisted_name:
                    _init_txt = self._hoisted_param_init_text(
                        ctx, source_path, _unit_low, pname)
                    if _init_txt:
                        global_vars.append(CppGlobalVar(
                            name=_hoisted_name, type=ptype,
                            is_static=True, init=_init_txt))
                continue
            # Definition name resolved against the DECLARING unit's scope by
            # ParamCollectPass (intrinsic-name collisions get cpp_name); never
            # re-resolved here — the current unit at this point is an
            # implementation detail (the last-lowered unit of the file), and
            # following it would pick up a same-named SAVE local's
            # disambiguated cpp_name (gap_param_save_static_same_file).
            resolved_name = (_hoisted_name if _hoisted_name
                             else (pcpp_name if pcpp_name else pname))
            # A PARAMETER array renders as a raw C array (is_c_array) so the
            # initializer list ``{e1, e2, ...}`` attaches directly; the
            # f2c::arr form has no public initializer-list ctor.  Same
            # internal-linkage static as a scalar PARAMETER (ABI-compatible
            # ``void*`` address, one copy per file).
            from src.type_mapping import param_array_storage_type as _pst
            emit_type = _pst(ptype)
            # A HOISTED unit constant binds a reference from its own unit's
            # body (``_build_unit_param_decls``), and a ``constexpr`` object is
            # const — a ``T&`` cannot bind to it.  It therefore keeps the
            # object form, which is also what the unit-declaration path already
            # chooses for every program-unit constant (see the measurement
            # recorded there).
            _ce = False if _hoisted_name else self._param_constexpr_ok(
                emit_type, pinit)
            global_vars.append(CppGlobalVar(
                name=resolved_name,
                type=emit_type,
                # A PARAMETER is a named compile-time CONSTANT with no link
                # symbol and no storage, so it is a `constexpr`, not a mutable
                # static.  Namespace-scope constexpr already has internal
                # linkage, so no `static` is needed (and adding one would be
                # redundant).  C++ requires a literal type and a constant
                # expression, so an array / CHARACTER / COMPLEX / LOGICAL or a
                # non-constant initializer keeps the object form.
                is_constexpr_def=_ce,
                is_static=not _ce,
                init=self._param_init_text(pinit),  # definition in this .cpp
            ))
        return global_vars

    @staticmethod
    def _param_array_init_text(init: str, array_type: CppArrayType,
                               is_array_value: bool = False) -> str:
        """The C++ initializer of an ARRAY PARAMETER, as an element LIST.

        A container's initializer is a brace-enclosed element list, so a
        SCALAR text — what the constant fold states for an array spelled with
        a scalar initializer (``integer, parameter :: b(2) = 0``, F2018
        C.10.1 scalar expansion) — is not one.  Emitted as-is it produced
        ``static f2c::array<f2c_i4> b = 0;`` ("conversion from 'int' to
        non-scalar type"), and for a zero-extent array with the raw C-array
        spelling, ``static f2c_i4 a[0] = 0;`` ("array must be initialized
        with a brace-enclosed initializer").

        The scalar is repeated once per element, which is what the expansion
        means; an extent that does not fold to an integer is left EXACTLY as
        it was rather than guessed at, so this cannot silently reduce a
        broadcast to a zero-fill (Compiler Invariant 8).

        *is_array_value* says the text is itself an ARRAY VALUE (a
        ``TRANSFER(..., SIZE=)`` result, a RESHAPE, a whole-array component),
        not one scalar.  That is a fact about the initializer's resolved
        type, which the caller reads from the declaration (see
        ``_init_is_array_value``) — the text alone cannot state it, since a
        call that returns an array and a call that returns a scalar render
        the same way.  Repeating an array value once per element asked for a
        container-of-containers: ``integer(4), parameter :: i1(2) = transfer
        (r1, 1_4, 2)`` became ``= {f2c::transfer(...), f2c::transfer(...)}``,
        which initializes no ``f2c::arr<f2c_i4>`` at all (measured:
        gap_dg_transfer_simplify_2).  Such a value initializes the container
        directly, exactly as the expression form does.
        """
        if init.lstrip().startswith("{") or is_array_value:
            return init
        # One element per ELEMENT of the array, whatever its rank: a C++
        # braced list fills the flat storage, and Fortran's scalar expansion
        # supplies every one of them.  Reading only extent 0 left a rank-N
        # parameter array with a scalar initializer unexpanded — ``x(*,*)=a``
        # where ``a`` folds to a scalar emitted ``static f2c_i4 x[1 * 2] = 0``
        # ("array must be initialized with a brace-enclosed initializer",
        # measured: gap_dg_implied_shape_4).
        n = 1
        for _e in array_type.extents:
            try:
                _k = int(str(_e).strip())
            except (TypeError, ValueError):
                return init
            if _k < 0:
                return init
            n *= _k
        return "{" + ", ".join([init] * n) + "}"

    @staticmethod
    def _param_init_text(init: str) -> str:
        """A PARAMETER's rendered initializer, as an OBJECT's initializer.

        The constant-expression renderer produces text a C++ compiler reads as
        a literal; that text is what a ``static``/``constexpr`` definition
        needs — with one normalization, for the CHARACTER case: a literal that
        still carries raw control bytes (an older ``achar(10)`` render is a
        bare newline inside the quotes) is re-escaped through the
        type-mapping reader/writer pair, whose output is a valid C++ literal
        by construction.  Every other initializer (a numeral, a runtime call,
        a HOLLERITH wrapper) passes through unchanged — they are not quoted
        character text.
        """
        from src.type_mapping import character_literal_cpp_text
        return character_literal_cpp_text(init)

    @staticmethod
    def _param_constexpr_ok(cpp_type: CppType, init_str: str) -> bool:
        """True when this PARAMETER can be a C++ ``constexpr``.

        constexpr needs a literal type AND a constant expression.  The runtime
        wrappers (``f2c::arr``, ``fstring``, the complex/LOGICAL helpers) are
        not literal types, and their initializers are brace constructors or
        function calls, so those PARAMETERs keep the object form — the same
        set gfortran gives real storage for when the constant is used in a
        context that needs an object (e.g. a CHARACTER constant).
        """
        if isinstance(cpp_type, (CppArrayType, CppStringType)):
            return False
        return _is_literal_constant_text(init_str)

    def _build_unit_param_decls(self, ctx: PassContext,
                                hu: Any) -> List[CppVarDecl]:
        """This unit's OWN PARAMETER constants, as unit-scope declarations.

        A PARAMETER declared in a program unit is scoped to that unit (F2018
        19.3.1 — no link symbol), so it is emitted at the top of the unit's
        body: visible to the unit and its CONTAINS children through host
        association, and to no sibling unit.  That scope IS the fix for the
        same-name collision a file-scope definition caused — two units of one
        file declaring ``K`` with different values used to collapse into a
        single object holding the first value.

        Module constants are emitted at file scope instead (``_build_param_globals``);
        BLOCK DATA has no body to hold them, so it keeps the file-scope form
        as the visible fallback.

        An entry whose initializer the constant fold could not state is still
        declared here — see ``_param_init_expr_from_decl`` for why this
        consumer, and not the file-scope one, is the one that can.
        """
        from src.hir.nodes import HirUnitKind
        if getattr(hu, 'kind', None) in (HirUnitKind.MODULE,
                                         HirUnitKind.SUBMODULE,
                                         HirUnitKind.BLOCK_DATA):
            return []
        src_norm = os.path.normpath(getattr(hu, 'source_file', '') or "")
        unit_low = (hu.name or "").lower()
        # This unit's PARAMETER declarations, by name — the shared authority
        # (``src/hir/params``) the pre-lowering gate also reads, so the
        # "which HIR declaration produced this entry" lookup below cannot
        # drift from the predicate that decided it was a PARAMETER.  Read once
        # per unit, not per entry.
        from src.hir.params import collect_unit_param_decls
        unit_param_decls = collect_unit_param_decls([hu]).get(unit_low, {})
        decls: List[CppVarDecl] = []
        for _entry in self._params_by_file(ctx).get(src_norm, ()):
            pname, ptype, pinit, psrc, pcpp_name = _entry[:5]
            _unit, _is_module = (_entry[5], _entry[6]) if len(_entry) > 6 \
                else ("", True)
            if _is_module:
                continue
            if _unit != unit_low:
                continue  # another unit's constant
            if (_unit, pname.lower()) in (getattr(ctx, 'hoisted_params', None)
                                          or {}):
                # Published at FILE scope instead (see ``_build_param_globals``):
                # one object serves both this unit's body and every call site
                # whose result-length specifier names it.  Declaring it here as
                # well would be a second instance — the very disagreement the
                # publication exists to remove.
                continue
            # Same storage form a file-scope PARAMETER array uses, so
            # ``kp[0]`` in a bound and ``kp`` in an actual argument are
            # spelled the same wherever the constant is emitted (the ONE rule
            # is ``param_array_storage_type``).
            from src.type_mapping import param_array_storage_type as _pst2
            emit_type = _pst2(ptype)
            # A unit-scope PARAMETER is a function-local `static`, NOT
            # `constexpr`.  The three candidate spellings measure as:
            #
            #   static <T> k = v;   + f2c_arg(k)   19.6M instructions
            #   static <T> k = v;   + &k           19.6M
            #   constexpr <T> k = v;+ f2c_arg(k)   27.7M
            #
            # `constexpr` is CONST, so `&k` (type `const void*`) cannot be
            # passed to the void*-ABI without a cast — `&k` alone does not even
            # compile.  Where the address escapes, that const-qualification
            # costs GCC its optimisation of the surrounding loop: the hot loop
            # moves into its caller and the accumulator is spilled from an XMM
            # register to a GPR, adding a movq round-trip per iteration (2 of
            # the 8M-instruction gap; REPRO tests/perf/perf_param_byref.f).
            # On MYSTRAN this is 3.25% of total CPU.
            #
            # Dropping `const` fixes it while keeping everything that matters:
            # a VALUE read still folds to an immediate exactly as `constexpr`
            # does (measured identical: 85.38M vs 85.40M instructions in a
            # value-read loop), because this translation unit never writes the
            # object.  Static storage duration also matches what the Fortran
            # reference build produces for a named constant — both projects
            # compile with `-fno-automatic` (.rodata object + link-time
            # address), not a stack temporary per call.
            #
            # An ARRAY PARAMETER keeps its object form (elements are addressed
            # through the container), so it is emitted `static` without a
            # constexpr spelling.
            init_expr = self._param_init_expr_from_decl(
                unit_param_decls.get(pname), pinit, ctx, pname)
            # An ASSUMED-LENGTH CHARACTER PARAMETER whose initializer the
            # constant fold could not state (``character(*), parameter :: t =
            # transfer(...)``) takes its length from the VALUE (F2018
            # 7.4.4.2: the named constant's type parameters are those of its
            # constant expression).  The declared type carries no length
            # (``fstring<0>``), while the lowered initializer's own C++ type
            # does — so the declaration names that type with ``auto``.  Only
            # the expression form is eligible: a folded literal is a
            # ``const char*`` under ``auto`` and would lose the element type.
            if init_expr is not None and isinstance(emit_type, CppStringType) \
                    and not getattr(emit_type, 'deferred', False) \
                    and (getattr(emit_type, 'length', 1) or 0) <= 0:
                emit_type = CppFundamentalType("auto", 0)
            if pinit:
                init = self._param_init_text(pinit)
                if isinstance(emit_type, CppArrayType):
                    init = self._param_array_init_text(
                        init, emit_type,
                        is_array_value=_init_is_array_value(
                            unit_param_decls.get(pname), pname))
            elif init_expr is not None:
                # The initializer may still be a COMPILE-TIME fact the
                # expression form cannot state: a standard inquiry about an
                # object whose declared type is static has a constant value
                # (F2018 16.9.191), but written as an expression it reads a
                # unit object that this declaration PRECEDES — and a static
                # object's initializer may not.  The value is folded to the
                # literal the inquiry defines, from the same storage-size
                # authority the I/O layer reads.
                _folded = _static_inquiry_text(
                    unit_param_decls.get(pname), pname, self._build_lower_ctx())
                if _folded is not None:
                    init = _folded
                    init_expr = None
                elif isinstance(emit_type, CppArrayType) \
                        and not _init_is_array_value(
                            unit_param_decls.get(pname), pname):
                    # A SCALAR-valued initializer of an ARRAY constant is the
                    # scalar expansion (F2018 C.10.1): broadcast it through
                    # the same rule a folded scalar takes, so the container
                    # gets one element per element (see
                    # ``_param_array_init_text``).
                    init = self._param_array_init_text(
                        init_expr.render(), emit_type)
                    init_expr = None
                else:
                    init = None   # the expression IS the initializer
            else:
                # Neither the constant fold nor the unit's own declaration can
                # state this initializer, so there is nothing honest to emit: a
                # declaration without one would silently give the constant the
                # storage's zero value.  Keep the loud failure (the body's
                # references then name no declaration) instead of inventing a
                # value.
                continue
            decls.append(CppVarDecl(
                name=pcpp_name if pcpp_name else pname,
                type=emit_type,
                is_static=True,
                init=init,
                init_expr=init_expr,
            ))
        return decls

    def _hoisted_param_init_text(self, ctx: PassContext, source_path: str,
                                 unit_low: str, pname: str) -> Optional[str]:
        """The TEXT initializer of a PUBLISHED unit constant.

        A published constant has exactly one declaration — the file-scope one
        this class emits — so when the constant fold could not state its
        value, the declaring unit's own ``HirDeclaration`` has to state it
        instead.  That is the same fallback ``_build_unit_param_decls``
        applies for a program-unit constant (``_param_init_expr_from_decl``),
        asked here from the unit the entry names, so the two emission sites
        cannot disagree about how such a constant is stated.

        ``None`` when the declaring unit or its declaration cannot be found —
        the reference then keeps its loud failure rather than an invented
        value (Compiler Invariant 8).
        """
        from src.hir.params import collect_unit_param_decls
        _src = os.path.normpath(source_path)
        units = [hu for hu in (getattr(ctx, 'hir_units', None) or [])
                 if os.path.normpath(getattr(hu, 'source_file', '') or "")
                 == _src]
        decls = collect_unit_param_decls(units).get(unit_low, {})
        expr = self._param_init_expr_from_decl(
            decls.get(pname), "", ctx, pname)
        return None if expr is None else expr.render()

    def _param_init_expr_from_decl(self, decl: Any, init_str: str,
                                   ctx: PassContext,
                                   name: str = "") -> Optional[Any]:
        """The C++ initializer of a PARAMETER the constant fold could not state.

        THE rule for both PARAMETER scopes: a program-unit constant
        (``_build_unit_param_decls``, whose declaration map is keyed per unit)
        and a MODULE constant (``_lower_module_body``, keyed per module) take
        their initializer from their own HIR declaration here — a named
        constant's declaration IS its value (F2018 19.3.1), so the two scopes
        cannot disagree about how such a constant is stated.

        *decl* is the ``HirDeclaration`` that declares the PARAMETER (the
        shared authority's answer, ``src/hir/params.collect_unit_param_decls``);
        ``None`` when the declaring scope's HIR has no such declaration.

        ``None`` when the constant fold already stated the initializer
        (``init_str`` — the literal the caller emits verbatim) or when no
        usable expression can be produced — see below.

        A PARAMETER is a compile-time constant, so the fold is asked FIRST and
        its answer is what a foldable initializer keeps.  The declaration is
        the fallback for the one shape the fold must refuse for a SCALAR: an
        expression whose operands are runtime calls (``f2c::epsilon(1.0e0)``).
        A scalar declaration is an initialized OBJECT in C++, not a value, so
        it accepts such an expression — and this is the only consumer that can
        emit it, because the two unit-body declaration paths deliberately skip
        PARAMETERs on the premise that this builder declares them
        (``_decl_should_skip``: "PARAMETER global"; ``build_implicit_decls``:
        ``_should_skip_implicit_decl``).

        An ARRAY PARAMETER is only given this fallback for an ARRAY-VALUED
        initializer: its declaration is a container, so a SCALAR expression
        is the wrong shape for it (the fold, which does render array
        constructors, is the authority for an element LIST).  A value whose
        own resolved type is an array (a call returning one, a whole-array
        component, another whole array) copy-initializes the container and is
        stated here; anything else keeps the previous behaviour — no
        declaration, and the body's references fail loudly.

        *name* selects the CONSTANT within *decl*.  One declaration may declare
        several (``integer, parameter :: upper(2) = ubound(f), lower(2) =
        lbound(f)``), each with its OWN initializer, so the first initialized
        variable of the declaration is not the answer for the second — it
        emitted ``lower = ubound(f)`` (measured: gap_dg_bound_simplification_1).

        Two authorities decide that an expression may be read here at all:

        * ``branch_scope.is_compiled`` — a declaration inside a conditional
          branch this build does not compile declares nothing of the program
          being built, so its initializer must not be read (json-fortran keeps
          ``#ifdef`` chains around PARAMETER declarations).  Every other
          PARAMETER reader applies the same test;
        * the statement-lowering authority (``lower_expr``) renders the
          expression, so a runtime name comes from
          ``intrinsics.FORTRAN_INTRINSIC_TO_C`` and an operand literal from the
          literal rule — the same spelling every other initializer in the unit
          gets, never a name spelled by hand here.
        """
        if init_str or decl is None:
            return None
        from src.hir import branch_scope
        if not branch_scope.is_compiled(decl):
            return None
        from src.lowering.expr_hir import lower_as_initializer, lower_expr
        from src.cpp_ir.cpp_types import CppArrayType as _CppArr
        for sym in decl.variables:
            if not sym.name or sym.init_value is None:
                continue
            if name and sym.name.lower() != name.lower():
                continue
            _is_arr = (isinstance(sym.cpp_type, _CppArr)
                       or bool(getattr(sym, 'is_array', False)))
            if _is_arr:
                # An array PARAMETER's C++ object is a CONTAINER, so its
                # initializer must be a value of that container.  A braced
                # element list is one (the constant fold states it when it
                # can), and so is an EXPRESSION whose type IS the container —
                # an array constructor, an array-valued operation such as
                # ``**``, or a runtime intrinsic whose result type IS an array
                # (``f2c::maxval(i, 1)``).  The latter shapes are the only
                # ones available when the fold declines, and they are the
                # right ones for a container: lowering in a VALUE context
                # (never ``lower_as_initializer``, whose braced-list form
                # cannot stand where an array value is meant) produces
                # ``f2c::pow(...)``/``f2c::ac_values<T>(...)``, whose type is
                # exactly the declaration's.
                #
                # An ELEMENTAL call over an array argument lowers to the
                # ``f2c::ido`` GENERATOR — a lazy stream with no storage, which
                # a container's initializer cannot take (gap_dg_len_trim's
                # ``integer, parameter :: l4(1) = len_trim(a)``) — so it goes
                # through ``f2c::to_array``, the runtime's materialization, the
                # same one every other array-value position uses.
                #
                # "Is an array value" is the VALUE's resolved TYPE — the same
                # ``cpp_type`` the emitted container is declared from — not the
                # node class that carries it.  A call returning an array
                # (``f2c::maxloc<f2c_i4>(i1)``), a whole-array component
                # (``x(1)%a``) and a whole named array are the same Fortran
                # value; testing for ``CppFunctionCall`` alone dropped the
                # others, leaving the constant undeclared (measured:
                # gap_dg_pr102817's ``integer, parameter :: p(1,2) = (x(1)%a)``).
                # A VIEW (section / substring / row / column) is excluded: it
                # owns no storage, so a container declaration has nothing to
                # copy-initialize from.  A bare C-array declaration has no such
                # constructor and keeps the loud refusal.  Fortran has no
                # scalar-valued initializer for an array constant (F2018 R769
                # requires an array value), so anything else keeps the previous
                # behaviour — no declaration, and the body's references fail
                # loudly.
                if not isinstance(sym.cpp_type, _CppArr) \
                        or getattr(sym.cpp_type, 'is_c_array', False):
                    return None
                from src.cpp_ir.expressions import (
                    CppSliceRef as _CSlice, CppSubstringRef as _CSub,
                    CppRowRef as _CRow, CppColRef as _CCol)
                from src.lowering.expr_hir import (
                    _materialize_generator_operand as _mat_gen)
                _av = lower_expr(sym.init_value, self._build_lower_ctx())
                if _av is None:
                    return None
                if isinstance(_av, (_CSlice, _CSub, _CRow, _CCol)):
                    return None
                if not isinstance(getattr(sym.init_value, 'cpp_type', None),
                                  _CppArr):
                    # A SCALAR-valued initializer for an array constant is
                    # legal Fortran — C.10.1's scalar expansion supplies
                    # every element (``integer :: b(2) = 0``).  It is
                    # returned here rather than refused, and the declaration
                    # broadcasts it through the ONE expansion rule
                    # (``_param_array_init_text``); refusing it dropped the
                    # declaration outright, so every later reference named
                    # nothing (measured: gap_dg_transfer_simplify_2's
                    # ``integer(8), parameter :: i1(2) = transfer([...], 0_8)``
                    # — a SCALAR result by F2018 16.9.209, since the rank
                    # comes from MOLD and SIZE, not from SOURCE).
                    return _av
                return _mat_gen(_av, sym.init_value, None,
                                self._build_lower_ctx())
            # The result is a ``CppVarDecl``'s initializer, so the declaration
            # supplies the target type: lowered as one (see
            # ``lower_as_initializer``).  A scalar declaration is an
            # initialized OBJECT in C++, so it accepts an expression whose
            # operands are runtime calls (``f2c::epsilon(1.0e0)``).
            _expr = lower_as_initializer(sym.init_value, self._build_lower_ctx())
            if _expr is None:
                continue
            return _expr
        return None

    def _module_param_init_text(self, param_decls: Dict[str, Any], vname: str,
                                ctx: PassContext) -> Optional[str]:
        """The TEXT initializer of a MODULE constant the fold could not state.

        The module-scope entry point to the shared rule
        (:meth:`_param_init_expr_from_decl`, which the unit-scope declaration
        path uses too): *param_decls* is this module's own PARAMETER
        declarations (``src/hir/params.collect_unit_param_decls``) and the
        initializer is the declaration's own constant expression.  Returning
        TEXT rather than the expression node is the caller's shape — a module
        constant is a ``CppGlobalVar``, whose ``init`` is raw text (unlike a
        ``CppVarDecl``, whose ``init_expr`` is the typed node).

        A named constant is the one entity whose defining-scope expression IS
        its consumer's inlining, so the historical empty ``{}`` (a silently
        wrong 0) makes the module's own definition disagree with every
        USE-imported reference to it, which inlines the expression.
        """
        expr = self._param_init_expr_from_decl(
            param_decls.get(vname), "", ctx, vname)
        return None if expr is None else expr.render()

    def _build_external_module_var_globals(self, ctx: PassContext,
                                           units: List[Any],
                                           source_path: str
                                           ) -> List[CppGlobalVar]:
        """Extern declarations for USE-imported variables of external modules.

        The defining module stays native Fortran, so the linker resolves these
        symbols in the Fortran object.  Emit ``extern T F2C_ABI_MODULE(mod, var)``
        (the module's Fortran-mangled symbol) so the body's mangled references
        resolve.  Definition lives in the Fortran object — never in this .cpp.

        The scan covers CONTAINS internal subprograms as well as top-level
        units: an internal procedure may import a module variable through its
        OWN ``USE`` statement (use association is scoped to that procedure,
        F2018 8.4.1.2 — the host does not see it), and the lambda lowering
        that procedure references the same ``F2C_ABI_MODULE`` symbol, so the
        extern declaration must be emitted or the C++ compile fails.
        ``ctx.external_module_use`` already carries the per-unit entries
        (ModuleUsePass scans recursively); only the collection here must walk
        the whole unit tree.
        """
        global_vars: List[CppGlobalVar] = []
        seen: Set[tuple] = set()
        from src.hir.nodes import HirUnitKind as _HirUnitKind
        # Module → file_id of THIS file's units: a same-file USE's mangled
        # symbol is DEFINED in this very TU (the module's own globals in
        # ``_lower_module_body`` — the same visibility authority that mangles
        # the reference via ``external_module_use``), so no ``extern``
        # declaration is needed.  Cross-file converted modules and external
        # (native-Fortran) modules are absent from the map and keep the
        # extern.  This skip is the extern half of ModuleUsePass's same-file
        # USE recording; the reference half always mangles.
        module_file = {hu.name.lower(): hu.file_id
                       for hu in units
                       if getattr(hu, 'kind', None) == _HirUnitKind.MODULE}

        def _collect_unit(hu: Any) -> None:
            key = (hu.file_id, hu.name.lower() if hu.name else "")
            for local, info in ((ctx.external_module_use or {}).get(key, {})).items():
                name = info["name"]
                module = info["module"]
                cpp_type = info["cpp_type"]
                if module_file.get(module) == hu.file_id:
                    # Same-TU definition — no extern declaration.
                    continue
                # A scalar PARAMETER constant inlines at its use sites and
                # emits no link-time symbol, so it must NOT get an extern
                # declaration (that would be an unresolved reference at link
                # time).  A PARAMETER ARRAY is a named constant too — no link
                # symbol — but it cannot inline as a literal: it materializes
                # as a LOCAL static array in this file (internal linkage,
                # exactly like the file's own scalar PARAMETERs in
                # ``_build_param_globals``), so the using unit's bare-identifier
                # subscripts resolve.  Never a mangled extern: no symbol
                # exists for a PARAMETER.
                if info.get("is_parameter") and info.get("init_value") is not None:
                    if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
                        from src.type_mapping import _array_shape_is_compile_time as _shape_ct3
                        local_type = CppArrayType(
                            element_type=cpp_type.element_type,
                            extents=list(cpp_type.extents),
                            lower_bounds=list(cpp_type.lower_bounds),
                            is_c_array=not _shape_ct3(cpp_type),
                            is_assumed_size=cpp_type.is_assumed_size,
                            is_assumed_shape=cpp_type.is_assumed_shape,
                            is_assumed_rank=cpp_type.is_assumed_rank,
                            view_base=cpp_type.view_base)
                        if ("__param_arr__", name) in seen:
                            continue
                        seen.add(("__param_arr__", name))
                        # A USE-imported PARAMETER array whose initializer
                        # names other named constants of the SAME module:
                        # every one of them is a compile-time value, so the
                        # elements are folded rather than referencing a live
                        # object (Fortran has no such reference — a named
                        # constant carries no storage).
                        global_vars.append(CppGlobalVar(
                            name=name, module_name="", type=local_type,
                            is_extern=False, is_static=True,
                            init=info["init_value"]))
                    continue
                if is_void_cpp_type(cpp_type):
                    continue
                if (module, name) in seen:
                    continue
                seen.add((module, name))
                global_vars.append(CppGlobalVar(
                    name=name, module_name=module,
                    type=self._external_module_var_type(ctx, module, name,
                                                        cpp_type),
                    is_extern=True, init=None))
            for child in getattr(hu, 'contains', []):
                _collect_unit(child)

        for hu in units:
            _collect_unit(hu)
        return global_vars

    def _external_module_var_type(self, ctx: PassContext, module: str,
                                  name: str, cpp_type: CppType) -> CppType:
        """Declared type of a USE-imported module variable, as its owner binds it.

        A COMMON or EQUIVALENCE member of the DEFINING module is not an
        independent object there: the module exports the NAME as a reference
        into the block/component storage (see
        ``src/lowering/equiv_hir.emit_module_storage_aliases``).  The using
        translation unit must declare the same entity or it would read the
        reference's own bytes as the variable's value.  Both facts are read
        from their own authorities — ``is_common``/``common_name`` from the
        per-unit scoped symbol table, EQUIVALENCE membership from
        ``ctx.equiv_groups`` — for the module that DECLARES the name.
        """
        from src.hir.nodes import HirUnitKind as _HUK
        from src.cpp_ir.cpp_types import CppReferenceType as _Ref
        owner = (module or "").lower()
        if not owner:
            return cpp_type
        for hu in (ctx.hir_units or ()):
            if getattr(hu, 'kind', None) != _HUK.MODULE \
                    or (hu.name or "").lower() != owner:
                continue
            gs = ctx.global_symbols
            sym = gs.lookup_in_unit(owner, name.lower(), hu.file_id or "") \
                if gs is not None else None
            if sym is not None and getattr(sym, "is_common", False):
                return _Ref(pointee_type=cpp_type)
            for group in self._equiv_groups_for(
                    ctx, hu.file_id, hu.name or ""):
                for member in group:
                    if isinstance(member, dict) \
                            and (member.get("name") or "").lower() \
                            == name.lower():
                        return _Ref(pointee_type=cpp_type)
            return cpp_type
        return cpp_type

    def _build_file_storage(self, ctx: PassContext, units: List[Any],
                            source_path: str,
                            file_level_static_vars: List[CppGlobalVar],
                            local_commons_all: List[CppCommonBlock],
                            common_refs: List[CppCommonBlock]
                            ) -> List[CppGlobalVar]:
        """Build the file-scope storage declarations for one source file.

        Single authority for a file's non-function storage: PARAMETER
        constants, USE-imported extern decls, module globals, and COMMON refs.
        Called on both the function-bearing and the declaration-only path so a
        pure-data MODULE (no CONTAINS) still emits its variable definitions.
        """
        # ── PARAMETER constants → file-scope globals ──
        global_vars = self._build_param_globals(ctx, source_path)

        # ── USE-imported variables of external modules → extern decls ──
        global_vars.extend(self._build_external_module_var_globals(
            ctx, units, source_path))

        # Module globals + ENTRY shared statics (PARAMETERs emitted locally)
        global_vars.extend(file_level_static_vars)

        # COMMON block refs
        for cb in local_commons_all:
            common_refs.append(cb)
        # ── One constraint, enforced once ──
        # A file-scope object's initializer and shape are evaluated OUTSIDE
        # any unit, so neither may NAME a unit-scoped PARAMETER — and Fortran
        # does not name one either: a named constant is a compile-time value,
        # so `PARAMETER(P=2.5); DATA R /P/`, `PARAMETER(N=6); COMMON /C/ A(N)`
        # and `REAL B(MAX_COEFFS-1)` all fold to the constant's VALUE, exactly
        # as gfortran folds them.  Every file-scope declaration passes through
        # here, so folding at this single point covers init, array extents and
        # COMMON member shapes alike — rather than one hand-placed fold per
        # producer, where the next producer added is the next leak.
        _pv_all = self._all_param_values_cached(ctx)
        if _pv_all:
            for _gv in global_vars:
                _gv.type = _fold_param_type_extents(_gv.type, _pv_all)
                if _gv.init:
                    _gv.init = _fold_param_refs(_gv.init, _pv_all)
        return global_vars

    def _build_translation_unit(self, source_path: str, base: str,
                                includes: List[str], cpp_includes: List[str],
                                extern_blocks: List[CppExternBlock],
                                global_vars: List[CppGlobalVar],
                                common_refs: List[CppCommonBlock],
                                forward_decls: List[str],
                                struct_defs: List[Any],
                                file_constructors: List[CppFunction],
                                errors: List[Tuple[str, str]]
                                ) -> CppTranslationUnit:
        """Build and validate the CppTranslationUnit for one source file."""
        from src.cpp_ir.validation import validate_translation_unit
        # BLOCK DATA units are not callable — their DATA initialization is
        # emitted as a constructor in THIS file's .cpp (per source file).
        tu = CppTranslationUnit(
            source_path=source_path, header_name=f"{base}.h",
            includes=includes, cpp_includes=cpp_includes,
            extern_c_blocks=extern_blocks,
            global_vars=global_vars, common_blocks=common_refs,
            forward_decls=forward_decls, struct_defs=struct_defs,
            constructor_functions=file_constructors,
        )
        # ── Validate IR (2.11: errors are fatal, not warnings) ──
        v_diags = validate_translation_unit(tu)
        if v_diags:
            for d in v_diags:
                self._dc.emit(d)
                errors.append((source_path, f"IR validation {d.code}: {d.message}"))
        return tu

    def _lower_one_file(self, ctx: PassContext, source_path: str,
                        units: List[Any],
                        errors: List[Tuple[str, str]]) -> CppTranslationUnit:
        """Lower all units of one source file into a validated CppTranslationUnit."""
        base = os.path.splitext(os.path.basename(source_path))[0]
        file_id = self._file_id_for_source(ctx, source_path)

        extern_blocks = []
        common_refs: List[CppCommonBlock] = []
        includes = []  # header includes are structural (hardcoded in emitter)
        (cpp_includes, forward_decls, file_common_blocks, local_commons_all,
         struct_defs) = self._init_file_lowering_state(ctx, file_id)
        file_level_static_vars: List[CppGlobalVar] = []

        extern_blocks = self._lower_file_units(
            ctx, units, file_id, source_path, file_common_blocks,
            file_level_static_vars, errors)

        file_constructors = (ctx.blockdata_constructors or {}).get(
            os.path.normpath(source_path), [])

        # ── File-scope storage ──
        # Built whether or not the file lowers to callable functions: a
        # pure-data MODULE (no CONTAINS) contributes its module variables and
        # PARAMETER constants here, and those definitions must reach the .cpp
        # even when ``extern_blocks`` is empty.
        global_vars = self._build_file_storage(
            ctx, units, source_path, file_level_static_vars,
            local_commons_all, common_refs)

        # Derived-type structs referenced by this file's header-scope
        # declarations — its globals AND the struct bodies this header
        # defines — but defined in another CONVERTED file: include that
        # file's header so ``extern output_targets F2C_ABI_MODULE(...)`` and
        # ``struct tb { ta inner; };`` can both name the type.
        includes = self._header_struct_includes(ctx, file_id, global_vars,
                                                struct_defs)

        if not extern_blocks and not file_constructors:
            # A legal compilation unit may contain only declarations that
            # lower to no callable functions: an empty INTERFACE block, an
            # empty USE_IFs module, a pure-data MODULE, etc.  It still needs a
            # C++ translation unit (now carrying its file-scope storage) so
            # full-project conversion can replace the Fortran object.
            return self._build_translation_unit(
                source_path, base, includes, cpp_includes, extern_blocks,
                global_vars, common_refs, forward_decls, struct_defs,
                file_constructors, errors)

        # Build forward declarations from all generated functions
        seen_fwd, seen_fwd_names = self._collect_generated_fwd_decls(
            extern_blocks, forward_decls)
        # Pre-computed external/cross-file forward decls (from ForwardDeclPass)
        #
        # ``cpp_includes`` — NOT ``includes`` — is the list that carries the
        # ``#include`` directives this guard must search.  ``includes`` is
        # seeded empty and then holds only STRUCT includes
        # (``_header_struct_includes``); the real list is built in
        # ``_init_file_lowering_state`` from ``ctx.file_includes`` and is what
        # the translation unit actually emits.  Passing the wrong one made
        # ``included_headers`` empty at every call site, so the guard's
        # "the callee's own header is already included, its typed declaration
        # is authoritative" branch could never fire — and a converted callee's
        # header (``TESTING/LIN/chkxer.h``) plus the caller's fallback
        # declaration (``zblat3.h``) both landed in one translation unit with
        # the SAME trailing hidden-length default argument:
        #
        #     zblat3.h:21: error: default argument given for parameter 6 of
        #       'chkxer_(void*, ..., f2c_i4)' [-fpermissive]
        #     TESTING/LIN/chkxer.h:9: note: previous declaration
        self._merge_external_fwd_decls(ctx, source_path, forward_decls,
                                       seen_fwd, seen_fwd_names, cpp_includes)

        return self._build_translation_unit(
            source_path, base, includes, cpp_includes, extern_blocks, global_vars,
            common_refs, forward_decls, struct_defs, file_constructors, errors)

    def _lower_hir_units(self, ctx: PassContext, input_data: dict
                         ) -> tuple:  # (List[CppTranslationUnit], errors)
        """Lower HIR units directly to CppIR, bypassing the transformer."""
        cpp_units: List[CppTranslationUnit] = []
        errors: List[Tuple[str, str]] = []

        # ── Phase 1: Survey — collect names, call targets, group by file ──
        h_units = ctx.hir_units
        self._survey_units(ctx, h_units)
        # A SAVE local whose cpp_name collides with a same-file file-scope
        # PARAMETER definition must be disambiguated BEFORE any body is
        # lowered — declarations and references read cpp_name, so the rename
        # propagates everywhere consistently (gap_param_save_static_same_file).
        self._resolve_save_param_collisions(ctx, h_units)
        file_units = self._group_units_by_file(h_units)

        # ── Phase 2: Lower each file → CppTranslationUnit ──
        for source_path, units in file_units.items():
            tu = self._lower_one_file(ctx, source_path, units, errors)
            if tu:
                cpp_units.append(tu)

        return cpp_units, errors

    def _lower_module_body(self, hu: Any, ctx: PassContext,
                           file_static_vars: List[CppGlobalVar],
                           common_blocks: List[CppCommonBlock]
                           ) -> List[CppFunction]:
        """Lower a MODULE unit: emit module-level globals, recurse into CONTAINS."""
        from src.lowering.expr_hir import (
            mangle_external_module_extents as _mangle_external_module_extents,
        )
        name = hu.name.lower() if hu.name else "unnamed"
        mod_funcs: List[CppFunction] = []
        declared: Dict[str, CppType] = {}

        module_vars = ctx.module_vars or {}
        mv_list = module_vars.get(name, [])
        module_global_names = set()
        # The file-scope PARAMETER definitions this module must NOT re-emit:
        # only THIS file's own PARAMETER constants get a file-scope static
        # definition (``_build_param_globals`` filters by declaring file and
        # by presence of an initializer, and names them by the resolved
        # cpp_name).  A module variable that merely shares a case-insensitive
        # name with a DIFFERENT file's PARAMETER is an independent Fortran
        # entity and must still be defined here — the project-wide name set
        # cannot discriminate the two (gap_module_var_param_shadow; the same
        # lesson as param_global_is_bare_array / gap_param_global_name_shadow).
        param_global_names = {
            (_e[4] if _e[4] else _e[0]).lower()
            for _e in self._params_by_file(ctx).get(
                os.path.normpath(hu.source_file or ""), ())
            # Only a MODULE constant is emitted at file scope, so only those
            # can shadow a same-named module variable — and only one that
            # ``_build_param_globals`` actually DEFINES: an entry the constant
            # fold could not state (no value) gets no definition, so it
            # shadows nothing and suppressing the module variable would leave
            # neither of them declared.
            if _e[2] and (len(_e) < 7 or _e[6])
        }
        # Per-name PRIVATE/PUBLIC visibility — the single semantic authority
        # (ModuleUsePass) also used to filter USE imports.  A PRIVATE module
        # variable is inaccessible to USE association (F2018 8.4.1.2), so it
        # must never surface in the module header as an extern declaration:
        # a using unit's -fno-automatic local of the same name is hoisted to
        # file-scope static and collides with the leaked extern
        # (gap_module_private_extern_static).  File-scope ``static`` (internal
        # linkage) is the C++ counterpart of module PRIVATE — the definition
        # stays in the module's own .cpp, invisible to every other TU.
        visibility = (ctx.module_visibility or {}).get(name, {})

        # Establish the module's per-unit lowering context.  Module bodies
        # are handled outside _enter_unit_context (no executable body), but
        # the module-global DATA lowering still renders values through
        # lower_expr (KIND suffixes, REAL width, CHAR escapes), which reads
        # the per-unit context — without this the stale context of the
        # previously lowered unit would leak in.  A module is no unit's
        # child, so its host-association parent name is empty.
        self._init_unit_context(hu, ctx, hu.file_id)
        self._current_parent_unit_name = ''

        data_inits = self._collect_module_data_inits(hu, mv_list)
        # This module's own PARAMETER declarations, by name — the shared HIR
        # authority (``src/hir/params``) the pre-lowering gate and the
        # unit-scope declaration path read too, so "which declaration produced
        # this module constant" is one traversal everywhere.  Read once per
        # module, not per constant; a module constant the constant fold cannot
        # state takes its initializer from here (``_module_param_init_text``).
        from src.hir.params import collect_unit_param_decls
        module_param_decls = collect_unit_param_decls([hu]).get(name, {})
        # Named constants visible to this module's variable initializers
        # (file-scope PARAMETERs of this file + USE-imported module
        # PARAMETERs) — feeds the same constant-expression fold PARAMETER
        # declarations receive, so ``REAL(8) :: WTMASS = ONE`` with ONE a
        # USE-imported PARAMETER lowers to ``= 1.0`` instead of ``= {}``.
        module_param_values = self._build_module_init_param_values(hu)
        # This module's USE-rename aliases (``local -> declared``): an alias is
        # never a symbol, so a module-variable initializer spelled with one
        # (``integer, save :: g = json_ck``) folds to nothing without it.  Same
        # authority ``ParamCollectPass`` reads for the module's PARAMETER
        # declarations — the fold is the one constant-expression renderer, so
        # both consumers must hand it the same alias table
        # (gap_use_rename_alias_in_contained_subroutine).
        module_renames = (ctx.module_rename_map or {}).get(
            (hu.file_id, (hu.name or "").lower()), {})
        # The derived-type components the same fold binds a structure
        # constructor's actuals against (``TYPE(t) :: V = t(1, 2)`` is a
        # constant expression like any other).  Resolved once per module
        # rather than per initializer.
        module_struct_types = _struct_type_map(ctx.struct_defs)

        # A PUBLIC module variable is the module's ABI surface: any unit that
        # USE-associates it — a converted C++ TU (via external_module_use) or
        # a still-native Fortran TU (which resolves the module's .mod and
        # links the Fortran-mangled symbol) — references the Fortran-mangled
        # symbol ``F2C_ABI_MODULE(mod, var)``.  The converting tool cannot
        # know the future Fortran consumers, so the visibility itself, not the
        # observed C++ use set, is the authority: PUBLIC variables are defined
        # under the mangled symbol, PRIVATE ones stay file-scope static with a
        # bare C++ identifier (invisible to USE association, F2018 8.4.1.2).
        # The same set feeds CONTAINS-child reference lowering, so definitions
        # and references always agree on one symbol.  A module PARAMETER is
        # excluded: it is a compile-time constant (no link symbol — Fortran
        # emits none), lifted to a file-scope static bare identifier by
        # ``_build_param_globals``, so its host-association references keep
        # the bare name (same authority as ModuleUsePass's same-TU USE path,
        # which never records PARAMETERs).  Mangling it would reference a
        # symbol that no definition creates (module_use_only: CONTAINS child
        # reading own-module PARAMETERs).
        own_module_vars = {
            mv_info["name"]: name
            for mv_info in mv_list
            if visibility.get(mv_info["name"], "public") != "private"
            and not mv_info.get("is_parameter")
        }
        # A module variable's INITIALIZER may name another variable of the
        # same module: a POINTER's default association (``integer, pointer ::
        # p => t``) names its target, and F2018 8.5.10 makes that the one
        # initializer a module variable may write as a non-constant.  The
        # reference must render the symbol the DEFINITION uses, so the map is
        # in place before the initializers below are rendered — the same
        # map the CONTAINS children read (which is why it is restored to the
        # caller's value at the end of this unit).
        saved_own_vars = getattr(self, '_own_module_vars', {})
        self._own_module_vars = own_module_vars

        # ── Storage-associated module names: COMMON / EQUIVALENCE ──
        # A COMMON or EQUIVALENCE statement at MODULE scope declares these
        # names over storage the module does not own as independent objects:
        # the bytes belong to the COMMON block, or to the equivalence
        # component's shared sequence.  Emitting each name as its own
        # ``F2C_ABI_MODULE(mod, name)`` object makes them INDEPENDENT, so
        # every write through one is invisible to the others
        # (gap_dg_module_equivalence_2, gap_dg_module_blank_common,
        # gap_dg_module_commons_3).  The storage authority is shared with the
        # procedure-local path (src/lowering/equiv_hir.py): one block object /
        # one component object, and each name exported as a reference bound
        # into it — the export stays the name, so USE association and the
        # cross-TU extern declarations keep working.
        module_equiv_groups = self._equiv_groups_for(
            ctx, hu.file_id, hu.name or "")
        resolved_globals: Dict[str, Dict[str, Any]] = {}
        for mv_info in mv_list:
            vname = mv_info["name"]
            if vname in resolved_globals or vname in param_global_names \
                    or mv_info.get("is_parameter"):
                continue
            _mtype = _mangle_external_module_extents(
                mv_info["cpp_type"], ctx.external_module_use,
                hu.file_id, name, symbols=ctx.global_symbols,
                lower_ctx=self._build_lower_ctx())
            resolved_globals[vname] = {
                "cpp_type": _mtype,
                # The rendered initializer, through the SAME text transform the
                # global emission applies below (Fortran literal spelling →
                # C++ literal spelling), so the storage object and the
                # reference views can never disagree about it.
                "init": self._module_init_text(
                    mv_info, _mtype, data_inits, vname,
                    module_param_values, module_struct_types, module_renames),
                "private": visibility.get(vname, "public") == "private",
            }
        module_common_info = self._module_common_info(
            ctx, hu, common_blocks, resolved_globals)
        from src.lowering.equiv_hir import (
            emit_module_storage_aliases as _emit_module_storage_aliases)
        _storage_globals, _storage_names = _emit_module_storage_aliases(
            name,
            {n: r["cpp_type"] for n, r in resolved_globals.items()},
            {n: r["init"] for n, r in resolved_globals.items()},
            {n for n, r in resolved_globals.items() if r["private"]},
            module_equiv_groups, module_common_info,
            symtab=ctx.global_symbols, int_width=ctx.int_width)
        file_static_vars.extend(_storage_globals)

        # Second pass: emit globals with DATA inits
        for mv_info in mv_list:
            vname = mv_info["name"]
            if vname in module_global_names:
                continue
            module_global_names.add(vname)
            if vname in param_global_names:
                declared[vname] = mv_info["cpp_type"]
                continue
            _resolved = resolved_globals.get(vname)
            if _resolved is not None:
                cpp_type = _resolved["cpp_type"]
                init_str = _resolved["init"]
            else:
                cpp_type = mv_info["cpp_type"]
                # A module-global array's explicit-shape extent may reference a
                # USE-imported named constant (``CCELDT(0:MELDTS-1)`` with MELDTS
                # a PARAMETER of another module) — inline the constant exactly
                # like the dummy/automatic-array paths do, otherwise the bare
                # identifier is never declared in this TU and the generated
                # header/footer reference fails to link (SUBCASE_PROC →
                # MODEL_STUF.cceldt uses SCONTR's meldts=16).
                cpp_type = _mangle_external_module_extents(
                    cpp_type, ctx.external_module_use, hu.file_id, name,
                    symbols=ctx.global_symbols,
                    lower_ctx=self._build_lower_ctx())
                init_str = self._module_init_text(
                    mv_info, cpp_type, data_inits, vname,
                    module_param_values, module_struct_types, module_renames)
            is_private = visibility.get(vname, "public") == "private"
            if vname in _storage_names:
                # Emitted above as the component's storage object or as a
                # reference view of it — never also as an independent object.
                declared[vname] = cpp_type
                continue
            # PUBLIC → Fortran-mangled symbol; PRIVATE → bare file-scope
            # static identifier (module-internal linkage).
            mangled = "" if is_private else name
            if init_str:
                file_static_vars.append(CppGlobalVar(
                    name=vname, type=cpp_type, is_static=is_private,
                    module_name=mangled, init=init_str))
            else:
                # The constant fold could not state this initializer.  A module
                # PARAMETER is still the module's named constant, and its
                # DECLARATION is its value (F2018 19.3.1), so it is emitted as
                # an initialized OBJECT carrying the declaration's own constant
                # expression — the same form the unit-scope declaration path
                # gives such a constant (``_param_init_expr_from_decl``; the one
                # "the fold could not state it, so lower the expression"
                # authority, so the two scopes cannot disagree).  A named
                # constant has no link symbol and is not part of the module's
                # ABI surface, so it keeps internal linkage; the ``{0}``
                # fallback would be a silently WRONG value (0) — and would
                # contradict the value every USE-imported reference inlines
                # (gap_module_param_unfoldable_initializer).
                _ptext = self._module_param_init_text(
                    module_param_decls, vname, ctx) \
                    if mv_info.get("is_parameter") else None
                if _ptext is not None:
                    file_static_vars.append(CppGlobalVar(
                        name=vname, type=cpp_type, is_static=True,
                        module_name="", init=_ptext))
                else:
                    file_static_vars.append(CppGlobalVar(
                        name=vname, type=cpp_type, is_static=is_private,
                        module_name=mangled, init="{0}"))
            declared[vname] = cpp_type

        # CONTAINS children see the module's own variables through host
        # association; those defined under the mangled symbol must be
        # referenced under the same symbol in the child bodies (expression
        # lowering consults ``_own_module_vars``), so definition and reference
        # never diverge (a bare identifier would be undeclared in the TU).
        saved_parent_name = getattr(self, '_current_parent_unit_name', '')
        try:
            for child_hu in hu.contains:
                self._current_parent_unit_name = name
                # CONTAINS children hoist their SAVE/-fno-automatic locals
                # into the SAME file-scope storage list as every other unit
                # of this file — a throwaway list would drop the hoisted
                # definitions while _strip_save_assignments already removed
                # the body declarations, leaving the names undeclared
                # (gap_module_contains_scalar_local_fno).
                #
                # The child is lowered with its OWN file_id (never a
                # hardcoded ""): every file-keyed lookup the child performs —
                # USE-imported module variables (external_module_use keyed by
                # (file_id, unit)), implicit types, per-file flags, EQUIVALENCE
                # groups — resolves against the child's authoritative file,
                # exactly like a top-level unit.  A "" file_id silently
                # disables those lookups, so a module-scope USE-ONLY variable
                # the child references via host association degrades to a bare
                # identifier that is never declared in the generated TU
                # (gap_module_use_var_bare_ref).
                #
                # COMMON blocks travel the same per-file path: the file's own
                # CppCommonBlock list (``ctx.file_common_blocks``, produced by
                # CommonLoweringPass) is passed down like _lower_file_unit
                # does for top-level units.  Without it a CONTAINS child's
                # COMMON members are lowered as plain locals, so an array
                # member (``COMMON /B/ IPARAM(20)``) emits a scalar and array
                # references fail to compile (gap_module_common_array_member).
                #
                # The child's OWN EQUIVALENCE groups travel the same way.  A
                # CONTAINS child is a procedure in its own right, and its
                # ``equivalence`` is its declaration (F2018 19.5.4) — the
                # module's groups are not inherited.  EquivAnalyzerPass keys
                # them by the child's identity, so they are looked up here
                # (the child is not the current unit yet) instead of being
                # passed as an empty list, which left every member of the
                # group independent storage (gap_dg_module_equivalence_5).
                child_funcs = self._lower_hir_unit_full(
                    child_hu, ctx,
                    self._equiv_groups_for(
                        ctx, child_hu.file_id, child_hu.name or ""),
                    list(common_blocks), file_static_vars,
                    child_hu.file_id, "")
                for cf in child_funcs:
                    # BIND(C) children keep a bare C symbol — no module prefix.
                    # The scope the symbol is mangled with is the one that
                    # DECLARED the procedure: a separate module procedure a
                    # SUBMODULE implements under an ancestor's interface is
                    # emitted under that ancestor's name (the same owner
                    # ``module_proc_map`` records, so definition and reference
                    # cannot disagree).
                    if not cf.module_name and not cf.is_bind_c:
                        cf.module_name = (child_hu.module_scope or name)
                mod_funcs.extend(child_funcs)
        finally:
            self._own_module_vars = saved_own_vars
            self._current_parent_unit_name = saved_parent_name
        if mod_funcs:
            mod_funcs[0].comment = f"namespace {name}:"
            mod_funcs[-1].comment = f"end namespace {name}"
        return mod_funcs

    def _collect_module_data_inits(self, hu: Any,
                                   mv_list: List[Dict[str, Any]]
                                   ) -> Dict[str, Any]:
        """Collect DATA initial values from a module body.

        Scalar pairs keep their original Fortran value string.  Whole-array
        pairs (``pair.array_values``) reuse the array-DATA collector so the
        full value list lands in a ``{flat position: rendered value}`` map —
        the same per-position format the SAVE/EQUIV array paths produce,
        later expanded by ``build_array_static_init_list`` (the shared
        CppIR authority).  Pairs that cannot be expressed as a compile-time
        static initializer fall back to the original scalar behavior.
        """
        from src.hir.nodes import HirDataStmt
        # A name maps either to a rendered scalar value (str) or to a
        # ``{flat position: rendered value}`` map collected by the array-DATA
        # path — both forms are read back by ``_module_global_init_str``.
        data_inits: Dict[str, Any] = {}
        type_by_name = {str(mv.get("name", "")).lower(): mv.get("cpp_type")
                        for mv in mv_list}
        for stmt in hu.body:
            if isinstance(stmt, HirDataStmt):
                for pair in stmt.pairs:
                    target_low = pair.target.lower()
                    target_base = target_low.split('(')[0] \
                        if '(' in target_low else target_low
                    collected = None
                    if (pair.array_values or (pair.value is not None
                                              and '(' in target_low)):
                        # Whole-array / discrete-element DATA: collect
                        # position → value like the SAVE-array path.
                        cpp_type = type_by_name.get(target_base)
                        if isinstance(cpp_type, CppArrayType):
                            collected = self._collect_array_data_pair(
                                pair, target_base, cpp_type)
                    if collected is not None:
                        data_inits.setdefault(target_base, {}).update(
                            collected)
                    elif pair.value is not None \
                            and hasattr(pair.value, 'value'):
                        data_inits[target_base] = str(pair.value.value)
        return data_inits

    def _build_module_init_param_values(self, hu: Any) -> Dict[str, str]:
        """Named constants visible to a module's variable initializers.

        Returns ``{name_lower: rendered C++ literal}`` for every constant a
        module-variable initialization expression may reference: the
        PARAMETERs declared by THIS module (``ctx.param_globals`` carries the
        declaring file, unit and unit kind; a same-named PARAMETER declared by
        another module — of this file or another — is an independent entity,
        F2018 19.3.1, so only this module's own entries qualify) and the
        PARAMETERs this module imports via ``USE`` from other modules
        (``ctx.external_module_use``, which already carries the inlined
        literal for both external-module and converted-module imports).  Both
        are existing pass-produced authorities — no new collection is built.

        The rendered literal strings feed ``resolve_hir_param_expr`` (the
        shared constant-expression renderer), so the fold is the SAME fold a
        PARAMETER declaration's initializer receives — a module variable
        initializer like ``REAL(8) :: WTMASS = ONE`` (ONE imported via USE)
        lowers to ``= 1.0`` instead of the zero value
        (gap_module_var_param_init_use_const).
        """
        ctx = self._ctx
        values: Dict[str, str] = {}
        src_norm = os.path.normpath(getattr(hu, 'source_file', '') or '')
        unit_low = (getattr(hu, 'name', '') or "").lower()
        fid = getattr(hu, 'file_id', '') or ""
        gs = getattr(ctx, 'global_symbols', None)
        # Which ENTRY a spelling denotes is answered below by symbol IDENTITY,
        # never by the spelling: two modules of one file may both declare it
        # (F2018 19.3.1 — a named constant is program-unit scoped, and a
        # MODULE is a program unit).
        for _entry in (ctx.param_globals or []):
            pname, _ptype, pinit, psrc, pcpp_name = _entry[:5]
            if not pinit:
                continue
            if os.path.normpath(psrc or '') != src_norm:
                continue
            # Entries written before the declaring-unit field existed are
            # program-unit constants of an unknown unit.
            if len(_entry) <= 6:
                continue
            _decl_unit = _entry[5]
            if _decl_unit != unit_low:
                # A constant of ANOTHER unit: it belongs here only when this
                # module's scope resolves that spelling to the declaring
                # module's OWN symbol object — i.e. the USE association that
                # the reference would follow (F2018 11.2.2).  Where the two
                # modules both declare the name, this is what picks the one
                # the USE statement names.
                if gs is None:
                    continue
                _here = gs.lookup_in_unit(hu.name.lower(), pname, file_id=fid)
                _there = gs.lookup_in_key((fid, _decl_unit), pname)
                if _here is None or _here is not _there:
                    continue
            # Both spellings: the declaration name and the file-scope
            # definition name (they diverge when the PARAMETER was renamed
            # for a C++ collision).
            values.setdefault(pname.lower(), pinit)
            if pcpp_name:
                values.setdefault(pcpp_name.lower(), pinit)
        # Constants this module reaches from ANOTHER file (a converted module
        # of another TU, or a still-native one) fold through the shared
        # seeding helper — the same one ParamCollectPass uses — so the
        # module-variable path can never diverge from it.
        seed_param_values_from_imports(
            values, ctx.external_module_use, fid, unit_low)
        return values

    def _module_init_text(self, mv_info: Dict[str, Any], cpp_type: CppType,
                          data_inits: Dict[str, Any], vname: str,
                          param_values: Optional[Dict[str, str]] = None,
                          struct_types: Optional[Dict[str, list]] = None,
                          renames: Optional[Dict[str, str]] = None
                          ) -> Optional[str]:
        """A module global's initializer, rendered ONCE for every consumer.

        ``_module_global_init_str`` states the value; the Fortran→C++ literal
        transform (``_param_init_text``) makes it compilable.  Both the plain
        module-global emission and the storage-association emitter (which may
        keep a member as the component's storage object) read this one
        spelling, so a member's initializer cannot differ depending on which
        representation it landed in.
        """
        init_str = self._module_global_init_str(
            mv_info.get("init_value"), data_inits, vname, cpp_type,
            param_values, struct_types, renames)
        if isinstance(init_str, str):
            return self._param_init_text(_fortran_to_cpp_string(init_str))
        return init_str

    def _module_global_init_str(self, init_val: Any,
                                data_inits: Dict[str, Any], vname: str,
                                cpp_type: Optional[CppType] = None,
                                param_values: Optional[Dict[str, str]] = None,
                                struct_types: Optional[Dict[str, list]] = None,
                                renames: Optional[Dict[str, str]] = None
                                ) -> Optional[str]:
        """Resolve a module global's init string (DATA or declaration value).

        The declaration initializer is a Fortran initialization expression
        (a compile-time constant, F2018 10.1.12), so a reference to a named
        constant — a file-scope PARAMETER of this file or one imported via
        ``USE`` — must fold to the constant's value, exactly like a PARAMETER
        declaration's initializer.  When *param_values* is supplied, any
        expression the literal/string/array paths cannot render directly is
        folded through the shared constant-expression authority
        (``resolve_hir_param_expr``) before falling back to the
        zero-initializer; *struct_types* is the derived-type component
        authority that same fold needs for a structure constructor
        (``TYPE(t) :: V = t(1, 2)``).
        """
        from src.hir.nodes import HirArrayConstructor, HirImpliedDo
        # A PROCEDURE pointer's null initialization is the null CODE ADDRESS
        # (C++ nullptr).  The data-pointer sentinel the NULL() intrinsic
        # otherwise lowers to is a different entity (a disassociated DATA
        # pointer with descriptor semantics) and does not convert to the
        # ``void*`` a code address is stored in.
        if init_val is not None and cpp_type is not None:
            from src.hir.type_identity import is_procedure_cpp_type
            from src.lowering.stmt_hir import _is_null_intrinsic_call
            if is_procedure_cpp_type(cpp_type) \
                    and _is_null_intrinsic_call(init_val):
                return "nullptr"
            # ``procedure(iface), pointer :: p => proc`` — a PROCEDURE
            # pointer's named default is the ADDRESS of that procedure, the
            # same one a component's default uses
            # (``abi.call_lowering.named_procedure_address``).  Rendering it
            # through the value path emitted ``= {}`` (a null code address),
            # so the call through ``p`` dereferenced nothing (measured:
            # gap_dg_pointer_init_10's module variable ``ptr => the_proc``).
            from src.hir.nodes import HirVariable as _HVpi, \
                proc_init_name as _piname
            if is_procedure_cpp_type(cpp_type) and isinstance(init_val, _HVpi):
                from src.abi.call_lowering import named_procedure_address
                from src.lowering.expr_hir import module_proc_owner as _mpo
                _owner = _mpo((_piname(init_val) or '').lower(),
                              self._build_lower_ctx())
                return named_procedure_address(
                    _piname(init_val) or init_val.name, _owner).render()
            # ``integer, pointer :: p => target`` — a DATA POINTER's
            # declaration initializer is a POINTER ASSOCIATION (F2018 R803 /
            # R805), not a value: the descriptor takes the TARGET'S ADDRESS.
            # That is the rule the local declaration path states
            # (``stmt_hir._decl_emit_var``'s ``_ptr_assoc``) and the one the
            # statement form states (``_lower_data_ptr_assign``); a module
            # variable is the same declaration one scope up, so it reads the
            # same rule.  Rendered as a VALUE it emitted the zero-initializer
            # ``= {}`` — a DISASSOCIATED descriptor (measured:
            # gap_dg_pointer_init_3's ``p1 => t1`` and
            # gap_dg_deferred_character_24's ``number => int_data``).
            #
            # A target that is ITSELF a pointer OBJECT shares its association
            # at run time, which no static initializer can state — that case
            # is left to the zero-initializer rather than guessed at.
            from src.cpp_ir.cpp_types import (CppTemplateType as _CTptr,
                                              KIND_SCALAR_PTR as _KSPptr)
            if isinstance(cpp_type, _CTptr) and cpp_type.kind == _KSPptr \
                    and not _is_null_intrinsic_call(init_val):
                from src.lowering.stmt_hir import (
                    _is_scalar_ptr_object_ref as _is_ptr_object_t)
                lctx = self._build_lower_ctx()
                if not _is_ptr_object_t(init_val, lctx):
                    _target_s = expr_to_str(init_val, lctx)
                    if _target_s is not None:
                        return f"&{_target_s}"
            # ``character(:), pointer :: s => target`` — the same
            # ASSOCIATION, on the CHARACTER descriptor: the (address,
            # length) pair of the target (F2018 7.4.4.2).  A module
            # variable's declaration is a static definition, so the
            # association is built by the runtime helper the local
            # declaration's ``bind_to`` states in statement form.
            from src.cpp_ir.cpp_types import CppStringType as _CStr
            from src.intrinsics import runtime_name as _rtn
            if isinstance(cpp_type, _CStr) and cpp_type.deferred \
                    and getattr(cpp_type, 'pointer_view', False) \
                    and not _is_null_intrinsic_call(init_val):
                lctx = self._build_lower_ctx()
                _target_s = expr_to_str(init_val, lctx)
                if _target_s is not None:
                    return f"{_rtn('CHAR_ASSOC')}({_target_s})"
        init_str = data_inits.get(vname)
        if init_str is not None:
            if isinstance(init_str, dict):
                # Whole-array DATA values: expand to a brace-enclosed
                # initializer list via the shared CppIR authority (the same
                # helper the SAVE/EQUIV array-DATA paths use), so holes
                # zero-init and CHARACTER elements value-init correctly.
                # ``cpp_type`` is Optional on this method (a caller may have no
                # resolved type for the global).  The shared CppIR authority
                # requires a real CppType — with none, no static list can be
                # rendered, so fall through to the zero-initializer rather
                # than passing None on (build_array_static_init_list is
                # outside this file).
                if cpp_type is None:
                    return None
                from src.cpp_ir.transform import build_array_static_init_list
                return build_array_static_init_list(cpp_type, init_str)
            return init_str
        if init_val is None:
            return None
        if hasattr(init_val, 'value'):
            # Render through the lowering authority (lower_expr) instead of
            # str(value): LOGICAL must become the C++ keyword ``false``
            # (Python str(False) yields ``False``) and REAL/DOUBLE literals
            # must have their Fortran KIND suffix stripped (``0.0_dp`` is
            # not a valid C++ literal) — gap_module_save_init_and_alloc.
            # A scalar init on an array declaration is broadcast to every
            # element by the shared CppIR authority (F2018: scalar init in an
            # array declaration initializes each element) —
            # gap_module_char_array_scalar_init.
            lctx = self._build_lower_ctx()
            rendered = expr_to_str(init_val, lctx)
            if rendered is not None:
                return _broadcast_scalar_array_init(cpp_type, rendered)
            return _broadcast_scalar_array_init(cpp_type, str(init_val.value))
        if isinstance(init_val, str):
            return init_val
        if isinstance(init_val, HirArrayConstructor):
            # A stated ``type-spec`` (F2018 R770) makes each ac-value the
            # SPEC's type, and that conversion is an explicit one.  Rendered
            # element-by-element below instead, the values kept their written
            # types and the container's brace list had to convert them —
            # which C++ REFUSES as narrowing ("narrowing conversion of
            # '2.5e+0' from 'double' to 'int'", gap_dg_pr69514_2).  The
            # conversion lives in the constructor's lowering
            # (``_apply_constructor_type_spec``), so delegate the whole
            # constructor to it rather than spelling a second one here.
            if is_numeric_fundamental_cpp_type(
                    getattr(init_val, 'type_spec', None)):
                from src.lowering.expr_hir import (
                    lower_as_initializer as _lai_ts)
                _e_ts = _lai_ts(init_val, self._build_lower_ctx())
                return _e_ts.render() if _e_ts is not None else None
            # Render every element through the lowering authority
            # (expr_to_str → lower_expr), never str(elem.value): a CHARACTER
            # literal's Fortran single quotes must become a C++ string
            # literal ("..."), not a C++ multi-char character literal —
            # {'ALPHA', ...} silently degrades to fstring(char) holding the
            # truncated last character (gap_char_array_init_single_quotes).
            # The scalar path above and the array-DATA path
            # (_collect_array_data_pair → build_array_static_init_list) both
            # render per-element values the same way; this is the last
            # non-authoritative bypass.
            lctx = self._build_lower_ctx()
            parts = []
            for elem in init_val.elements:
                if isinstance(elem, HirImpliedDo):
                    expanded = self._expand_const_implied_do(
                        elem, lctx, param_values)
                    if expanded is None:
                        return None
                    parts.extend(expanded)
                else:
                    rendered = expr_to_str(elem, lctx)
                    if rendered is None:
                        return None
                    parts.append(rendered)
            return '{' + ', '.join(parts) + '}'
        # Non-literal constant expression (a named-constant reference or
        # constant arithmetic on one), or a STRUCTURE CONSTRUCTOR
        # (``TYPE(t) :: V = t(1, 2)``, a constant expression like any other):
        # fold through the single constant-expression authority
        # (src/param_expr.py) — the same fold PARAMETER declarations and array
        # constructors already receive.  The fold answers ``None`` for anything
        # it cannot render, so no table state gates it: a module whose
        # initializer is a constructor needs the derived-type table and no
        # named constants at all.  A module variable initializer that still
        # cannot fold is not a valid Fortran initialization expression; the
        # zero-initializer fallback below stays as the historical loud failure.
        # The DECLARATION's type (`cpp_type`) travels with the fold: an array
        # initializer's ac-values are converted to the declared type (F2018
        # 7.8 ¶3 with 10.2.1.3), and the fold must state that conversion
        # instead of leaving REAL literals in an INTEGER array's brace list —
        # which C++ refuses to compile (a braced initializer list may not
        # narrow).  MYSTRAN's MODEL_STUF.cpp failed on exactly that.
        folded = resolve_hir_param_expr(init_val, param_values,
                                        target_cpp_type=cpp_type,
                                        struct_types=struct_types,
                                        renames=renames)
        if folded is not None:
            return folded
        return None

    def _expand_const_implied_do(self, ido: Any, lctx: LowerContext,
                                 param_values: Optional[Dict[str, str]] = None
                                 ) -> Optional[List[str]]:
        """Expand a compile-time-constant implied-DO into rendered values.

        Module-global initializers must be static in C++ (a module variable
        with an initializer is SAVE'd, so its storage is a static
        definition, not a per-call write), so ``(/('0', I=0,49)/)`` needs
        the full 50-element value list, exactly like an array-DATA
        initializer.  Elements are rendered through the lowering authority
        (expr_to_str) like every other module-global init value, so a
        CHARACTER body keeps its C++ string-literal form instead of the
        Fortran single-quoted spelling.  Returns the rendered per-element
        values, or None when any bound/step/body element cannot fold to a
        compile-time constant — such an initializer cannot be expressed as
        a compile-time static list and the caller falls back to the
        existing no-static-init path.

        The iteration (which values the DO walks, step sign included) is the
        shared rule in ``src/param_expr.implied_do_values`` — the same one the
        PARAMETER-array fold asks — so the two constant consumers cannot
        disagree about what an implied-DO denotes.  Only the ELEMENT TEXT is
        rendered here, and through the lowering authority (``expr_to_str``),
        because a module-global init value is a C++ expression while a
        PARAMETER initializer is not.

        The start/end/step may themselves be constant expressions over
        named constants (``(/0, I=0, N-1)/)`` with N a USE-imported module
        PARAMETER): they fold through the shared constant-expression
        authority (``resolve_hir_param_expr``) — the same fold the
        declaration-side initializer receives, so a cross-module
        kind-parameterized PARAMETER bound expands the same way a literal
        bound does (gap_array_zerobound_cross_mod_param).

        The body may reference the implied-DO loop variable itself
        (``(/I, I=1,10)/)``, possibly inside constant arithmetic
        (``(/2**I, I=0,15)/)``).  In the data context of a module-global
        initialization expression (F2018 10.1.12) that variable is a
        compile-time quantity that shadows any outer symbol of the same
        name — the module variable ``I`` in the constructor is NOT the
        symbol referenced at runtime.  Each iteration substitutes the
        current value for the loop-variable reference and folds the body
        through the shared constant-expression authority, so the static
        list carries the values Fortran computes at compile time
        (gap_implied_do_int_array_init).
        """
        from src.hir.nodes import HirLiteral
        from src.param_expr import implied_do_values

        _values = implied_do_values(ido, param_values)
        if _values is None:
            return None
        out = []
        for _i in _values:
            for b in ido.body:
                if isinstance(b, HirLiteral):
                    rendered = expr_to_str(b, lctx)
                else:
                    substituted = self._subst_do_var(b, ido.var, _i)
                    rendered = resolve_hir_param_expr(substituted, param_values)
                if rendered is None:
                    return None
                out.append(rendered)
        return out

    @staticmethod
    def _subst_do_var(expr: Any, var: str, value: int) -> Any:
        """Replace data-implied-DO loop-variable references with the value.

        In a data context (module-global initialization expression) the
        implied-DO loop variable shadows any outer symbol of the same name
        and is a compile-time quantity, so every reference to it inside the
        constructor body must be substituted by the current iteration value
        before the body can fold through the constant-expression authority.
        Handles the expression shapes that can appear in a constructor body
        (the loop variable, arithmetic on it, intrinsic calls, nested array
        constructors); any other node passes through unchanged — an
        unresolvable reference then makes the caller's fold return None,
        which is the loud fallback for a non-constant initializer.
        """
        from dataclasses import replace
        from src.hir.nodes import (HirVariable, HirLiteral, HirBinaryOp,
                                   HirUnaryOp, HirFunctionCall,
                                   HirArrayConstructor)
        low_var = var.lower()
        if isinstance(expr, HirVariable):
            if expr.name.lower() == low_var:
                return HirLiteral(value=value, lit_type="INTEGER")
            return expr
        if isinstance(expr, HirBinaryOp):
            return replace(expr,
                           left=LowerToCppIRPass._subst_do_var(
                               expr.left, var, value),
                           right=LowerToCppIRPass._subst_do_var(
                               expr.right, var, value))
        if isinstance(expr, HirUnaryOp):
            return replace(expr,
                           operand=LowerToCppIRPass._subst_do_var(
                               expr.operand, var, value))
        if isinstance(expr, HirFunctionCall):
            return replace(expr, args=[
                replace(a, expr=LowerToCppIRPass._subst_do_var(
                    a.expr, var, value)) for a in expr.args])
        if isinstance(expr, HirArrayConstructor):
            return replace(expr, elements=[
                LowerToCppIRPass._subst_do_var(e, var, value)
                for e in expr.elements])
        return expr

    @staticmethod
    def _scan_goto_targets(stmts: List[Any], targets: Set[int],
                           assigned_targets: Optional[Dict[str, Set[int]]] = None) -> None:
        """Collect GOTO/ArithmeticIf/alt-return label targets from a statement list.

        Every container comes from the HIR authority.  The hand-written list
        that used to be here omitted ``default_body`` and ``elsewhere``, so a
        GOTO inside a CASE DEFAULT block or an ELSEWHERE branch contributed
        no target: the tail segment holding its label was then not pulled
        back into the main body, while the assigned-GOTO switch still emitted
        ``goto label_N`` — ``error: label 'label_N' used but not defined``
        (round-24 audit, F-6).

        ``assigned_targets`` closes an asymmetry with ``entry_hir``'s scanner:
        a bare ``GOTO var`` names no labels, so without the flow-analysis map
        of what was ever ASSIGNed to ``var`` its targets were absent here.
        ``_enter_unit_context`` populates ``self._unit_flow`` before the main
        body is prepared, so the caller passes ``self._unit_flow.assigned_targets``.
        """
        from src.hir.nodes import (HirGoto, HirArithmeticIf, HirCall,
                                   CONSTRUCT_BODY_ATTRS)
        for _s in stmts:
            if isinstance(_s, HirGoto):
                if _s.target_label:
                    targets.add(_s.target_label)
                if _s.computed_labels:
                    targets.update(_s.computed_labels)
                if _s.is_assigned and _s.label_variable and assigned_targets:
                    targets.update(assigned_targets.get(
                        _s.label_variable.lower(), set()))
            elif isinstance(_s, HirArithmeticIf):
                targets.update([_s.neg_label, _s.zero_label, _s.pos_label])
            elif isinstance(_s, HirCall) and _s.alt_return_labels:
                targets.update(_s.alt_return_labels)
            for _attr in CONSTRUCT_BODY_ATTRS:
                _block = getattr(_s, _attr, None)
                if isinstance(_block, list):
                    LowerToCppIRPass._scan_goto_targets(
                        _block, targets, assigned_targets)

    @staticmethod
    def _prepare_main_body(hu: Any,
                           assigned_targets: Optional[Dict[str, Set[int]]] = None,
                           ) -> List[Any]:
        """Trim the main body when ENTRY points exist.

        Entry-specific functions are created separately by lower_entry().
        This method excludes entry-only code from the main function body.
        When no entries exist, returns the full body unchanged.
        """
        from src.hir.nodes import (HirDeclaration, HirReturn)
        if not hu.entries:
            return list(hu.body)

        first_entry_idx = min(e.body_index for e in hu.entries)
        main_body = list(hu.body[:first_entry_idx])
        _has_stmts = any(not isinstance(_s, HirDeclaration) for _s in main_body)
        _ends_with_return = main_body and isinstance(main_body[-1], HirReturn)
        _extra_indices: set = set()
        _visited: set = set()

        if not _has_stmts:
            _extra_indices = set(range(first_entry_idx, len(hu.body)))
        elif not _ends_with_return:
            _extra_indices = set(range(first_entry_idx, len(hu.body)))
        else:
            _main_goto_targets: set = set()
            LowerToCppIRPass._scan_goto_targets(main_body, _main_goto_targets,
                                               assigned_targets)
            _changed = True
            while _changed:
                _changed = False
                for _i in range(first_entry_idx, len(hu.body)):
                    _lbl = getattr(hu.body[_i], 'label', 0)
                    if _lbl in _main_goto_targets and _lbl not in _visited:
                        _visited.add(_lbl)
                        for _j in range(_i, len(hu.body)):
                            _extra_indices.add(_j)
                            LowerToCppIRPass._scan_goto_targets(
                                [hu.body[_j]], _main_goto_targets, assigned_targets)
                            if isinstance(hu.body[_j], HirReturn):
                                break
                        _changed = True
        _extra = [hu.body[_i] for _i in sorted(_extra_indices)]
        return main_body + _extra

    def _hoist_equiv_save_storage(self, body: List[CppStatement],
                                  equiv_groups: List[list],
                                  equiv_var_names: Set[str], hu: Any,
                                  file_static_vars: List[CppGlobalVar],
                                  shared_var_names: Set[str],
                                  declared: Dict[str, CppType],
                                  ctx: PassContext
                                  ) -> Tuple[List[CppStatement], Set[str]]:
        """Hoist EQUIVALENCE buffers / SAVE'd primaries to file scope."""
        if not equiv_groups:
            return body, set()
        from src.lowering.equiv_hir import emit_equiv_aliases, \
            _common_anchored_names
        _, static_data_inited = emit_equiv_aliases(
            body, equiv_groups, declared,
            symtab=ctx.global_symbols, int_width=ctx.int_width,
            equiv_data_inits=ctx._equiv_data_inits,
            # The buffers are hoisted to FILE scope, so their names must be
            # unique within the file — and the unit is the owner that makes
            # them so (two procedures of one file may each declare an
            # EQUIVALENCE group over the same name).
            buffer_scope=getattr(hu, 'name', '') or "",
            struct_defaults=_build_struct_component_defaults(ctx))
        # Hoist the equivalence BUFFER to file scope when any member is SAVE'd
        # (e.g. DATA-initialized) or when the unit has ENTRY points.  In both
        # cases the buffer provides shared static storage; local arr aliases
        # point into it.  Individual SAVE'd members are NOT hoisted here (the
        # SAVE path handles them; equiv_var_names check prevents duplication).
        if not equiv_var_names:
            return body, static_data_inited
        _any_equiv_save = any(
            ctx.global_symbols.get(vn) is not None and
            getattr(ctx.global_symbols[vn], 'is_save', False)
            for vn in equiv_var_names
        )
        if not (_any_equiv_save or hu.entries):
            return body, static_data_inited
        _common_anchored = _common_anchored_names(
            equiv_groups, ctx.global_symbols)
        _save_primaries = self._save_equiv_primaries(
            equiv_groups, ctx.global_symbols, _common_anchored)
        return self._hoist_equiv_decls(
            body, file_static_vars, _save_primaries, shared_var_names,
            _param_values_for_unit(ctx, hu)), \
            static_data_inited

    @staticmethod
    def _save_equiv_primaries(equiv_groups: List[list], gs: Any,
                              common_anchored: Set[str]) -> Set[str]:
        """Collect EQUIVALENCE primaries that must persist (SAVE'd members).

        When ANY member of a group is SAVE'd, the whole shared storage
        sequence is SAVE'd in Fortran; the primary's declaration is the
        storage carrier, so it is hoisted to file scope.  COMMON-anchored
        names are excluded — their storage is already global via F2C_COMMON
        bindings, and hoisting such an alias would reference the COMMON
        binding (a function-local F2C_COMMON) from file scope (compile error).
        """
        _save_primaries: set = set()
        for _group in equiv_groups:
            if len(_group) < 2:
                continue
            _gp = _group[0].get("name", "").lower() \
                if isinstance(_group[0], dict) else ""
            if not _gp or _gp in _save_primaries:
                continue
            _gs_p = gs.get(_gp) if _gp else None
            if _gp in common_anchored:
                continue
            if _gs_p and getattr(_gs_p, 'is_common', False):
                continue
            for _gm in _group:
                _mn = _gm.get("name", "").lower() if isinstance(_gm, dict) else ""
                _gsm = gs.get(_mn) if _mn else None
                if _gsm and getattr(_gsm, 'is_save', False):
                    _save_primaries.add(_gp)
                    # The body declares the cpp_name (e.g. 'j1_' when J1
                    # collides with a C library function); match both spellings.
                    _gps = gs.get(_gp) if _gp else None
                    if _gps and _gps.cpp_name:
                        _save_primaries.add(_gps.cpp_name)
                    break
        return _save_primaries

    @staticmethod
    def _hoist_equiv_decls(body: List[CppStatement],
                           file_static_vars: List[CppGlobalVar],
                           save_primaries: Set[str],
                           shared_var_names: Set[str],
                           param_values: Optional[Dict[str, str]] = None
                           ) -> List[CppStatement]:
        """Hoist EQUIVALENCE buffers / SAVE'd primaries to file scope.

        Two kinds of storage move to file scope:
          * ``_f2c_equiv_*`` buffers — shared storage for alias chains.
          * SAVE'd primaries — when a group's aliases stay inside the
            primary's own declaration, that declaration IS the storage
            carrier; with SAVE (explicit, DATA, or -fno-automatic) the
            Fortran storage persists across calls, so the C++ carrier must
            be a file-scope static too.
        """
        from src.lowering.equiv_hir import is_equiv_buffer_name
        _new_body: List[CppStatement] = []
        _hoisted_names: set = set()
        for _s in body:
            if isinstance(_s, CppVarDecl) and is_equiv_buffer_name(_s.name):
                _init_s = _s.init_expr.render() \
                    if _s.init_expr is not None else ""
                file_static_vars.append(CppGlobalVar(
                    name=_s.name, type=_s.type,
                    is_static=True, is_extern=False, init=_init_s,
                    alignas=_s.alignas,
                ))
                continue
            if isinstance(_s, CppVarDecl) \
                    and _s.name.lower() in save_primaries:
                # Already hoisted by the SAVE path (shared_var_names) — keep
                # the local decl; the SAVE path owns the storage.
                if _s.name.lower() in shared_var_names:
                    _new_body.append(_s)
                    continue
                # Reference aliases: drop them when a hoisted storage carrier
                # provides the name at file scope (the local alias would
                # shadow the static carrier).  Exception: bridge primaries of
                # EQUIVALENCE chains have no storage carrier of their own —
                # their storage lives on the chain's root primary, so the
                # reference alias is the ONLY binding and must stay in body.
                if isinstance(_s.type, CppReferenceType):
                    _has_carrier = any(
                        isinstance(_s2, CppVarDecl)
                        and _s2.name.lower() == _s.name.lower()
                        and not isinstance(_s2.type, CppReferenceType)
                        for _s2 in body)
                    if _has_carrier:
                        continue
                    _new_body.append(_s)
                    continue
                # View aliases (auto + f2c::arr pointer-view init) hold no
                # storage of their own — the shared buffer / anchor variable
                # owns the memory.  Their anchor expression may reference a
                # function-local name (e.g. `&iflag` on a buffer-redirect
                # reference alias), so hoisting them to file scope would
                # reference that local out of scope (compile error).  Keep
                # them in the body, like reference aliases: the view is
                # rebuilt each call, pointing at the (SAVE'd) static storage,
                # which is semantically identical.
                if _is_equiv_view_alias(_s):
                    _new_body.append(_s)
                    continue
                # Multiple declarations of the same name in body (parent +
                # shared-tail) — hoist once; keep the rest local.
                if _s.name.lower() in _hoisted_names:
                    _new_body.append(_s)
                    continue
                _hoisted_names.add(_s.name.lower())
                _init_s = _s.init_expr.render() \
                    if _s.init_expr is not None else ""
                # A hoisted initializer that names a PARAMETER must be folded
                # to the constant's VALUE.  The PARAMETER is a compile-time
                # constant now emitted inside its unit's body, so a file-scope
                # static referring to it by name would not compile — and
                # Fortran has no such reference either: `REAL R; PARAMETER
                # (P=2.5); DATA R /P/` initializes R with 2.5, not with a
                # live object (gfortran folds it exactly the same way).
                file_static_vars.append(CppGlobalVar(
                    name=_s.name, type=_s.type,
                    is_static=True, is_extern=False, init=_init_s,
                    alignas=_s.alignas,
                ))
                continue
            _new_body.append(_s)
        return _new_body

    def _lower_one_contained(self, child_hu: Any,
                             ctx: PassContext,
                             recursive: bool = False) -> Tuple[str, CppLambda]:
        """Lower a single CONTAINS subprogram into a lambda.

        ``recursive`` says the child belongs to a sibling call cycle, so it
        must be declared as a type-known callable rather than an ``auto``
        lambda (see ``_recursive_contains_names``); the caller owns that
        verdict and this method only carries it onto the emitted node.
        """
        # The child's FORTRAN name (scope keys, result variable, the sibling
        # call graph) and the C++ IDENTIFIER its lambda is declared under.
        # Nothing is reserved in Fortran outside a type-spec (F2018 6.3.2),
        # so ``function double(x)`` is legal and ``auto double = [&]...`` is
        # not C++ — the identifier goes through the one escape authority
        # (``AbiTarget.safe_ident``, AGENTS.md invariant 4).  The two are kept
        # apart deliberately: every scope lookup must still use the Fortran
        # name, and the call sites read the identifier from the ONE function
        # that owns both halves (``expr_hir.contained_ident``).
        c_name = child_hu.name.lower()
        c_ident = _safe_ident(c_name)
        from src.hir.nodes import HirUnitKind as _HirUnitKind
        is_child_func = child_hu.kind == _HirUnitKind.FUNCTION
        child_ret = child_hu.return_type if is_child_func else None

        self._enter_child_context(child_hu, ctx)

        # Pre-populate declared with child params (known as params).
        # Annotated ``Dict[str, CppType]`` (not the inferred
        # ``Dict[Any, CppFundamentalType]``): it is the ``declared`` map the
        # whole body lowering threads through, and ``_lower_hir_body``
        # *updates* it in place with the resolved types of new declarations.
        child_declared: Dict[str, CppType] = {
            hp.name.lower(): CppFundamentalType("void", 0)
            for hp in child_hu.params}

        # Lower child body.  ``ctx._equiv_data_inits`` is the per-unit DATA
        # collection the EQUIVALENCE storage path reads; a child is lowered
        # AFTER its host's ``_finalize_unit_body`` consumed the host's
        # values, so the child starts from its own empty map and the host's
        # entries are handed back afterwards (a sibling pair reusing a name
        # must not inherit each other's initializers).
        _saved_equiv_data_inits = ctx._equiv_data_inits
        ctx._equiv_data_inits = {}
        child_body = self._lower_hir_body(child_hu.body, child_hu, ctx,
                                          child_declared)
        _child_equiv_data_inits = ctx._equiv_data_inits
        ctx._equiv_data_inits = _saved_equiv_data_inits
        if not child_body:
            child_body = []
        # The child body is a full lowered subprogram body (emitted as a
        # lambda instead of a top-level function).  Apply the same recursive
        # CppVarDecl dedup the parent body gets in _finish_unit_body: Fortran
        # has no block scoping, so a counted DO-loop induction variable that
        # is also explicitly declared must bind to the single function-scoped
        # declaration — never emit a shadowing block-local (g++ rejects the
        # redeclaration).
        # The child's OWN implicitly-typed locals.  A CONTAINS child is a
        # procedure in its own right, and a name it references without
        # declaring is local to IT (F2018 19.5.4), so the host's declarations
        # do not cover it.  The top-level unit path emits these through
        # _add_unit_implicit_decls; without the same step here the child body
        # named a variable no declaration created (gap_dg_dependency_56).
        _child_implicit = (ctx.implicit_types or {}).get(
            (child_hu.file_id, c_name), {})
        if _child_implicit:
            child_body = self._add_unit_implicit_decls(
                child_hu, ctx, child_declared, child_body, _child_implicit,
                c_name, False, [])
        # ...and THEN the recursive dedup, in the order the parent body gets
        # it (`_finish_unit_body` dedups AFTER the implicit declarations are
        # prepended).  Deduplicating first left the parent's two halves in
        # opposite orders: an implicitly-typed name that its own DO loop
        # already declares then got a SECOND declaration from this step, and
        # the lambda body did not compile ("redeclaration of 'i'", measured:
        # gap_dg_char_result_17's contained ``chararray2string``).
        from src.cpp_ir.transform import dedup_cpp_var_decls
        child_body = dedup_cpp_var_decls(child_body)

        # Bind the child's OWN USE-imported cross-file module variables to
        # local aliases, exactly like the top-level unit path
        # (_lower_hir_unit_full → _bind_module_aliases).  Without this the
        # child's own-USE module arrays stay in raw F2C_ABI_MODULE(...)
        # mangled form inside the lambda scope; the implied-DO capture logic
        # then emits `[=, &name]` for a bare C array whose alias does not
        # exist in this scope → 'name' was not declared in this scope →
        # BUILD_FAIL (gap_internal_own_use_var_ido_write,
        # SHELL_ABD_MATRICES.cpp:265).  Imports the host already binds (same
        # (module, orig) via host association) are skipped — see
        # _bind_module_aliases (gap_host_child_shared_use_var).
        child_body = self._bind_module_aliases(
            child_hu, ctx, child_body,
            host_unit_name=self._current_parent_unit_name)

        # ── The child's OWN COMMON ──
        # A CONTAINS child is a procedure in its own right and may declare
        # its own COMMON (F2018 19.5.4 — the host's declarations do not
        # cover it).  Binding it here, through the SAME one builder the
        # top-level unit uses, keeps a child's ``common /b/ x`` pointing at
        # the shared block instead of a fresh local (measured:
        # gap_dg_aliasing_array_result_1, whose contained ``j`` read an
        # unbound local ``cc``).
        _child_common = getattr(self, '_current_common_blocks', []) or []
        if _child_common:
            _cc_names, _cc_excl = self._unit_common_exclusions(
                child_hu, ctx, False, False)
            if _cc_names:
                child_body, _cc_early = self._apply_unit_common(
                    child_hu, ctx, child_body, _child_common,
                    {p.name.lower() for p in child_hu.params if p.name},
                    _cc_names, _cc_excl)
                if _cc_early:
                    child_body = list(_cc_early) + child_body

        # The child's OWN PARAMETER constants, declared at the top of its
        # lambda body exactly as the top-level path declares them at the top
        # of its function body.  Without this the child's constants are never
        # emitted — they are scoped to the CHILD unit, so the host's own
        # declarations do not cover them, and a reference in the child body
        # (or, worse, in a CALL argument the host's scope renders) names a
        # symbol no declaration creates (MYSTRAN ELEM_TRANSFORM_LBG's
        # NROW in GET_KE_OFFSET).
        _child_params_decl = self._build_unit_param_decls(ctx, child_hu)
        # The declarations the lambda body already carries ahead of its own
        # statements.  A result object's width is computed from THIS list
        # (below), so the two insertions share one origin.
        _prologue_len = len(_child_params_decl)
        if _child_params_decl:
            child_body = list(_child_params_decl) + child_body

        # ── The child's AUTOMATIC-length CHARACTER result ──
        # ``CharLenResolutionPass`` marks a result whose length specifier is
        # not a compile-time constant with the assumed-length marker (-1) on
        # ``hu.return_type``, while it types the result SYMBOL as the
        # runtime-length object (``f2c::fstring_dyn``).  For a TOP-LEVEL unit
        # that marker selects the caller-buffer ABI
        # (``unit_hir.is_assumed_char_return``) — gfortran's convention, kept.
        # A CONTAINS child is a lambda called only from this translation unit,
        # and an internal function result cannot be assumed-length at all
        # (F2018 C418: ``*`` is allowed for dummies, named constants and
        # EXTERNAL function results, while "internal function results and
        # results of module procedures are not on this list, ergo, not
        # permitted" — gfortran resolve.cc).  The marker here can therefore
        # only mean "automatic length": a run-time value fixed once, at
        # procedure entry.  That object already has a form in this compiler —
        # the declaration lowerer's automatic-length local,
        # ``f2c::fstring_dyn v; v.resize(<len-expr>);`` — so the result takes
        # it, instead of rendering the marker itself (``f2c::fstring<-1>``,
        # which is not an instantiable type).
        child_auto_len: Optional[CppExpression] = None
        if (is_child_func and not self._current_array_result_var
                and isinstance(child_ret, CppStringType)
                and not child_ret.deferred and child_ret.length <= 0):
            # A function with no RESULT clause names its result after itself
            # (F2018 15.6.2.2) — the same rule ArrayResultPass and
            # ``_enter_child_context`` read to find the result symbol.
            _result_name = self._current_result_name or c_name
            _result_sym = ctx.global_symbols.get(_result_name)
            _auto_type = CppStringType(length=0, deferred=True,
                                       char_kind=char_kind_of(child_ret))
            # The gate is the declaration lowerer's own predicate for an
            # automatic-length local, so the two paths cannot disagree about
            # which objects have a run-time length.  It excludes a dummy, an
            # ALLOCATABLE and an F90 POINTER: a POINTER result is a different
            # object (the association, not a value, is what returns), and
            # typing it as an owning runtime-length string would answer
            # wrongly instead of failing to build.
            if _is_deferred_char_object(_auto_type, _result_sym):
                from src.passes.char_len import CharLenPass as _CharLenPass
                _spec = _CharLenPass._decl_len_spec(
                    child_hu, _result_name, ctx.global_symbols)
                # The specifier is lowered in the CHILD's context: it may
                # name the child's dummies (``LEN(string)+l1``), so the
                # C++ it renders belongs to the child's scope.  A nested
                # call in it (``LEN(double(string))``) materializes a
                # hidden-result buffer, which ``pending_char_ret`` hands to
                # this loop's enclosing body lowering — already finished
                # here — so the buffer would be referenced and never
                # declared.  The pending list is drained HERE instead and
                # emitted in the child's own prologue, which is the scope
                # its declaration and use both belong to.
                _lctx_len = self._build_lower_ctx()
                _len_expr = (lower_expr(_spec, _lctx_len)
                             if _spec is not None else None)
                _len_prelude: List[CppStatement] = []
                if _lctx_len.pending_char_ret:
                    from src.lowering.expr_hir import (
                        _char_ret_prelude as _crp)
                    _len_prelude = _crp(_lctx_len.pending_char_ret)
                    _lctx_len.pending_char_ret = []
                    _lctx_len.char_ret_call_memo.clear()
                # Degenerate fallback (the marker is set but no usable
                # specifier was retained): a zero length keeps the object
                # valid; it cannot be a silently wrong nonzero constant.
                child_auto_len = (_len_expr if _len_expr is not None
                                  else CppLiteral(value="0"))
                child_ret = _auto_type
        # A CHARACTER POINTER result with a runtime length
        # (``character(len=i), pointer :: f``): the association supplies the
        # ADDRESS and the declaration's own specifier supplies the LENGTH
        # (F2018 7.4.4.2 — only a DEFERRED type parameter follows the
        # target), so the result view's width is fixed here, at entry.
        child_ptr_len: Optional[CppExpression] = None
        child_ptr_len_prelude: List[CppStatement] = []
        if (is_child_func and isinstance(child_ret, CppStringType)
                and getattr(child_ret, 'pointer_view', False)
                and not child_ret.deferred):
            from src.passes.char_len import CharLenPass as _CLP2
            _rspec = _CLP2._decl_len_spec(
                child_hu, self._current_result_name or c_name,
                ctx.global_symbols)
            _lctx_p = self._build_lower_ctx()
            _plen = (lower_expr(_rspec, _lctx_p)
                     if _rspec is not None else None)
            if _lctx_p.pending_char_ret:
                from src.lowering.expr_hir import (
                    _char_ret_prelude as _crp2)
                child_ptr_len_prelude = _crp2(_lctx_p.pending_char_ret)
                _lctx_p.pending_char_ret = []
                _lctx_p.char_ret_call_memo.clear()
            child_ptr_len = _plen

        # Add return variable declaration for functions.  An ARRAY-valued
        # child result has no scalar ``_ret_`` slot at all: its result
        # variable is the body-local container the declaration emitted (see
        # the lambda-return block below), and the function statement's
        # type — which is what ``child_ret`` holds here — is the ELEMENT
        # type, not an instantiable object (measured: ``f2c::fstring<-1>
        # _ret_myfunc_;`` for ``character(len(ch)) :: chr(4)``, a
        # non-instantiable type).
        if (is_child_func and child_ret and not is_void_cpp_type(child_ret)
                and not self._current_array_result_var):
            ret_var = f"_ret_{c_name}_"
            # ``{0}`` is the zero-fill for a FUNDAMENTAL scalar only; a class
            # type (the ``scalar_ptr`` a POINTER result takes, a deferred
            # string) has several constructors a braced 0 could match, and the
            # top-level path declares its result variable with no initializer
            # at all.  Same rule here so the two result slots are spelled the
            # same way.
            from src.cpp_ir.cpp_types import CppFundamentalType as _CFT
            from src.cpp_ir.cpp_types import CppStringType as _CStr2
            # The CHARACTER pointer's (address, length) view is a class-like
            # object despite its string type: its default constructor is the
            # disassociated state, and a braced 0 matches no constructor, so
            # it takes the class spelling.
            _child_init = ("{0}" if isinstance(child_ret, _CFT)
                           or (isinstance(child_ret, _CStr2)
                               and not getattr(child_ret, 'pointer_view',
                                               False))
                           else None)
            # AFTER the child's own PARAMETER declarations, which the result
            # LENGTH SPECIFIER may name (``character(len=len(s)+l1+5)`` with
            # ``integer, parameter :: l1 = 30``): the resize() companion
            # below renders that specifier, so a result placed ahead of the
            # constants referenced them before they were declared
            # (measured: gap_dg_char_result_1's contained ``f3``).
            child_body.insert(_prologue_len, CppVarDecl(
                name=ret_var, type=child_ret, init=_child_init))
            if child_auto_len is not None:
                # The runtime-length result's width is fixed ONCE, at entry —
                # the same ``resize(<len-expr>)`` companion the declaration
                # lowerer emits for an automatic-length local, and it must
                # precede every use (a substr write pads/truncates to the
                # current length, so the length has to be set first).
                child_body.insert(_prologue_len + 1,
                                  CppExprStmt(expr_obj=CppMethodCall(
                                      target=CppVariableRef(name=ret_var),
                                      method="resize",
                                      args=[child_auto_len])))
                if _len_prelude:
                    child_body[_prologue_len + 1:_prologue_len + 1] =                         _len_prelude
            if child_ptr_len is not None:
                child_body.insert(_prologue_len + 1,
                                  CppExprStmt(expr_obj=CppMethodCall(
                                      target=CppVariableRef(name=ret_var),
                                      method="set_len",
                                      args=[child_ptr_len])))
                if child_ptr_len_prelude:
                    child_body[_prologue_len + 1:_prologue_len + 1] =                         child_ptr_len_prelude

        # -fno-automatic gives EVERY local object of a procedure static
        # storage, and a CONTAINS child is a procedure in its own right —
        # gfortran places a contained `REAL(8) :: TMP(3)` in .bss, exactly as
        # it does for a top-level unit's local.  The child lowers to a lambda,
        # so its declarations are plain function-locals unless marked here,
        # and each call constructs and destroys them (one heap allocation per
        # array per call).  Source: MYSTRAN's MITC4_COVARIANT_STRAIN_
        # DIRECT_INTERPOLATION, whose ADD_TERM_M / ADD_TERM_B declare
        # DUMDRS(3) / DUMA(3) / DUMB(3).
        #
        # The save mark is already set on the child's symbols
        # (save_param_pass recurses through HirUnit.contains, and folds
        # -fno-automatic into the same attribute there), so this only
        # applies it.  Both exclusions mirror the top-level rule exactly, and
        # for the same reasons: an AUTOMATIC array (non-constant extent) is
        # not SAVE'd by gfortran either, and a deferred-length CHARACTER
        # object needs the lbound normalisation the static path does not
        # emit.  Marking those static would deviate from the reference for a
        # gain gfortran itself does not take.
        #
        # NOT gated on -fno-automatic: `is_save` is the authority, and it is
        # already true for a child local the source SAVEd (`INTEGER, SAVE ::
        # i = 0`, or an initializer, which implies SAVE) as well as for every
        # local under -fno-automatic.  Reading the flag here re-decided what
        # the symbol table already answers, and a SAVEd child local stayed an
        # ordinary lambda local — reset on every call, where gfortran keeps
        # the value (gap_dg_intrinsic_sign_2: `sign(bar(), -1)` must see 2).
        # ── The child's OWN EQUIVALENCE ──
        # A CONTAINS child is a procedure in its own right, so an
        # ``equivalence (b, a(3))`` it declares is ITS declaration (F2018
        # 19.5.4: the host's declarations do not cover it).  The groups are
        # keyed by the child's unit in ``ctx.equiv_groups`` (EquivAnalyzerPass
        # recurses through ``contains``), and the same emitter the top-level
        # path uses builds the aliases here, scoped by the child's name so
        # two procedures of one file never share a buffer (measured:
        # gap_dg_equiv_7's contained ``int4_int4``, which kept ``a`` and
        # ``b`` as unrelated storage and failed the DATA check).
        _child_equiv_groups = self._current_unit_equiv_groups(ctx)
        _child_equiv_names: Set[str] = set()
        if _child_equiv_groups:
            from src.lowering.equiv_hir import (
                emit_equiv_aliases as _emit_equiv_aliases,
                is_equiv_buffer_name as _is_equiv_buffer_name)
            _emit_equiv_aliases(
                child_body, _child_equiv_groups, child_declared,
                symtab=ctx.global_symbols, int_width=ctx.int_width,
                equiv_data_inits=_child_equiv_data_inits,
                buffer_scope=child_hu.name or "",
                struct_defaults=_build_struct_component_defaults(ctx))
            for _g in _child_equiv_groups:
                for _m in _g:
                    _n = _m.get("name", "") if isinstance(_m, dict) else ""
                    if _n:
                        _child_equiv_names.add(_n.lower())
            # DATA initialization implies SAVE (F2018 8.5.6), so the shared
            # storage carrier needs static storage inside the lambda; the
            # views declared into it must stay automatic (a static pointer
            # would pin the address of the one buffer object).
            for _s in child_body:
                if isinstance(_s, CppVarDecl) and _is_equiv_buffer_name(_s.name):
                    _s.is_static = True

        self._mark_child_locals_static(child_hu, child_body, ctx,
                                       exclude=_child_equiv_names)

        child_params = self._child_lambda_params(child_hu, ctx)        # A freshly built context: ``finalize_params`` reads it against the
        # CHILD unit that is current right now (``_enter_child_context``
        # switched to it above), so a cached context from the host unit must
        # not be served here.
        _finalize_params(child_params, c_name, self._fresh_lower_ctx())

        # Lambda return
        #
        # An ARRAY-valued child result has no ``_ret_<name>_`` scalar slot: its
        # result variable is the body-local container the declaration emitted
        # (``_enter_child_context`` records it as ``array_result_var``, the
        # same authority every reference maps through).  The lambda RETURNS
        # that object by value — a lambda inside this translation unit may
        # return a container, and the Fortran result IS the array value.  The
        # old path returned ``_ret_<name>_``, an identifier no declaration
        # creates, so every caller of such a function failed to compile
        # (measured: ``g() /= f()`` over two contained array functions,
        # gap_dg_pr81849).
        _child_arr_ret = None
        _arr_ret_ident = ''
        if is_child_func and self._current_array_result_var:
            # The body declaration carries the symbol's C++ name, which the
            # ABI may have escaped away from the Fortran spelling (a result
            # named after its function, ``function g()``, inside a lambda
            # also named ``g`` → ``g_``).  Look it up on that authority — the
            # symbol table's ``cpp_name`` — not on the Fortran name.
            _arv_sym = ctx.global_symbols.get(self._current_array_result_var)
            _arr_ret_ident = (getattr(_arv_sym, 'cpp_name', '')
                              or self._current_array_result_var)
            _child_arr_ret = next(
                (s.type for s in child_body
                 if isinstance(s, CppVarDecl)
                 and s.name.lower() == _arr_ret_ident.lower()
                 and isinstance(s.type, CppArrayType)), None)
        ret_type: CppType
        if is_child_func and _child_arr_ret is not None:
            ret_type = _child_arr_ret
            child_body.append(CppReturn(value=_arr_ret_ident))
        elif is_child_func:
            ret_type = child_ret or CppFundamentalType("void", 0)
            ret_var = f"_ret_{c_name}_"
            child_body.append(CppReturn(value=ret_var))
        else:
            ret_type = CppFundamentalType("void", 0)
            child_body.append(CppReturn(value=""))

        lambda_node = CppLambda(
            name=c_ident,
            params=child_params,
            body=child_body,
            return_type=ret_type if not is_void_cpp_type(ret_type) else None,
            # Capture by reference, always: an internal procedure sees its
            # host's locals through host association (F2018 19.5.4), whether
            # it is CALLED from the host or has its code address handed to a
            # ``procedure(iface)`` dummy.  The two cases differ in what
            # crosses the ABI, not in what the body may reference, so there
            # is nothing here to decide — a closure that captures nothing
            # captures nothing with ``[&]`` either.  Publishing the address
            # of a capturing closure is the runtime's job
            # (``f2c::proc_address``), never a reason to drop the capture.
            capture="&",
            is_recursive=recursive,
        )
        return c_name, lambda_node

    def _mark_child_locals_static(self, child_hu: Any,
                                  child_body: List[CppStatement],
                                  ctx: PassContext,
                                  exclude: Optional[Set[str]] = None) -> None:
        """Give a CONTAINS child's SAVE'd locals static storage.

        The child is emitted as a lambda, so its declarations are in
        ``child_body``; a name is eligible when the symbol table says the
        child's own symbol is SAVE (``-fno-automatic`` marks every unit-local
        SAVE, and save_param_pass recurses into ``HirUnit.contains``) and the
        array is not automatic — the same two authorities the top-level rule
        reads (`is_save`, `_extent_is_constant`), so the two paths cannot
        disagree about which locals a procedure's storage covers.

        ``exclude`` holds the child's EQUIVALENCE members: their declarations
        were replaced by views into the shared buffer (``emit_equiv_aliases``),
        so there is nothing left here to mark and a view must NOT be static.
        """
        from src.cpp_ir.cpp_types import CppArrayType as _CAT

        param_names = {p.name.lower() for p in child_hu.params if p.name}
        unit_key = (child_hu.file_id, child_hu.name.lower())
        use_imported = set((ctx.module_use_map or {}).get(unit_key, []))
        use_imported |= set((ctx.external_module_use or {}).get(
            unit_key, {}).keys())
        gs = ctx.global_symbols
        marked: Set[str] = set()
        for s in child_body:
            if not isinstance(s, CppVarDecl) or s.is_static:
                continue
            # The declaration carries the symbol's C++ name, which the
            # symbol table may have escaped away from the Fortran name (a
            # child local that collides with its host's is renamed, `i` →
            # `i_`).  Look the symbol up on ITS authority — the cpp_name it
            # already owns — not on the decl's spelling mapped back to a
            # Fortran name it is no longer equal to.
            name = s.name.lower()
            sym = gs.get(name)
            fname = name
            if sym is None or (getattr(sym, 'cpp_name', '') or '').lower() != name:
                for cand in gs.current_scope_keys():
                    csym = gs.lookup_current(cand)
                    if csym is not None and (getattr(csym, 'cpp_name', '')
                                             or '').lower() == name:
                        sym = csym
                        fname = cand
                        break
            if sym is None or not getattr(sym, 'is_save', False):
                continue
            if fname in param_names or fname in use_imported:
                continue
            if exclude and fname in exclude:
                continue
            if sym.is_common or sym.is_external or sym.is_parameter:
                continue
            if _is_deferred_char_object(s.type, sym):
                continue
            if isinstance(s.type, _CAT) and s.type.extents \
                    and not _extent_is_constant(s.type.extents, ctx):
                continue
            s.is_static = True
            marked.add(name)
        if not marked:
            return
        # The declaration now carries the value for the whole program, so the
        # companion statement that restates it is a re-seed on EVERY call and
        # would erase the SAVE the mark just established.  The rule is the
        # top-level one (`_strip_save_assignments`, which is applied to a
        # unit's own body only, never to a child's lambda body): the statement
        # PROVES itself redundant by carrying ``is_decl_init`` — provenance
        # recorded where the companion was emitted from the same declaration
        # initializer, not a text comparison between two renderings.
        pruned: List[CppStatement] = []
        for s in child_body:
            eo = getattr(s, 'expr_obj', None)
            _lhs = getattr(eo, 'left', None)
            if (getattr(s, 'is_decl_init', False)
                    and isinstance(_lhs, CppVariableRef)
                    and _lhs.name.lower() in marked):
                continue
            pruned.append(s)
        child_body[:] = pruned

    def _enter_child_context(self, child_hu: Any, ctx: PassContext) -> None:
        """Switch the lowering context to a CONTAINS child subprogram."""
        c_name = child_hu.name.lower()
        self._current_unit_name = c_name
        # A CONTAINS child owns its OWN body, so it owns its declarations:
        # `_current_hu` is the per-unit authority the argument classifier
        # reads (_unit_declared_cpp_type), and it must follow the child.
        self._current_hu = child_hu
        # The child's direct host is the lowering context's current parent —
        # passed explicitly, and as the host's scope KEY, so host-association
        # lookup is exact even when one file hosts several same-named children
        # (json_value_module.F90's five json_add_*_by_path each contain a
        # ``create``): entering the host by name would resolve to whichever
        # host registered first, i.e. possibly a sibling's
        # (gap_same_named_contains_host_member_type).
        _parent_name = getattr(self, '_current_parent_unit_name', '')
        ctx.global_symbols.set_current_unit(
            c_name,
            host_key=(unit_scope_key(self._parent_hu)
                      if _parent_name and self._parent_hu else None),
            file_id=self._current_file_id or "")
        self._current_unit_param_names = {
            hp.name.lower() for hp in child_hu.params}
        self._current_entry_names: Set[str] = set()
        _c_result_name = getattr(child_hu, 'result_name', '').lower() \
            if hasattr(child_hu, 'result_name') else ''
        if not _c_result_name and c_name in (ctx.array_result_functions or set()):
            # No RESULT clause: the contained function name is the result
            # variable (same authority as ArrayResultPass / _load_unit).
            _c_result_name = c_name
        # A CONTAINS child can be an array-valued function too, and its result
        # carries the same rule as a top-level one: the scalar ``_ret_`` slot
        # does not exist, the body writes through a view named after the
        # result variable (see ``LowerContext.array_result_var``).
        self._current_array_result_var = ''
        if _c_result_name:
            _c_rsym = ctx.global_symbols.get(_c_result_name)
            if _c_rsym and _c_rsym.is_array:
                self._current_array_result_var = _c_result_name
                _c_result_name = ''
        self._current_result_name = _c_result_name
        # Sibling CONTAINS subprograms see each other via host association, so
        # the child keeps the host's contained-name set: a call to a sibling
        # must lower to the direct lambda call, not an external ABI symbol.
        # (Nested CONTAINS is unsupported, so there are no own children to add.)
        self._invalidate_lctx()  # context switched to child

    def _child_lambda_params(self, child_hu: Any,
                             ctx: PassContext) -> List[CppParam]:
        """Build the void*-ABI lambda parameter list for a CONTAINS child."""
        from src.abi.mangle import safe_ident as _si
        from src.lowering.expr_hir import (
            mangle_external_module_extents as _mangle_extents)
        child_params = []
        hidden_len_params = []
        for hp in child_hu.params:
            # CONTAINS child params go through the same external-module extent
            # mangling as top-level unit params (unit_hir.build_unit_params):
            # an explicit-shape extent referencing a USE-imported module
            # variable / PARAMETER must render the mangled symbol or inlined
            # literal — the lambda's void* deref block rebuilds the typed
            # view straight from p.type.extents, so a bare identifier would
            # never be declared in the generated TU.
            ptype = _mangle_extents(
                hp.cpp_type or CppFundamentalType("void", 0),
                ctx.external_module_use,
                self._current_file_id,
                self._current_unit_name,
                self._current_parent_unit_name,
                symbols=ctx.global_symbols,
                own_module_vars=getattr(self, '_own_module_vars', {}) or {})
            _cpname = _si(hp.name.lower())
            # Symbol table keys are the Fortran names (lowercased).
            _csym = ctx.global_symbols.get(hp.name.lower())
            _ccpp_name = _csym.cpp_name \
                if (_csym and _csym.cpp_name) else _cpname
            # ALLOCATABLE / INTENT(OUT) come from the same symbol-table
            # reader the top-level and ENTRY paths use: a CONTAINS child is
            # a procedure in its own right, so its INTENT(OUT) allocatable
            # dummy deallocates the caller's actual on entry exactly as a
            # top-level one does.
            from src.abi.calling import ownership_attrs as _own_attrs
            from src.lowering.unit_hir import intent_out_reset as _io_reset
            # The child's CHARACTER dummy keeps the length its DECLARATION
            # states (F2018 8.5.8), rendered in the child's own scope —
            # exactly as ``unit_hir.build_unit_params`` does for a top-level
            # unit.  The child's scope IS the current one here
            # (``_enter_child_context`` ran before this), so host variables
            # the specifier names are visible.
            _c_declared_len = ""
            if hp.is_assumed_char:
                _c_spec = ((getattr(ctx, 'char_dummy_len_specs', None) or {})
                           .get(self._current_unit_name, {})
                           or {}).get(hp.name.lower())
                if _c_spec is not None:
                    from src.lowering.expr_hir import lower_expr as _cle
                    _c_rendered = _cle(_c_spec, self._build_lower_ctx())
                    if _c_rendered is not None:
                        _c_declared_len = _c_rendered.render()
            child_params.append(CppParam(
                name=_cpname, cpp_name=_ccpp_name, type=ptype,
                is_void_ptr=True, is_optional=hp.is_optional,
                is_assumed_char=hp.is_assumed_char,
                assumed_char_len_expr=_c_declared_len,
                is_proc_pointer=bool(hp.is_proc_pointer),
                is_value_copy=value_copy_flag(hp, child_hu.is_bind_c),
                **_own_attrs(_csym),
                **_io_reset(_csym, ptype, _struct_type_map(
                    getattr(ctx, 'struct_defs', None)))))
            if needs_hidden_char_len(hp.is_assumed_char, ptype):
                # Same hidden-length ABI as top-level units
                # (unit_hir.build_unit_params — fixed-length CHARACTER
                # dummies included): the lambda's void* deref block
                # rebuilds the typed view from the hidden length, and the
                # host's call site appends the length (call_hir / expr_hir
                # hidden_args), so the two must agree.  Without the slot
                # the emitter would generate ``fstring<-1>`` (an invalid
                # instantiation) for the assumed-length dummy.
                # The hidden CHARACTER-length slot name derives from the
                # SAME C++-safe dummy identifier as the lambda's void*-
                # deref block and the host's expression-form call site
                # (single authority: abi.calling.hidden_len_param_name,
                # keyed on the visible param's cpp_name).  A raw
                # ``hp.name.lower()`` here would disagree with the deref
                # side whenever the dummy name needs C++ escaping
                # (``access`` → ``access_``).
                hidden_len_params.append(CppParam(
                    name=hidden_len_param_name(_ccpp_name),
                    type=CppFundamentalType(f2c_len_type_name(), 4),
                    is_void_ptr=False, is_assumed_char=False))
        # Fortran ABI: hidden CHARACTER lengths come after ALL visible
        # arguments (docs/reference/compatibility.md §3; same layout as
        # unit_hir.build_unit_params and the call-site side — call_hir /
        # expr_hir append hidden_args at the end).  Keeping the lengths
        # interleaved after each CHARACTER dummy would misalign every
        # following visible argument against the call site.
        child_params.extend(hidden_len_params)
        return child_params

    def _lower_contains_lambdas(self, hu: Any, ctx: PassContext,
                                body: List[CppStatement],
                                ret_type: CppType
                                ) -> Tuple[List[CppStatement], CppType]:
        """Lower CONTAINS subprograms into lambdas; returns (body, ret_type)."""
        if hu.contains:
            contains_lambdas: List[CppStatement] = []
            # Save parent context (naming + ret_type + contained)
            saved_unit_name = self._current_unit_name
            saved_entry_names = self._current_entry_names
            saved_contained_names = self._current_contained_names
            saved_result_name = self._current_result_name
            saved_unit_param_names = self._current_unit_param_names
            saved_parent_unit_name = getattr(self, '_current_parent_unit_name', '')
            saved_parent_entry_names: Set[str] = getattr(
                self, '_current_parent_entry_names', set())
            # A CONTAINS child sees the host's ENTRY names by host
            # association, and those names denote the host's ONE result
            # variable (F2018 15.6.2.4).
            self._current_parent_entry_names = entry_names_of(hu)
            # ``_current_hu`` is the per-unit authority the result-slot and
            # declared-type questions read; a child's lowering moves it, and
            # everything after this call belongs to the HOST (or to an ENTRY
            # of it), so it must come back with the rest of the context.
            saved_current_hu = getattr(self, '_current_hu', None)
            saved_ret_type = ret_type
            # Sibling internal subprograms may call each other (host
            # association): emit callee lambdas before their callers.  A
            # child the ordering cannot place (it is a member of a call
            # cycle) is recursive — it reaches itself through its siblings —
            # and is declared as a type-known callable whose NAME is bound
            # before any body is read, so the cycle no longer needs an
            # order.  Binding every cycle member's name up front is what
            # makes a MUTUAL cycle work: the first member's body names the
            # second, whose own declaration has not been reached yet, so no
            # single-pass ordering exists and only a forward declaration
            # does (see ``_recursive_contains_names``).
            # ONE traversal of the sibling call graph serves both consumers:
            # the declaration ORDER and the recursion verdict.  The verdict
            # comes first because the order needs it — the cycle members it
            # names are forward-declared ahead of every body, so the order
            # must treat their names as already bound.
            sibling_edges = _contains_sibling_calls(hu.contains)
            recursive_names = _recursive_contains_names(sibling_edges)
            ordered_contains = _order_contains_by_dependency(
                hu.contains, sibling_edges, recursive_names)
            recursive_forward_decls: List[CppStatement] = []
            for child_hu in ordered_contains:
                # Host association: the child lambda's parent unit is the host
                # unit, so its LowerContext carries the correct parent_unit_name
                # (used to resolve USE-imported variables the child sees through
                # the host's scope).
                self._current_parent_unit_name = saved_unit_name
                # THIS is the one place a unit's body becomes a C++ lambda, so
                # this is where that fact is stated (see the field's docstring:
                # a MODULE's CONTAINS procedure also has a host, and is an ABI
                # function).
                self._current_as_contained_lambda = True
                c_name, lambda_node = self._lower_one_contained(
                    child_hu, ctx,
                    recursive=child_hu.name.lower() in recursive_names)
                if lambda_node.is_recursive:
                    # The forward declaration reuses the lambda's OWN param
                    # list: ``_child_lambda_params`` advances the hidden-name
                    # counters, so building the signature twice would hand
                    # the two spellings of one procedure different names.
                    recursive_forward_decls.append(CppLambda(
                        name=lambda_node.name,
                        params=lambda_node.params,
                        return_type=lambda_node.return_type,
                        is_recursive=True,
                        declare_only=True,
                    ))
                contains_lambdas.append(lambda_node)
            contains_lambdas = recursive_forward_decls + contains_lambdas
            # Restore parent naming context
            self._current_unit_name = saved_unit_name
            ctx.global_symbols.set_current_unit(
                saved_unit_name,
                host_key=unit_scope_key(self._parent_hu),
                file_id=self._current_file_id or "")
            self._current_entry_names = saved_entry_names
            self._current_contained_names = saved_contained_names
            self._current_result_name = saved_result_name
            self._current_unit_param_names = saved_unit_param_names
            self._current_parent_unit_name = saved_parent_unit_name
            self._current_parent_entry_names = saved_parent_entry_names
            self._current_hu = saved_current_hu
            self._invalidate_lctx()  # context restored to parent
            ret_type = saved_ret_type
            # Insert lambda declarations after all variable declarations,
            # so captured host variables (like `cc`) are in scope.  The
            # leading prologue is not a bare run of CppVarDecls: a
            # SAVE-hoisted local keeps its initializer assignment at the
            # position of its (removed) declaration — `name = "HELLO"` or
            # `x = 1.0f / 3.0f` — which may precede other locals'
            # declarations (gap_contains_host_local_array); an
            # automatic-length CHARACTER object's declaration-lowering
            # companion `resize()`/`resize_each()` call (CHARACTER(LEN=
            # <run-time expr>) — length fixed at procedure entry) sits
            # right after its CppVarDecl and may precede later locals'
            # declarations (gap_contains_host_char_len_dummy).  A scan
            # that stops at the first non-declaration would place the
            # lambdas before those later declarations and the
            # host-association reference fails to compile.  The rule for
            # what that prologue is — and where it ends — is
            # ``_prologue_insert_pos``, shared with the DATA placement.
            #
            # A declaration whose INITIALIZER names a CONTAINS child must sit
            # after that child's lambda — the lambda is the only declaration
            # of the name, so a statement ahead of it reads an undefined
            # identifier.  A materialized ARRAY-VALUE actual is exactly such a
            # declaration: ``call check_allocation([foo(), foo()])`` declares
            # the constructor temporary in the prologue, and its initializer
            # calls the contained ``foo`` (measured:
            # gap_dg_alloc_comp_auto_array_4 emitted
            # ``auto _f2c_arr_1 = f2c::array<string_t,1>({foo(), foo()});``
            # above ``auto foo = ...``).  Such a declaration ends the
            # prologue (``stop_names``).
            _lambda_names = {getattr(_lam, 'name', '').lower()
                             for _lam in contains_lambdas
                             if getattr(_lam, 'name', '')}
            insert_pos = self._prologue_insert_pos(body, _lambda_names)
            # A unit that hands out an internal procedure's address declares
            # the activation's binding scope here, ahead of the lambdas whose
            # addresses it will hand out: the scope is released when the unit
            # returns, and the next activation of the same unit reuses the
            # same bound addresses (see ``_hands_out_contained_address`` and
            # ``runtime/abi_mangle.h``).  It is a declaration, so the prologue
            # scan above must not have moved past it — placing it with the
            # lambdas keeps it inside the function and before any executable
            # statement.
            if _hands_out_contained_address(hu):
                contains_lambdas.insert(0, _proc_scope_decl(hu))
            body = body[:insert_pos] + contains_lambdas + body[insert_pos:]

        return body, ret_type

    def _enter_unit_context(self, hu: Any, ctx: PassContext,
                            declared: Dict[str, CppType], file_id: str,
                            name: str, is_func: bool, is_prog: bool,
                            is_mod: bool) -> Tuple[bool, Dict[str, Any]]:
        """Set up per-unit lowering context and pre-populate ``declared``.

        Returns (has_alt_return, unit_implicit) for the later phases.
        """
        self._init_unit_context(hu, ctx, file_id)
        self._load_unit_flow(ctx, name)
        return self._prep_unit_declared(
            hu, ctx, declared, file_id, name, is_func, is_prog, is_mod)

    def _init_unit_context(self, hu: Any, ctx: PassContext,
                           file_id: str) -> None:
        """Make global symbols available and set the per-unit lowering state."""
        self._global_symbols = ctx.global_symbols
        # (The old per-unit _stmt_func_names sidecar + its ctx field were dead —
        # statement-function role is stamped on the scoped symbol by
        # StatementFunctionPass; removed, audit round 7 B1.)

        self._current_unit_name = hu.name.lower() if hu.name else ""
        self._parent_hu = hu
        self._current_file_id = file_id
        # A unit is emitted as an ABI function unless ``_lower_one_contained``
        # says otherwise; that method is the ONLY producer of a lambda body, so
        # it is the one place that sets this.  Stated here so a module
        # procedure (which HAS a host but is NOT a lambda) cannot inherit a
        # previous unit's answer.
        self._current_as_contained_lambda = False
        # A CONTAINS child's host is the unit this lowering call is nested
        # in, and it is stated EXPLICITLY.  The symbol table's host record is
        # keyed by the child's scope key, so two same-named children of
        # DIFFERENT hosts in one file share one key and the record keeps only
        # the last host registered.  Reading it back then gave module m's
        # procedure the host of module m2's same-named procedure, which made
        # m's own variable look shadowed and emitted a bare undeclared
        # identifier (measured: gap_dg_use_13, ``var_ = 44`` for m's
        # ``var``).  ``set_current_unit`` documents an explicit host as
        # authoritative over the record, which is what this is.
        _host_name = getattr(self, '_current_parent_unit_name', '') or ''
        ctx.global_symbols.set_current_unit(
            self._current_unit_name,
            host_key=((file_id or "", _host_name.lower())
                      if _host_name else None),
            file_id=file_id or "")
        self._current_unit_param_names = {hp.name.lower() for hp in hu.params}
        self._current_entry_names = entry_names_of(hu)
        # A top-level unit has no host, so no host entries reach it.
        self._current_parent_entry_names = set()
        self._current_contained_names = {
            c.name.lower() for c in getattr(hu, 'contains', []) if c.name}
        raw_result_name = getattr(
            hu, 'result_name', '').lower() if hasattr(hu, 'result_name') else ''
        # Array result variables must NOT be remapped to _ret_<func>_ (scalar).
        # They need their own declaration as local arrays in the function body.
        # Save the original result name for array-result handling later.
        self._array_result_name = ''
        self._current_array_result_var = ''
        _unit_low = hu.name.lower() if hu.name else ''
        if not raw_result_name and _unit_low in (ctx.array_result_functions or set()):
            # No RESULT clause: the function name itself is the result
            # variable (Fortran standard — same authority as ArrayResultPass).
            raw_result_name = _unit_low
        if raw_result_name:
            _rsym = ctx.global_symbols.get(raw_result_name)
            if _rsym and _rsym.is_array:
                self._array_result_name = raw_result_name
                raw_result_name = ''
        self._current_result_name = raw_result_name
        # The array result's C++ identifier is the RESULT variable's own name
        # (the body-local ``f2c::arr`` view is named after it), so the
        # reference side maps the name to itself — see
        # ``LowerContext.array_result_var``.
        self._current_array_result_var = self._array_result_name
        self._current_hu = hu
        self._invalidate_lctx()

    def _load_unit_flow(self, ctx: PassContext, name: str) -> None:
        """Pre-load FlowAnalysisPass results and DO-loop lookup tables."""
        flow_info_all = ctx.flow_info or {}
        self._unit_flow = flow_info_all.get(name)
        # Build quick lookup: (var_name, terminal_label) → DoLoopFlowInfo
        self._do_flow_by_key: dict = {}
        self._shared_terminal_labels: set = set()
        if self._unit_flow:
            for dl in self._unit_flow.do_loops:
                key = (dl.var_name, dl.terminal_label)
                self._do_flow_by_key[key] = dl
                if dl.is_shared_terminal and dl.terminal_label:
                    self._shared_terminal_labels.add(dl.terminal_label)
            # Stash shared labels into the flow_info dict for lowering access
            self._do_flow_by_key['_shared'] = self._shared_terminal_labels

    def _prep_unit_declared(self, hu: Any, ctx: PassContext,
                            declared: Dict[str, CppType], file_id: str,
                            name: str, is_func: bool, is_prog: bool,
                            is_mod: bool) -> Tuple[bool, Dict[str, Any]]:
        """Pre-populate ``declared`` and detect alternate returns.

        Returns (has_alt_return, unit_implicit) for the later phases.
        """
        # ── Clear per-unit DATA init mapping ──
        ctx._local_data_inits = {}
        ctx._equiv_data_inits = {}

        # ── Pre-populate function params → don't re-declare them ──
        for hp in hu.params:
            declared[hp.name.lower()] = CppFundamentalType("void", 0)

        # ── Capture implicit types for this unit (used later by build_implicit_decls) ──
        gs = ctx.global_symbols
        implicit_types = ctx.implicit_types or {}
        unit_implicit = implicit_types.get((file_id, hu.name.lower()), {})

        # ── Pre-populate declared from module USE imports ──
        if not is_mod:
            module_use_map = ctx.module_use_map or {}
            import_key = (file_id, name)
            imported_names = module_use_map.get(import_key, [])
            for vname in imported_names:
                if vname not in declared:
                    gs_sym = gs.get(vname)
                    if gs_sym and not is_void_cpp_type(gs_sym.cpp_type):
                        # A decl map entry is never ``None``: the resolved
                        # type of a converted-module import.  ``is_void_cpp_type``
                        # already rejects the absent/void case (it is True for
                        # None, and `not True` skips that branch), so the
                        # remaining value is the real declared type.
                        _imp_type = gs_sym.cpp_type
                        declared[vname] = _imp_type if _imp_type is not None \
                            else CppFundamentalType("void", 0)

        # Detect alternate returns from params only (body scan conflates ENTRY
        # bodies where the parent unit has no alt-return params but entries do).
        has_alt_return = (
            any(hp.is_alternate_return for hp in hu.params)
            if not is_func and not is_prog and not is_mod
            else False
        )
        self._current_has_alt_return = has_alt_return
        return has_alt_return, unit_implicit

    def _build_unit_main_body(self, hu: Any, ctx: PassContext,
                              declared: Dict[str, CppType], name: str,
                              is_func: bool, is_mod: bool,
                              common_blocks: List[CppCommonBlock],
                              unit_implicit: Dict[str, Any]
                              ) -> Tuple[List[CppStatement], Set[str], bool]:
        """Lower the unit's main body and its declaration fixups.

        Returns (body, f2c_assign_vars, is_array_ret) for later phases.
        """
        body, f2c_assign_vars = self._lower_unit_main_body(hu, ctx, declared)
        body = self._dedup_unit_body(hu, body)
        is_array_ret = self._add_unit_return_var(hu, ctx, body, name, is_func)
        body = self._add_unit_implicit_decls(
            hu, ctx, declared, body, unit_implicit, name, is_mod, common_blocks)
        return body, f2c_assign_vars, is_array_ret

    def _lower_unit_main_body(self, hu: Any, ctx: PassContext,
                              declared: Dict[str, CppType]
                              ) -> Tuple[List[CppStatement], Set[str]]:
        """Lower the unit's main body and pre-scan ASSIGN variables."""
        _uf = getattr(self, '_unit_flow', None)
        main_body = self._prepare_main_body(
            hu, getattr(_uf, 'assigned_targets', None))
        body = self._lower_hir_body(main_body, hu, ctx, declared)
        # Pre-scan for ASSIGN/assigned-GOTO → collect _f2c_assign_{var} names.
        # FlowAnalysisPass collects these variables recursively (walking into
        # DO/IF bodies), so union its set with the top-level body scan below.
        f2c_assign_vars: Set[str] = set()
        unit_flow = getattr(self, '_unit_flow', None)
        if unit_flow:
            f2c_assign_vars.update(getattr(unit_flow, 'assigned_targets', {}).keys())
        for s in hu.body:
            if hasattr(s, 'is_assign_stmt') and s.is_assign_stmt:
                if hasattr(s, 'target') and hasattr(s.target, 'name'):
                    f2c_assign_vars.add(s.target.name.lower())
            if hasattr(s, 'is_assigned') and s.is_assigned:
                if hasattr(s, 'label_variable') and s.label_variable:
                    f2c_assign_vars.add(s.label_variable.lower())
        return body, f2c_assign_vars

    def _dedup_unit_body(self, hu: Any,
                         body: List[CppStatement]) -> List[CppStatement]:
        """Deduplicate CppVarDecls and drop param / stmt-func declarations.

        Array type wins over scalar, otherwise first wins.
        """
        seen_var_decls: Dict[str, CppType] = {}
        deduped_body: List[CppStatement] = []
        for s in body:
            if isinstance(s, CppVarDecl):
                key = s.name.lower()
                if key in seen_var_decls:
                    prev_type = seen_var_decls[key]
                    # If previous was scalar and current is array-type, upgrade
                    from src.cpp_ir.cpp_types import CppArrayType as _CAT2
                    cur_is_arr = isinstance(s.type, _CAT2)
                    prev_is_arr = isinstance(prev_type, _CAT2)
                    if cur_is_arr and not prev_is_arr:
                        # Replace previous scalar decl with array decl
                        for j, ps in enumerate(deduped_body):
                            if isinstance(ps, CppVarDecl) and ps.name.lower() == key:
                                deduped_body[j] = s
                                seen_var_decls[key] = s.type
                                break
                    continue  # skip adding current (already handled above)
                seen_var_decls[key] = s.type
            deduped_body.append(s)
        body = deduped_body
        # Remove param variable declarations from body (emitter's void* deref
        # block handles them)
        param_names = {hp.name.lower() for hp in hu.params}
        body = [s for s in body
                if not (isinstance(s, CppVarDecl) and s.name.lower() in param_names)]
        return body

    def _add_unit_return_var(self, hu: Any, ctx: PassContext,
                             body: List[CppStatement], name: str,
                             is_func: bool) -> bool:
        """Insert the function return variable declaration (and ENTRY ones).

        Returns whether this is an array-valued function (handled later).
        """
        array_result_funcs = ctx.array_result_functions or set()
        is_array_ret = is_func and name in array_result_funcs
        if is_func and not is_array_ret:
            ret_var_name = emit_abi_func_name(name)
            # The return variable name collides with the function's mangled
            # C name (fun_ = fun_). Prepend '_ret' to disambiguate.
            ret_var_name = f"_ret_{name}_"
            is_assumed_char_ret = _is_assumed_char_return(hu, is_func)
            if is_assumed_char_ret:
                # CHARACTER*(*) return: use fstring_view from hidden
                # buffer+length params — the view is inserted via early_decls
                # below (not as a regular CppVarDecl).
                pass
            else:
                ret_type = hu.return_type if hu.return_type \
                    and not is_void_cpp_type(hu.return_type) \
                    else CppFundamentalType("void", 0)
                # Check if body already has a CppVarDecl for the return var
                has_ret_decl = any(isinstance(s, CppVarDecl)
                                   and s.name == ret_var_name for s in body)
                if not has_ret_decl:
                    # --finit-local-zero: the result variable is a LOCAL of
                    # the callee, so the flag initializes it exactly as it
                    # initializes any other local (gfortran's flag description
                    # names `local variables`, and the result slot is one).
                    # The reference build carries that flag, so an untouched
                    # result is a ZERO there and indeterminate here — a
                    # function whose body leaves its result unassigned on some
                    # path then returns garbage (measured:
                    # gap_dg_actual_array_offset_1's ``lower_sortable``, whose
                    # SELECT TYPE guard does not fire for a mixed call and
                    # which therefore returned a stack leftover, driving its
                    # caller's ``do while`` into an infinite loop).
                    #
                    # The element-type SCOPE is the same one the array path
                    # uses (``is_zero_fillable_local_element_type``): the flag
                    # initializes the numeric fundamentals and CHARACTER, and
                    # derived types belong to the separate -finit-derived.
                    _zero_ret = bool(
                        getattr(flags_for_file(ctx, hu.file_id),
                                'finit_local_zero', False)
                        and is_zero_fillable_local_element_type(ret_type))
                    body.insert(0, CppVarDecl(
                        name=ret_var_name, type=ret_type,
                        init="{0}" if _zero_ret else None))
            # No per-ENTRY result slot is declared: a function and its ENTRY
            # points share ONE result variable (F2018 15.6.2.4), and
            # ``expr_hir._ret_var_name`` maps every entry name to this unit's
            # slot, so a shared tail statement writing ``c`` writes the same
            # storage the function returns.
        return is_array_ret

    def _add_unit_implicit_decls(self, hu: Any, ctx: PassContext,
                                 declared: Dict[str, CppType],
                                 body: List[CppStatement],
                                 unit_implicit: Dict[str, Any], name: str,
                                 is_mod: bool,
                                 common_blocks: List[CppCommonBlock]
                                 ) -> List[CppStatement]:
        """Inject implicit-typing and safe-name declarations for the body.

        Also registers implicit var names in ``declared`` so SAVE hoisting can
        find them.
        """
        # Inject declarations for implicit vars that were not explicitly
        # declared.  Filter out vars already in declared (e.g. from module USE
        # imports).  ENTRY-only params are left in implicit decls so they are
        # declared as local variables in the main body (matching Fortran
        # semantics where they are undefined when the main subroutine is
        # entered directly).
        skip_implicit = set(declared.keys())
        # Insertion-ordered view of the implicit variable names — the SAME
        # sequence the dict yielded before this was typed (``build_implicit_decls``
        # declares its argument's names in iteration order, and the declaration
        # order is observable: an implicit CHARACTER/BYTE-typed name is declared
        # ahead of its first write).  A plain ``set`` here would have replaced
        # the source order with Python's per-process string-hash order, making
        # the generated body text vary run to run.
        filtered_implicit = _DeclaredNames(
            {k: v for k, v in unit_implicit.items()
             if k not in skip_implicit})
        implicit_decls = _build_implicit_decls(filtered_implicit,
                                               body, self._build_lower_ctx())
        body = implicit_decls + body
        # Register implicit var names in declared so SAVE hoisting can find
        # them.  filtered_implicit comes from this unit's implicit rules, so
        # its types are correct for this unit (never skewed by another unit's
        # same-named variable).
        for vname, cpp_type in filtered_implicit.items():
            if vname not in declared:
                declared[vname] = cpp_type
        return self._add_unit_safe_name_decls(hu, ctx, declared, body,
                                              common_blocks)

    def _add_unit_safe_name_decls(self, hu: Any, ctx: PassContext,
                                  declared: Dict[str, CppType],
                                  body: List[CppStatement],
                                  common_blocks: List[CppCommonBlock]
                                  ) -> List[CppStatement]:
        """Add declarations for vars whose safe_ident differs from declared
        name (e.g., C++ keyword 'int' → 'int_') — skipped by _lower_hir_decl.
        """
        param_names_set = {hp.name.lower() for hp in hu.params}
        common_names_set = set()
        for cb in common_blocks:
            if hasattr(cb, 'members'):
                for m in cb.members:
                    if hasattr(m, 'name') and m.name:
                        common_names_set.add(m.name.lower())
        # USE-imported names are defined by their module — a PARAMETER is
        # inlined at every use site, a variable is referenced through the
        # mangled F2C_ABI_MODULE symbol (or an ``auto &`` alias binding), so
        # neither may be re-declared as a unit-local variable.  ``declared``
        # carries the converted-module imports (injected by
        # _prep_unit_declared); the external-module imports are the same
        # authority for names only present in external_module_use.
        unit_key = (hu.file_id, hu.name.lower())
        use_imported = set((ctx.module_use_map or {}).get(unit_key, []))
        use_imported |= set((ctx.external_module_use or {}).get(
            unit_key, {}).keys())
        skip_names = param_names_set | common_names_set | use_imported
        gs = ctx.global_symbols
        # Iterate THIS unit's declared names — the semantic authority for
        # "what is declared in this unit" — instead of the project-wide
        # merged view.  ``gs.items()`` rebuilds the flat view of every unit's
        # scope on every call: O(total symbols) per file, quadratic over a
        # large project (regression from commit 39fff565).  The merged scan
        # could only ever match names in ``declared`` anyway, so iterating
        # ``declared`` directly is equivalent and per-unit-scoped.
        for vname in declared:
            if vname != vname.lower():
                continue  # table keys are lowercase; matches old `vname in declared`
            if vname in skip_names:
                continue
            gs_sym = gs.lookup(vname)  # unit scope, then global non-COMMON
            if gs_sym is None:
                continue
            if getattr(gs_sym, 'is_external', False):
                continue  # EXTERNAL functions — not local variables
            safe_name = _safe_ident(vname)
            decl_name = gs_sym.cpp_name if gs_sym.cpp_name else safe_name
            # Skip if the variable (or its safe version) is a known procedure
            # in this unit (not referenced as a variable here).
            if (gs.is_procedure(vname) or gs.is_procedure(safe_name)):
                _cur = gs.lookup_current(vname)
                if not (_cur is not None and _cur.used_as_variable):
                    continue
            if safe_name == vname:
                continue
            already_in_body = any(isinstance(s, CppVarDecl)
                                  and s.name.lower() == decl_name.lower()
                                  for s in body)
            if not already_in_body and not is_void_cpp_type(gs_sym.cpp_type):
                # ``is_void_cpp_type`` is True for a None/void type, so the
                # surviving type is the symbol's real declared CppType (the
                # guard, not a default, is what this declaration rests on).
                _decl_type = gs_sym.cpp_type
                if _decl_type is None:
                    continue
                body.insert(0, CppVarDecl(
                    name=decl_name, type=_decl_type, init="{0}"))
        return body

    def _finalize_unit_body(self, hu: Any, ctx: PassContext,
                            declared: Dict[str, CppType],
                            body: List[CppStatement],
                            f2c_assign_vars: Set[str], is_array_ret: bool,
                            equiv_groups: List[list],
                            common_blocks: List[CppCommonBlock],
                            file_static_vars: List[CppGlobalVar],
                            is_prog: bool, is_mod: bool
                            ) -> Tuple[List[CppStatement], List[CppStatement]]:
        """Hoist SAVE/COMMON storage and finish the main body.

        Returns (body, early_decls) ready for signature construction.
        """
        param_names = {hp.name.lower() for hp in hu.params}
        entry_param_names = self._unit_entry_param_names(hu)
        body_init_values, equiv_var_names = self._save_body_inits(
            body, equiv_groups, _param_values_for_unit(ctx, hu))
        shared_var_names, body_static_vars = self._hoist_unit_saves(
            hu, ctx, declared, body_init_values, equiv_var_names,
            file_static_vars, param_names, entry_param_names)
        body = self._strip_save_assignments(ctx, body, shared_var_names,
                                            body_static_vars)
        body, equiv_static_inited = self._hoist_equiv_save_storage(
            body, equiv_groups, equiv_var_names, hu, file_static_vars,
            shared_var_names, declared, ctx)
        # The unit's COMMON view, kept for any CONTAINS child it lowers
        # later: a child may declare its own COMMON (``common /b/ cc``) and
        # needs the same binding to the shared block, or it reads a local
        # copy (measured: gap_dg_aliasing_array_result_1's contained ``j``).
        self._current_common_blocks = list(common_blocks or [])
        unit_common_member_names, exclude_vars = self._unit_common_exclusions(
            hu, ctx, is_prog, is_mod)
        body, early_decls = self._apply_unit_common(
            hu, ctx, body, common_blocks, param_names,
            unit_common_member_names, exclude_vars)
        body = self._finish_unit_body(
            ctx, body, shared_var_names, f2c_assign_vars, file_static_vars,
            equiv_static_inited, body_static_vars)
        body = self._apply_array_result_view(body, is_array_ret)
        return body, early_decls

    @staticmethod
    def _unit_entry_param_names(hu: Any) -> Set[str]:
        """ENTRY param names — excluded from file-scope SAVE hoisting."""
        entry_param_names: set = set()
        if hu.entries:
            for entry in hu.entries:
                for hp in entry.params:
                    entry_param_names.add(hp.name.lower())
        return entry_param_names

    @staticmethod
    def _save_body_inits(body: List[CppStatement], equiv_groups: List[list],
                         param_values: Optional[Dict[str, str]] = None
                         ) -> Tuple[Dict[str, str], Set[str]]:
        """Collect body declaration init values and EQUIVALENCE member names."""
        # Collect init values from body declarations before removal.
        # CppVarDecl.__post_init__ converts raw str init → init_expr, then
        # clears init.
        body_init_values: Dict[str, str] = {}
        for s in body:
            if isinstance(s, CppVarDecl):
                if s.init_expr is not None:
                    body_init_values[s.name.lower()] = s.init_expr.render()
                else:
                    body_init_values[s.name.lower()] = "{0}"
        # Collect EQUIVALENCE'd variable names — these will get aliases from
        # emit_equiv_aliases below, so they must NOT be hoisted to file-scope
        # statics here (which would create dead storage).
        equiv_var_names: set = set()
        for group in equiv_groups:
            for member in group:
                mname = member.get("name", "") if isinstance(member, dict) else ""
                if mname:
                    equiv_var_names.add(mname.lower())
        return body_init_values, equiv_var_names

    def _hoist_unit_saves(self, hu: Any, ctx: PassContext,
                          declared: Dict[str, CppType],
                          body_init_values: Dict[str, str],
                          equiv_var_names: Set[str],
                          file_static_vars: List[CppGlobalVar],
                          param_names: Set[str],
                          entry_param_names: Set[str]
                          ) -> Tuple[Set[str], Set[str]]:
        """Hoist SAVE'd variables to file scope with static storage.

        Returns ``(shared_var_names, body_static_vars)`` — the names hoisted
        to file scope, and the names that stayed in the body as
        function-local ``static`` (see the file-scope name-collision branch).
        Automatic arrays (explicit-shape arrays whose extent depends on a
        non-constant symbol, see ``_extent_is_constant``) are NOT hoisted:
        gfortran ``-fno-automatic`` does not SAVE them, and hoisting one
        either references an out-of-scope dummy name
        (gap_fno_automatic_dummy_extent_array) or sizes the array at
        static-init time from a module variable that still holds its
        initial value (gap_fno_automatic_module_extent_array).  They stay
        in the body as plain automatic arrays — the same code path as the
        non ``-fno-automatic`` mode.
        """
        shared_var_names: set = set()
        body_static_vars: set = set()
        existing_fsv_names = {fsv.name.lower() for fsv in file_static_vars}
        # USE-imported names are module-defined (F2C_ABI_MODULE symbol /
        # auto& alias) — never SAVE-hoist them to a duplicate file-scope
        # static (dead storage, and an extent may reference a cross-TU
        # name like SCONTR's MELDTS).  Same skip list as safe_name_decls.
        unit_key = (hu.file_id, hu.name.lower())
        use_imported = set((ctx.module_use_map or {}).get(unit_key, []))
        use_imported |= set((ctx.external_module_use or {}).get(
            unit_key, {}).keys())
        for vname, cpp_type in declared.items():
            # Skip params / entry params / already-hoisted / EQUIVALENCE'd vars.
            if vname in param_names or vname in entry_param_names:
                continue
            if vname in use_imported:
                continue
            if vname in equiv_var_names:
                continue
            gs = ctx.global_symbols
            gs_sym = gs.get(vname)
            is_save = gs_sym and getattr(gs_sym, 'is_save', False)
            if not is_save:
                continue
            # Skip COMMON variables — handled by F2C_COMMON bindings.
            if gs_sym and gs_sym.is_common:
                continue
            # Skip function/ENTRY names — hoisting the return variable to a
            # file-scope static collides with F2C_ABI_PROC(name)() (C++
            # forbids a variable and function with the same name).
            if vname == (hu.name.lower() if hu.name else None) \
                    or any(vname == e.name.lower() for e in hu.entries):
                continue
            # Skip assumed-size arrays — no compile-time known extent; the
            # local declaration provides the correct per-unit type.
            if isinstance(cpp_type, CppArrayType) and cpp_type.is_assumed_size:
                continue
            safe_vname = gs_sym.cpp_name \
                if (gs_sym and gs_sym.cpp_name) else _safe_ident(vname)
            # Automatic array (extent depends on a non-constant symbol):
            # never hoist, never mark static.  gfortran -fno-automatic does
            # not SAVE automatic arrays — keep the body declaration as a
            # plain automatic array (see _extent_is_constant).
            if isinstance(cpp_type, CppArrayType) and cpp_type.extents \
                    and not _extent_is_constant(cpp_type.extents, ctx):
                continue
            # Automatic-length CHARACTER object (LEN depends on a run-time
            # spec expression, e.g. LEN(dummy)): an automatic object too —
            # gfortran -fno-automatic does not SAVE it.  Keep the body
            # declaration: the non-static path emits set_lbound +
            # resize_each correctly, while hoisting drops the lbound
            # normalisation and indexes the static buffer with raw Fortran
            # subscripts (gap_fno_automatic_char_array_lbound).
            # Authority: _is_deferred_char_object (stmt_hir) — deferred
            # CHARACTER(LEN=:) is legal only for ALLOCATABLE/POINTER/dummy,
            # so a deferred char with neither attribute is automatic-length.
            if _is_deferred_char_object(cpp_type, gs_sym):
                continue
            # A SAVE'd local is emitted as a function-local ``static``: the
            # storage is initialized once and persists across calls — exactly
            # the Fortran SAVE semantics — and it stays per-unit, so two
            # units in one file declaring the same local no longer collide
            # (gap_save_hoist_same_name_shadow).
            #
            # EXCEPTION — a unit with ENTRY points keeps file-scope hoisting.
            # All entries of one procedure share a single set of locals
            # (F2018 15.5.2.4) and alforce lowers each entry to its own C++
            # function, where a function-local static would be per-FUNCTION:
            # gap_implicit_save's INITCOUNT/SHOWCOUNT counter, gap_sgino's
            # PTAPE and gap_entry_data_uninit's DLD all break that way.
            if not hu.entries:
                body_static_vars.add(safe_vname)
                continue  # stays in body; _strip_save_assignments marks it
            if safe_vname in existing_fsv_names:
                # File-scope name collision: the same mangled name was
                # already hoisted for an earlier unit in this file.  Fortran
                # gives each unit's local its own storage, so neither sharing
                # the existing file-scope static (merges two independent
                # SAVE objects) nor silently skipping (the variable falls
                # back to a plain function-local — SAVE state is lost and it
                # is re-initialized on every call) is correct.  Keep it in
                # this unit's body as a function-local ``static``.
                body_static_vars.add(safe_vname)
                continue  # stays in body; _strip_save_assignments marks it
            shared_var_names.add(safe_vname)
            existing_fsv_names.add(safe_vname)
            # The declaration moves to FILE scope, so both its initializer and
            # any PARAMETER named in its ARRAY EXTENTS must be folded to the
            # constant's value: a file-scope initializer cannot name a
            # unit-scoped constant, and Fortran does not name one either (a
            # named constant is a compile-time value — `REAL B(MAX_COEFFS-1)`
            # sizes B from 6, and gfortran folds it the same way).
            file_static_vars.append(CppGlobalVar(
                name=safe_vname, type=cpp_type,
                is_static=True,
                init=body_init_values.get(safe_vname.lower(), "{0}"),
            ))
        return shared_var_names, body_static_vars

    def _strip_save_assignments(self, ctx: PassContext,
                                body: List[CppStatement],
                                shared_var_names: Set[str],
                                body_static_vars: Optional[Set[str]] = None
                                ) -> List[CppStatement]:
        """Remove SAVE-variable decls and redundant init assignments.

        ``shared_var_names`` were hoisted to file-scope statics — their body
        declarations are removed.  ``body_static_vars`` hit a file-scope name
        collision (see ``_hoist_unit_saves``) and stay in the body as
        function-local ``static`` — their declarations are kept and marked
        static, and they take part in the same redundant-init-assignment
        removal so a DATA value is not re-applied on every call.
        """
        body_static_vars = body_static_vars or set()
        save_vars_with_init: set = set()
        local_data_inits_early = ctx._local_data_inits or {}
        from src.cpp_ir.cpp_types import CppArrayType as _CppArrType
        array_data_inits = (ctx._array_data_inits or {}) \
            .get(self._current_unit_name, {})
        save_var_init_vals: Dict[str, str] = dict(local_data_inits_early)
        for s in body:
            if not isinstance(s, CppVarDecl):
                continue
            _lname = s.name.lower()
            is_hoisted = _lname in shared_var_names
            is_body_static = _lname in body_static_vars
            if not (is_hoisted or is_body_static):
                continue
            if _lname in array_data_inits and isinstance(s.type, _CppArrType):
                # SAVE array with a compile-time DATA initializer.  BOTH
                # storages carry the values in the declaration — the
                # file-scope static via its initializer, the body-local
                # static via the one baked just below — so the entry-time
                # element assignments are redundant and must be dropped:
                # keeping them would re-seed the array on every call and
                # lose the SAVE state (gap_data_array_crosscall).
                init_list = self._build_array_static_init(
                    _lname, s.type, array_data_inits)
                if init_list is not None:
                    s.init_expr = None
                    s.init = init_list
                    save_vars_with_init.add(_lname)
            # An F90 declaration initializer on an array (`INTEGER, SAVE ::
            # X(12) = 3`) arrives as a scalar-shaped ``init_expr``.  Moving it
            # to the raw ``init`` field lets the emitter render the array form
            # (`arr<T> x(12, 3)`); left as ``init_expr`` it emits `= 3`, which
            # is not even valid C++ for an array
            # (f90_assign_array_at_decl / f90_initialized_data_objects).
            # A rank>=2 element list moves too: `= {1,2,3,4}` carries no
            # shape, and only the raw-init path emits the dims+list ctor.
            if is_body_static and isinstance(s.type, _CppArrType) \
                    and s.init_expr is not None:
                _rend = s.init_expr.render().strip()
                if not _rend.startswith('{') or len(s.type.extents) > 1:
                    s.init_expr = None
                    s.init = _rend
                # The declaration now carries the entry value, so the
                # entry-time assignment is redundant and must be dropped —
                # keeping it would re-seed the object on every call and lose
                # the SAVE state.  Record it here: the generic collection
                # below keys off ``init_expr``, which the move just cleared.
                save_vars_with_init.add(_lname)
                save_var_init_vals[_lname] = _rend
            has_data_init = _lname in local_data_inits_early
            # For array types with function-call DATA inits (e.g.
            # f2c::hollerith), keep the body assignment — can't use as a
            # static initializer.
            if has_data_init and isinstance(s.type, _CppArrType):
                dinit = local_data_inits_early.get(_lname, "")
                if '(' in dinit.lstrip():
                    continue  # skip — will remain in body
            has_nonzero_init = s.init_expr is not None \
                and not is_zero_init(s.init_expr)
            if has_data_init or has_nonzero_init:
                save_vars_with_init.add(_lname)
            # Collect F90 declaration init values for redundant-assignment
            # removal.
            if has_nonzero_init and not has_data_init and s.init_expr is not None:
                if not is_zero_init(s.init_expr) \
                        and _lname not in local_data_inits_early:
                    save_var_init_vals[_lname] = s.init_expr.render()
        # Hoisted vars: remove their decl from the main body (the file-scope
        # static takes over).  Colliding vars: keep the decl but mark it
        # static — the storage stays per-unit (Fortran SAVE) instead of
        # shadowing the earlier unit's file-scope static as a fresh
        # re-initialized local.
        body = [s for s in body
                if not (isinstance(s, CppVarDecl)
                        and s.name.lower() in shared_var_names)]
        for s in body:
            if isinstance(s, CppVarDecl) and s.name.lower() in body_static_vars:
                s.is_static = True
        # Remove redundant assignments for SAVE variables that have init values
        # (the init is already in the file-scope static declaration).  Only
        # remove assignments whose right side is a literal matching the init
        # value AND whose target is still provably holding that value (no
        # intervening write).  A later identical assignment — e.g. `X = 5`
        # after `X = 7` with DATA X/5/ — is a real runtime write restoring
        # the initial state and must be kept.  Regular runtime assignments
        # like `num = num + 1` never match.
        from src.cpp_ir.transform import _ASSIGN_OP
        # Every object this body declares — the companion/assignment rules
        # below are stated in terms of "targets a name declared in this
        # body", which is what makes a statement prologue rather than
        # executable code.
        decl_names = {s.name.lower() for s in body
                      if isinstance(s, CppVarDecl)}
        written: set = set()
        # The loop is a filter over the whole ``List[CppStatement]`` body, but
        # mypy infers ``list[CppVarDecl]`` from the first statement test in
        # the chain below — the declaration is what keeps the filter's type
        # the body's type (``list`` is invariant).
        new_body: List[CppStatement] = []
        for s in body:
            eo = getattr(s, 'expr_obj', None)
            # ``left`` is bound before the guard: an ``isinstance(getattr(eo,
            # 'left', None), ...)`` test in the same condition does NOT narrow
            # ``eo.left`` for mypy (the attribute is re-read on each access),
            # which left every following ``eo.left.name`` unchecked.
            _left = getattr(eo, 'left', None)
            if (isinstance(s, CppExprStmt)
                    and isinstance(eo, CppBinaryOp)
                    and eo.op == _ASSIGN_OP
                    and isinstance(_left, CppVariableRef)
                    and _left.name.lower() in save_vars_with_init):
                vn = _left.name.lower()
                rhs = getattr(eo, 'right', None)
                # Two independent proofs that this assignment only restates
                # the value the declaration already carries:
                #
                #   * PROVENANCE (``is_decl_init``) — the statement was emitted
                #     by the declaration's own lowering from the very HIR
                #     expression the declaration's initializer was rendered
                #     from, so "same value" is a fact of construction.  This is
                #     the authority, and it is the only test that can hold for
                #     every shape: the two are one expression lowered into two
                #     C++ CONTEXTS, so their renderings legitimately differ — an
                #     array constructor is `{1, 2, 3}` as a declaration
                #     initializer and `f2c::array<T, 1>({1, 2, 3})` as a value.
                #     A text comparison silently stopped matching when the
                #     value-context spelling changed, which re-seeded a SAVE'd
                #     array on every call (f90_initialized_data_objects).
                #   * the RENDERED-text match, which is what a DATA statement's
                #     own entry-time assignment is recognised by (it is not a
                #     re-application of a declaration initializer, so it
                #     carries no provenance).  A Fortran declaration initializer
                #     is a constant expression but not always a bare literal:
                #     `REAL :: X = 1.0/3.0` lowers to a binary op, and a
                #     node-type whitelist would silently keep the re-seed for
                #     every such shape (gap_contains_host_local_char_expr_init).
                #     A CALL on the right stays put here — for a statement
                #     without provenance, dropping it could drop side effects,
                #     the same conservative stance the array-DATA path takes.
                _decl_init = save_var_init_vals.get(vn)
                if (vn not in written
                        and rhs is not None
                        and (s.is_decl_init
                             or (_decl_init is not None
                                 and not contains_call(rhs)
                                 and rhs.render().strip()
                                 == _decl_init.strip()))):
                    continue  # redundant — init already sets this value
                written.add(vn)
                new_body.append(s)
            else:
                # Array-element assignment `nam(1) = x` writes ONLY `nam` —
                # a deterministic single-variable write.  It must not
                # disqualify DATA dedup for other variables (e.g. a scalar
                # DATA init `done = false;` following an array DATA
                # statement with Hollerith/function-call values).
                _acall = getattr(eo, 'left', None)
                if (isinstance(s, CppExprStmt)
                        and isinstance(eo, CppBinaryOp)
                        and eo.op == _ASSIGN_OP
                        and isinstance(_acall, CppFunctionCall)):
                    _aname = _acall.name.lower()
                    # Array DATA initializer `arr(k) = literal`: the value is
                    # already baked into the file-scope static initializer,
                    # so drop the entry-time assignment — otherwise the
                    # array is reset on every call and the SAVE state is
                    # lost.
                    if (_aname in save_vars_with_init
                            and _aname in array_data_inits
                            and _aname not in written):
                        _gs_sym = ctx.global_symbols.get(_aname)
                        _cpp_t = _gs_sym.cpp_type if _gs_sym else None
                        _rhs = eo.right
                        # The flat-position authority is array-specific (it
                        # reads extents / lower_bounds); a scalar symbol with
                        # this name can never be keyed in the array-DATA map
                        # below, so a non-array type is simply not this case.
                        if isinstance(_cpp_t, CppArrayType):
                            _pos = self._data_flat_pos_from_call(
                                _acall, _cpp_t)
                            if (_pos is not None
                                    and isinstance(_rhs, CppLiteral)
                                    and _rhs.render().strip()
                                        == array_data_inits[_aname].get(_pos)):
                                continue  # redundant — static init sets it
                    if _aname in save_vars_with_init:
                        written.add(_aname)
                # A statement that may write an init variable (call, control
                # flow, READ, ...) disqualifies it from further dedup.
                # Internal-file WRITE (WRITE(buf, ...)) writes its target
                # variable; external WRITE is read-only.
                elif isinstance(s, CppWriteStmt):
                    if s.internal_file:
                        _bname = s.internal_file.split("(")[0].strip().lower()
                        if _bname in save_vars_with_init:
                            written.add(_bname)
                # A statement that may write an init variable (call, control
                # flow, READ, ...) disqualifies it from further dedup.
                # Internal-file WRITE (WRITE(buf, ...)) writes its target
                # variable; external WRITE is read-only.  A DECLARATION or a
                # declaration's own lowering companion (a `resize`/
                # `resize_each`/`set_lbound` method call on one of this
                # unit's declared objects) writes nothing else: it is part
                # of the prologue, not executable code.  Treating it as an
                # opaque write would poison the whole dedup for the unit —
                # every SAVE variable's entry-time re-seed then survives and
                # the object is reset on every call
                # (gap_save_reseed_after_lowering_companion; in MYSTRAN's
                # BD_MAT8 the surviving `subr_name = "BD_MAT8"` also broke
                # the CONTAINS lambda insertion scan).
                elif self._is_decl_lowering_companion(s, decl_names):
                    pass
                elif not isinstance(s, CppVarDecl):
                    written.update(save_vars_with_init)
                new_body.append(s)
        return new_body

    @staticmethod
    def _is_decl_lowering_companion(stmt: Any,
                                    decl_names: Set[str]) -> bool:
        """True for a statement that belongs to a declaration's prologue.

        A declaration is not always a single statement: lowering emits
        companion statements that fix up run-time properties of the object
        it introduces —

          * ``v.resize(<len>)`` / ``v.resize_each(<len>)`` — the length of
            an automatic-length ``CHARACTER`` object, fixed at procedure
            entry;
          * ``v.set_lbound(<dim>, <lb>)`` — a non-default lower bound.

        Each targets an object DECLARED IN THIS BODY (that is what makes it
        a companion rather than a real call) and mutates only that object.
        Two consumers need exactly this notion and must agree on it: the
        SAVE redundant-assignment dedup (such a statement does not write
        any other variable, so it must not poison the dedup) and the
        CONTAINS lambda insertion scan (the lambda must be placed after the
        whole prologue, companions included, or the host objects the lambda
        captures are not yet declared).
        """
        from src.cpp_ir.expressions import CppVariableRef as _VarRef
        if not isinstance(stmt, CppExprStmt):
            return False
        eo = getattr(stmt, 'expr_obj', None)
        if not isinstance(eo, CppMethodCall):
            return False
        # The METHOD is what makes the statement a companion: it fixes a
        # property the declaration could not state in C++.  Keying on the
        # target alone made EVERY method call on a body-declared object look
        # like prologue — ``b.bind_from(ptr())`` was scanned past, so the
        # CONTAINS lambda it names was inserted AFTER it and the call
        # referenced an undeclared name (measured: gap_dg_class_result_6).
        if eo.method not in _DECL_COMPANION_METHODS:
            return False
        target = getattr(eo, 'target', None)
        if not isinstance(target, _VarRef):
            return False
        return target.name.lower() in decl_names

    def _prologue_insert_pos(self, body: List[CppStatement],
                             stop_names: Optional[Set[str]] = None
                             ) -> int:
        """Index just past the unit body's PROLOGUE — the one placement rule.

        Everything a declaration can expand into is prologue, and only
        prologue; the first genuinely executable statement ends the scan.
        That set is:

          * declarations (``CppVarDecl``);
          * COMMON bind statements (``CppF2CCommonBind``);
          * declaration-lowering companions — the ``resize``/``resize_each``/
            ``set_lbound`` call that fixes a property a declaration cannot
            state in C++ (``_is_decl_lowering_companion``);
          * a declaration's own initializer restated as an assignment
            (``is_decl_init`` provenance — ``_decl_append_init`` recorded
            where it came from), wherever that storage lives: a SAVE'd local
            hoisted to a file-scope static, a COMMON member, or a body
            object whose declaration kept the initializer as well;
          * an assignment whose target storage is declared NOWHERE in this
            body (file-scope SAVE static / COMMON / EQUIVALENCE carrier),
            which can only be such a restatement — a body-declared name's
            assignment is executable code and ends the scan.

        Two placements read this rule and must not answer it differently:

          * the CONTAINS lambda declarations, which must come after the whole
            prologue (they capture host objects, so the host declarations
            have to precede them) — see ``_unit_functions``;
          * the DATA statements, which initialize their objects before the
            first executable statement (F2018 5.6.3) and therefore land at
            this same point — see ``_lower_hir_body``.  A designator whose
            base object's declaration sits inside the prologue (after
            another declaration's initializer restatement) was placed BEFORE
            its own declaration, which does not compile (measured:
            gap_dg_pr86322_3's ``data x%j%i/k/`` emitted ``x.j.i = &k;``
            above ``b x;``).

        *stop_names* are names whose presence in a declaration's INITIALIZER
        forbids placing anything after that declaration: the initializer is
        the only declaration of them (the CONTAINS lambdas), so a statement
        emitted in front of it would name an identifier not yet declared.

        The returned position is just past the last DECLARATION of the
        prologue (a COMMON bind declares no host object but is prologue
        storage, so it counts too).  A companion or an initializer
        restatement is passed over — the scan keeps looking for later
        declarations — but it does NOT move the insertion point: its own
        arguments may name a CONTAINS child, whose lambda must be declared
        before it, so nothing may be spliced in after it on its account.
        """
        from src.cpp_ir.transform import _ASSIGN_OP as _assign_op
        stop = stop_names or set()
        decl_names = {s.name.lower() for s in body
                      if isinstance(s, CppVarDecl)}
        insert_pos = 0
        for i, s in enumerate(body):
            if isinstance(s, CppVarDecl):
                if _cpp_expr_names(s.init_expr, stop):
                    break
                insert_pos = i + 1
                continue
            if isinstance(s, CppExprStmt):
                eo = getattr(s, 'expr_obj', None)
                if isinstance(eo, CppF2CCommonBind):
                    insert_pos = i + 1
                    continue
                if self._is_decl_lowering_companion(s, decl_names):
                    continue  # declaration-lowering companion initializer
                # A declaration's initializer restated in the body carries
                # ``is_decl_init`` provenance whatever its TARGET SHAPE is: a
                # whole-object assignment (``k = 42``), and a component
                # default the struct definition could not state
                # (``u%dpc => i0`` → ``u.dpc = &i0;``).  The provenance is
                # recorded where the statement was emitted from the same
                # declaration, so it is the authority — never the shape.
                if getattr(s, 'is_decl_init', False):
                    continue
                if (isinstance(eo, CppBinaryOp)
                        and eo.op == _assign_op
                        and isinstance(getattr(eo, 'left', None),
                                       CppVariableRef)
                        and str(getattr(eo.left, 'name', '')).lower()
                        not in decl_names):
                    continue  # declaration initializer / prologue assign
            break
        return insert_pos

    def _unit_common_exclusions(self, hu: Any, ctx: PassContext,
                                is_prog: bool, is_mod: bool
                                ) -> Tuple[Set[str], Set[str]]:
        """COMMON member/block names + BLOCK DATA vars excluded from binding."""
        from src.hir.nodes import HirDeclaration as _HirD
        # COMMON member names THIS unit declares (for binding/skip decisions).
        # The per-unit COMMON member view (dims/types) is read from the scoped
        # symbol table inside build_common_bindings.
        unit_common_member_names = set()
        for s in hu.body:
            if isinstance(s, _HirD) and s.var_type == "COMMON":
                for v in s.variables:
                    if v.name:
                        unit_common_member_names.add(v.name.lower())
        # Block names THIS unit references — from the current unit's scope.
        ref_block_names = set()
        for n in ctx.global_symbols.current_scope_keys():
            _s = ctx.global_symbols.lookup_current(n)
            if _s is not None and _s.is_common and _s.common_name:
                ref_block_names.add(_s.common_name.lower())
        # In multi-file BLOCK DATA scenarios, "C++ side" subroutines (EDD
        # convention, see _is_cpp_side_impl) should not bind the last BLOCK
        # DATA-initialized COMMON member as a common_ref.  This matches the
        # old generator behavior where such variables remained as local
        # (zero-initialized) instead of reading from the BLOCK DATA-initialized
        # COMMON storage.
        _exclude_vars: Set[str] = set()
        _bd_inits = ctx.blockdata_inits or []
        _name = hu.name.lower() if hu.name else "unnamed"
        if _bd_inits and _is_cpp_side_impl(_name) and not is_prog and not is_mod:
            for _bd in _bd_inits:
                _cn = _bd.get("common_name", "")
                if _cn.lower() in ref_block_names:
                    _init_vars = _bd.get("vars", [])
                    if _init_vars:
                        _last = _init_vars[-1][0].lower()
                        _exclude_vars.add(_last)
        return unit_common_member_names, _exclude_vars

    def _apply_unit_common(self, hu: Any, ctx: PassContext,
                           body: List[CppStatement],
                           common_blocks: List[CppCommonBlock],
                           param_names: Set[str],
                           unit_common_member_names: Set[str],
                           exclude_vars: Set[str]
                           ) -> Tuple[List[CppStatement], List[CppStatement]]:
        """Build COMMON bindings (early_decls) and defer array decls."""
        common_body, unit_commons, safe_comm_names = _build_common_bindings(
            common_blocks, unit_common_member_names, param_names,
            gs=ctx.global_symbols,
            exclude_vars=exclude_vars,
            default_int_width=ctx.int_width,
            unit_common_order=_collect_unit_common_order(hu.body))
        # A COMMON member's shape is declared at FILE scope (the block is one
        # object shared by every unit), so a PARAMETER named in its extent
        # cannot stay a live reference to a unit-scoped constant — Fortran
        # has no such reference either: `PARAMETER(N=6); COMMON /C/ A(N)`
        # sizes A from 6, exactly as gfortran folds it.  This is NOT covered
        # by the file-scope fold in ``_build_file_storage``: the binding is a
        # BODY declaration, not a file-scope global.
        _cpv = _param_values_for_unit(ctx, hu)
        if _cpv:
            # The fold is declaration-shaped and ORDER-PRESERVING: the
            # binding list is mostly CppVarDecls but may carry a non-declaration
            # statement, and the emitted declaration order must not change
            # (reordering the COMMON member declarations perturbs the dedup
            # downstream).  Each element is folded or passed through in place.
            common_body = [
                _fold_param_extents_in_decl(_d, _cpv)
                if isinstance(_d, CppVarDecl) else _d
                for _d in common_body]
        # Remove body-declared CppVarDecls that overlap with COMMON member
        # names (COMMON section already declares them).
        body = [s for s in body
                if not (isinstance(s, CppVarDecl)
                        and s.name.lower() in (safe_comm_names - param_names))]
        # Move COMMON bindings to early_decls (emitted as a group, before the
        # void* dereference block).  Array-parameter views may reference COMMON
        # variables in their extents, so the bindings must precede the derefs.
        early_decls = common_body
        _remaining: List[CppStatement] = []
        for _s in body:
            _ctype = getattr(_s, 'type', None)
            if (isinstance(_s, CppVarDecl) and isinstance(_ctype, CppArrayType)
                    and any(_ext in safe_comm_names
                            for _ext in _ctype.extents)):
                early_decls.append(_s)
            else:
                _remaining.append(_s)
        return _remaining, early_decls

    def _finish_unit_body(self, ctx: PassContext,
                          body: List[CppStatement],
                          shared_var_names: Set[str],
                          f2c_assign_vars: Set[str],
                          file_static_vars: List[CppGlobalVar],
                          equiv_static_inited: Optional[Set[str]] = None,
                          body_static_vars: Optional[Set[str]] = None
                          ) -> List[CppStatement]:
        """Deduplicate, add ASSIGN tracking vars, and apply DATA inits."""
        from src.cpp_ir.transform import (dedup_cpp_var_decls, apply_data_inits,
                                          insert_assign_tracking_var)
        # Deduplicate CppVarDecls (may come from both implicit_decls and the
        # lowered body).  SAVE-hoisted variables live at file scope
        # (shared_var_names) — seed the dedup set with them so nested
        # duplicate declarations (e.g. a DO loop variable declared inside an
        # enclosing loop body) are also removed.  Fortran has no block
        # scoping: every reference must bind to the single function/file-scoped
        # variable, never a shadowing block-local.
        body = dedup_cpp_var_decls(body, {n.lower() for n in shared_var_names})
        _body_static = {n.lower() for n in (body_static_vars or set())}
        # ── ASSIGN tracking variable declarations ──
        # ifort -i8 stores the label code directly in the variable (no tracking var).
        use_label_codes = ctx.fortran_compiler == "ifort" and ctx.int_width == 8
        if f2c_assign_vars and not use_label_codes:
            for var_name in sorted(f2c_assign_vars):
                # The tracking var mirrors the ASSIGN'd variable's storage:
                # when that variable is SAVE'd (explicit SAVE, DATA, or
                # -fno-automatic) it was hoisted to file scope above, so the
                # assigned label must live there too or it is lost between
                # calls (gap_assigned_goto_save).  Otherwise keep it local.
                assign_var = f"_f2c_assign_{var_name}"
                # The tracking var mirrors the HOST variable's storage, wherever
                # that is: file scope (a unit with ENTRY) or a function-local
                # static.  A plain local would reset the assigned label every
                # call, so a resuming `GO TO ICONT, (...)` matches no case and
                # falls through (gap_assigned_goto_save).
                hoisted_var = (var_name in shared_var_names
                               or _safe_ident(var_name) in shared_var_names)
                body_saved = (var_name in _body_static
                              or _safe_ident(var_name) in _body_static)
                already_file = any(gv.name == assign_var
                                   for gv in file_static_vars)
                if body_saved and not hoisted_var:
                    body = insert_assign_tracking_var(body, var_name,
                                                      is_static=True)
                elif hoisted_var:
                    # Mirror the host variable's file-scope storage; a
                    # tracking var hoisted by an earlier unit in this file
                    # is shared storage — reference it, never shadow it with
                    # a fresh local.
                    if not already_file:
                        file_static_vars.append(CppGlobalVar(
                            name=assign_var,
                            type=CppFundamentalType(
                                F2C_INTEGER_CTOR, ctx.int_width),
                            is_static=True,
                            init="{0}",
                        ))
                else:
                    body = insert_assign_tracking_var(body, var_name)
        local_data_inits = ctx._local_data_inits or {}
        if local_data_inits:
            def _is_commontype(t: Any) -> bool:
                return isinstance(t, CppTemplateType) and t.kind == KIND_COMMON_REF
            body = apply_data_inits(body, local_data_inits, _is_commontype,
                                    static_data_inited=equiv_static_inited)
        # EQUIV array members whose DATA was baked into the shared storage
        # carrier's static initializer: drop the entry-time element
        # assignments — otherwise they reset the SAVE state on every call.
        body = self._strip_equiv_array_data_assignments(
            ctx, body, equiv_static_inited)
        # Apply DATA initializers to SAVE static variables (hoisted to
        # file_static_vars).  For array types with non-trivial inits (function
        # calls like f2c::hollerith), don't set file-scope init — let the body
        # assignment handle it.
        if file_static_vars:
            from src.cpp_ir.cpp_types import CppArrayType as _CppArrType
            array_data_inits = (ctx._array_data_inits or {}) \
                .get(self._current_unit_name, {})
            for fsv in file_static_vars:
                # SAVE array with DATA values: build a full compile-time
                # initializer list so the DATA initialization runs once at
                # program start instead of at every function entry (which
                # would destroy the SAVE state across calls).  Only arrays
                # hoisted by THIS unit (in shared_var_names) get this unit's
                # DATA values — a same-named array hoisted by an earlier unit
                # must keep that unit's initializer.
                if (fsv.name.lower() in shared_var_names
                        and isinstance(fsv.type, _CppArrType)
                        and fsv.name.lower() in array_data_inits):
                    init_list = self._build_array_static_init(
                        fsv.name.lower(), fsv.type, array_data_inits)
                    if init_list is not None:
                        fsv.init = init_list
                    continue
                dinit = local_data_inits.get(fsv.name.lower())
                if dinit is not None:
                    if isinstance(fsv.type, _CppArrType) \
                            and '(' in dinit.lstrip():
                        continue
                    fsv.init = dinit
        return body

    def _strip_equiv_array_data_assignments(self, ctx: PassContext,
                                            body: List[CppStatement],
                                            equiv_static_inited: Any
                                            ) -> List[CppStatement]:
        """Drop EQUIV array-member DATA assignments already static-inited.

        ``_apply_array_primary_data_inits`` bakes an array member's DATA
        values into the shared storage carrier's compile-time initializer and
        records the member name in ``equiv_static_inited``.  The entry-time
        element assignments (``frlast(1) = ...; frlast(2) = ...``) must then
        be dropped — they would otherwise reset the SAVE state on every call.
        Mirrors the SAVE-array dedup in ``_strip_save_assignments``, but keyed
        on the EQUIV member set instead of the SAVE-hoist set.  Only
        assignments whose right side still equals the collected DATA value
        are removed, so genuine runtime writes (e.g. inside an IF block) are
        never touched.
        """
        if not equiv_static_inited:
            return body
        array_data_inits = (ctx._array_data_inits or {}) \
            .get(self._current_unit_name, {})
        if not array_data_inits:
            return body
        from src.cpp_ir.expressions import CppLiteral
        from src.cpp_ir.transform import _ASSIGN_OP
        written: set = set()
        new_body: List[CppStatement] = []
        for s in body:
            eo = getattr(s, 'expr_obj', None)
            _ecall = getattr(eo, 'left', None)
            if (isinstance(s, CppExprStmt)
                    and isinstance(eo, CppBinaryOp)
                    and eo.op == _ASSIGN_OP
                    and isinstance(_ecall, CppFunctionCall)):
                _aname = _ecall.name.lower()
                if (_aname in equiv_static_inited
                        and _aname in array_data_inits
                        and _aname not in written):
                    _gs_sym = ctx.global_symbols.get(_aname)
                    _cpp_t = _gs_sym.cpp_type if _gs_sym else None
                    _rhs = eo.right
                    # Array-specific authority: a non-array type is not this
                    # case (see the SAVE-side twin above).
                    if isinstance(_cpp_t, CppArrayType):
                        _pos = self._data_flat_pos_from_call(_ecall, _cpp_t)
                        if (_pos is not None
                                and isinstance(_rhs, CppLiteral)
                                and _rhs.render().strip()
                                    == array_data_inits[_aname].get(_pos)):
                            continue  # static init already sets this element
                    written.add(_aname)
                new_body.append(s)
            else:
                new_body.append(s)
        return new_body

    @staticmethod
    def _array_result_view_init(atype: CppArrayType) -> str:
        """View-init for an array-valued function's result variable.

        The result buffer is recovered from the hidden FIRST ABI argument
        (``f2c::result_data`` — gfortran descriptor / ifort data-ptr slot),
        then wrapped in the same ``f2c::arr`` view the rest of the body
        writes through.
        """
        from src.abi.types import type_to_string as _emit_type
        from src.type_mapping import array_result_data_name as _rdn
        # Derive the hidden result param's void* name from the ABI authority
        # (param_void_ptr_name) so a rename in hidden_ret_params can never
        # drift from the body view.
        from src.abi.calling import param_void_ptr_name as _pvn
        from src.cpp_ir.nodes import CppParam as _CP
        from src.cpp_ir.cpp_types import CppFundamentalType as _CFT
        _result_ptr = _pvn(_CP(name="_f2c_array_result_",
                               type=_CFT("void", 0), is_void_ptr=True))
        _elem_type = _emit_type(atype.element_type)
        _rank = len(atype.extents)
        _dim_str = ', '.join(str(e) for e in atype.extents)
        _lbs = atype.lower_bounds or ["1"] * _rank
        _lb_str = ', '.join(str(e) for e in _lbs)
        return (
            f"{arr_type_name(_elem_type, _rank)}"
            f"({_rdn(_elem_type, _rank)}({_result_ptr}), "
            f"std::array<int, {_rank}>{{{_dim_str}}}, "
            f"std::array<int, {_rank}>{{{_lb_str}}})"
        )

    def _apply_array_result_view(self, body: List[CppStatement],
                                 is_array_ret: bool) -> List[CppStatement]:
        """Array-valued function: replace result var with a hidden-param view."""
        if not (is_array_ret and self._array_result_name):
            return body
        _res_name = self._array_result_name
        # The result variable's C++ identifier is the symbol's ``cpp_name``:
        # a result named after its own function (``function tagged(str)``,
        # whose result variable is also ``tagged``) is escaped to ``tagged_``
        # because the lambda's identifier takes the plain spelling.  The
        # reference side already maps the name through it, so the view must
        # carry the same one or two declarations appear (measured: the body
        # wrote ``tagged_`` while the view stayed an unfilled ``tagged``).
        _res_sym = self._ctx.global_symbols.get(_res_name)
        _res_ident = (getattr(_res_sym, 'cpp_name', '') or _res_name)
        from src.cpp_ir.cpp_types import CppArrayType as _ArrT
        _view_decl: Optional[CppVarDecl] = None
        _new_body: List[CppStatement] = []
        for _s in body:
            if isinstance(_s, CppVarDecl) \
                    and _s.name.lower() in (_res_name, _res_ident.lower()):
                if isinstance(_s.type, _ArrT) and _s.type.owning_descriptor:
                    # An ALLOCATABLE result IS the descriptor the caller
                    # handed over: the callee ALLOCATEs that object
                    # (F2018 9.7.1.2 — the result variable is unallocated on
                    # entry), and the caller keeps the storage.  So the body
                    # binds it BY REFERENCE rather than declaring a fresh
                    # descriptor of its own — a local one would take the
                    # allocation with it when the function returned.
                    _view_decl = CppVarDecl(
                        name=_s.name,
                        type=CppReferenceType(pointee_type=_s.type),
                        init_expr=CppLiteral(
                            value=self._array_result_descriptor_ref(_s.type)))
                    _new_body.append(_view_decl)
                elif isinstance(_s.type, _ArrT):
                    _view_decl = CppVarDecl(
                        name=_s.name, type=_s.type,
                        init_expr=CppLiteral(
                            value=self._array_result_view_init(_s.type)))
                    _new_body.append(_view_decl)
                else:
                    _new_body.append(_s)
            else:
                _new_body.append(_s)
        if _view_decl is None:
            # No RESULT clause: the function-name declaration is skipped by
            # _decl_should_skip, so the view declaration must be inserted.
            # The defining-side shape (ctx.array_result_shapes) is the
            # authority for element type + extents.
            _shape = (self._ctx.array_result_shapes or {}).get(_res_name)
            if isinstance(_shape, _ArrT) and _shape.owning_descriptor:
                _new_body.insert(0, CppVarDecl(
                    name=_res_ident,
                    type=CppReferenceType(pointee_type=_shape),
                    init_expr=CppLiteral(
                        value=self._array_result_descriptor_ref(_shape))))
            elif isinstance(_shape, _ArrT):
                _new_body.insert(0, CppVarDecl(
                    name=_res_ident, type=_shape,
                    init_expr=CppLiteral(
                        value=self._array_result_view_init(_shape))))
                _view_decl = cast(CppVarDecl, _new_body[0])
        if _view_decl is not None:
            _def_init = self._result_element_default_init(_view_decl.type)
            if _def_init is not None:
                # The result variable is DEFAULT-INITIALIZED on entry to the
                # function (F2018 8.5.9 / 7.5.3.2 for a derived type with
                # default initialization), and a result whose storage is the
                # caller's buffer — the array-result ABI — gets that
                # initialization here: the view construction above only
                # ALIASES the buffer, so without this the elements keep
                # whatever the caller happened to hold.  Measured on
                # gap_dg_derived_result_5: ``empty_ilist()`` must yield
                # ``count = 42`` (the component default), and
                # ``make_list(i)`` must leave the elements it does not write
                # at 42 as well.
                #
                # The broadcast is ``arr``'s own scalar assignment, so it
                # writes every element of the view (buffer included) without
                # a second storage rule.
                _idx = _new_body.index(_view_decl) + 1
                _new_body.insert(_idx, CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=_view_decl.name),
                    op=" = ", right=_def_init)))
        return _new_body

    @staticmethod
    def _array_result_descriptor_ref(atype: CppArrayType) -> str:
        """Reference-init for an ALLOCATABLE array result.

        The whole point of the DESCRIPTOR form is that the object outlives
        the call: the callee allocates it and the caller reads the storage.
        So the body binds the hidden FIRST ABI argument — which is that
        descriptor's ADDRESS, not a data pointer — by reference, and every
        body statement then acts on the caller's own object.
        """
        from src.abi.calling import param_void_ptr_name as _pvn
        from src.abi.types import type_to_string as _emit_type
        from src.cpp_ir.nodes import CppParam as _CP
        from src.cpp_ir.cpp_types import CppFundamentalType as _CFT
        _result_ptr = _pvn(_CP(name="_f2c_array_result_",
                               type=_CFT("void", 0), is_void_ptr=True))
        return (f"*static_cast<{_emit_type(atype)}*>({_result_ptr})")

    def _result_element_default_init(self, atype: Any) -> Optional[CppExpression]:
        """The default-initialized element of an array result, or None.

        A derived type with DEFAULT INITIALIZATION states it on its
        components (``INTEGER :: count = 42``), and the struct definition
        carries exactly those defaults (``CppStructMember.init`` /
        ``init_expr``, read here from ``ctx.struct_defs`` — the same
        declaration authority the constructor binder uses).  A type with NO
        defaulted component is left alone: Fortran gives its components no
        value, and writing zeros would be a decision the standard does not
        make.
        """
        from src.cpp_ir.cpp_types import (CppArrayType as _ArrT2,
                                          CppNamedType as _Named)
        if not isinstance(atype, _ArrT2):
            return None
        elem = atype.element_type
        if not isinstance(elem, _Named):
            return None
        for file_defs in list((self._ctx.struct_defs or {}).values()) + \
                list((self._ctx.external_struct_defs or {}).values()):
            for sd in file_defs:
                if sd.name.lower() != elem.name.lower():
                    continue
                if any(m.init is not None or m.init_expr is not None
                       for m in sd.members):
                    return CppAggregateInit(type_name=elem.name)
        return None

    def _build_unit_signature(self, hu: Any, ctx: PassContext,
                              body: List[CppStatement], name: str,
                              is_func: bool, is_prog: bool,
                              has_alt_return: bool, is_array_ret: bool
                              ) -> Tuple[List[CppParam], CppType, str, List[CppStatement]]:
        """Build params, return type, and finish the body's tail.

        Returns (params, ret_type, func_name, body).
        """
        # An ARRAY-valued result is delivered through the hidden result SLOT
        # (the array ABI), so its ELEMENT type being an assumed-length
        # CHARACTER does not add the scalar CHARACTER-return buffer+length
        # parameters: that pair belongs to the scalar-return ABI only, and
        # adding it here shifted the whole slot list against a call site that
        # passes the array result (measured: ``too few arguments to
        # ..._tagged(void*, f2c_i4, void*, void*, f2c_i4)``).  The fact that
        # decides it is the result's RANK — the same authority
        # ``ArrayResultPass`` read to set ``is_array_ret`` — not the
        # deferred-length element type, which both ABIs share.
        is_assumed_char_ret = _is_assumed_char_return(hu, is_func) \
            and not is_array_ret
        # The lowering context carring this unit's lowering state.  The
        # unit_hir signature helpers take it as their ``LowerContext`` (that
        # is what they read: the USE-import table, the symbol table, the call
        # arg counts, the int width); it is built fresh from the current pass
        # state rather than served from the per-unit cache because
        # ``hidden_ret_params`` → ``finalize_params`` mutates the context's
        # params/counter view while this unit is current.
        lctx = self._fresh_lower_ctx()
        is_deferred_char_ret = _is_deferred_char_return(hu, is_func)
        params = _build_unit_params(
            hu, lctx, has_alt_return,
            own_module_vars=getattr(self, '_own_module_vars', {}) or {})
        params = _hidden_ret_params(
            lctx, params, name, is_array_ret, is_assumed_char_ret,
            is_deferred_char_ret)
        ret_type, func_name = _unit_signature(
            hu, lctx, name, is_func, is_prog, has_alt_return,
            is_array_ret, is_assumed_char_ret)
        body, ret_type = self._lower_contains_lambdas(hu, ctx, body, ret_type)
        body = _unit_trailing_return(
            body, name, is_func, is_array_ret, is_assumed_char_ret,
            has_alt_return)
        return params, ret_type, func_name, body

    def _unit_functions(self, hu: Any, ctx: PassContext, func_name: str,
                        ret_type: CppType, params: List[CppParam],
                        early_decls: List[CppStatement],
                        body: List[CppStatement], is_prog: bool,
                        declared: Dict[str, CppType],
                        common_blocks: List[CppCommonBlock],
                        equiv_groups: List[list],
                        file_static_vars: List[CppGlobalVar],
                        file_id: str) -> List[CppFunction]:
        """Wrap the lowered unit in CppFunction(s), appending ENTRY points."""
        functions = [CppFunction(
            name=func_name,
            return_type=ret_type,
            params=params,
            early_decls=early_decls,
            body=body,
            is_program=is_prog,
            is_bind_c=bool(hu.is_bind_c),
            source_file=file_id,
            source_unit=(hu.name or "").lower(),
        )]
        # ── ENTRY points ──
        if hu.entries:
            from src.lowering.entry_hir import lower_entry
            for entry in hu.entries:
                entry_func = lower_entry(self, hu, entry, ctx, declared,
                                         common_blocks, equiv_groups,
                                         file_static_vars, file_id)
                if entry_func:
                    functions.append(entry_func)
        return functions

    def _bind_module_aliases(self, hu: Any, ctx: PassContext,
                             body: List[CppStatement],
                             host_unit_name: str = "") -> List[CppStatement]:
        """Bind USE-imported cross-file module variables to local aliases.

        A USE-imported module variable whose defining module lives in a
        different translation unit (or stays native Fortran) is referenced
        through the Fortran-mangled linker symbol ``F2C_ABI_MODULE(mod, name)``.
        Per the referencing convention, each such variable is bound once at
        the top of the unit body as ``auto &local = F2C_ABI_MODULE(mod, orig);``
        and every reference in the body is rewritten to the local alias —
        the alias names the exact storage the defining module provides,
        whether scalar storage, a native-Fortran array descriptor, or a flat
        C array.

        ``external_module_use`` is the single authority for cross-file module
        imports (ModuleUsePass records converted cross-file modules and
        external native modules alike); PARAMETER constants are excluded —
        Fortran inlines them at every use site and emits no link symbol, so
        they never receive an alias.

        Each unit binds its OWN imports only.  A CONTAINS child's own-USE
        imports are bound here when the child body is lowered (see
        ``_lower_one_contained``); host-import references the child sees via
        host association need no child-side binding — the host's own
        ``_bind_refs`` walk descends recursively into the child lambda and
        rewrites those references to the host-scope aliases (captured by the
        child's ``[&]`` lambda), so every import is bound exactly once at the
        unit that declares the USE.

        ``host_unit_name`` (non-empty only for a CONTAINS child) names the
        child's host.  An own-USE import that re-imports the SAME
        ``(module, orig)`` the host already imports must NOT be bound in the
        child: host association (F2018 8.4.2) already makes the host's
        single alias visible inside the child lambda, and the host's
        recursive ``_bind_refs`` walk would otherwise rewrite the child's
        alias initializer ``F2C_ABI_MODULE(mod, x)`` to the host alias ``x``,
        producing the self-initialization ``auto x = x;`` → 'use of x before
        deduction of auto' (gap_host_child_shared_use_var).  The child's
        references then fall through to the host-scope alias via the host's
        walk, exactly like plain host association.
        """
        from src.cpp_ir.transform import bind_module_aliases as _bind_refs
        from src.cpp_ir.expressions import CppVariableRef
        from src.cpp_ir.cpp_types import CppFundamentalType
        ext_use = ctx.external_module_use or {}
        unit_key = (hu.file_id, hu.name.lower())
        imports = dict(ext_use.get(unit_key, {}))
        if host_unit_name:
            # Skip imports the host binds: (module, orig) pairs present in
            # the host unit's own USE imports (host's local spelling may
            # differ via USE-rename — the alias the child ends up referencing
            # is the host's, so only the pair matters).
            host_imports = ext_use.get((hu.file_id, host_unit_name), {}) or {}
            host_keys = set()
            for _h_local, _h_info in host_imports.items():
                if _h_info is None:
                    continue
                _h_mod = _h_info.get("module")
                if _h_mod:
                    host_keys.add((_h_mod, _h_info.get("name") or _h_local))
            imports = {
                local: info for local, info in imports.items()
                if (info.get("module"), info.get("name") or local)
                not in host_keys}
        bindings: dict = {}
        alias_decls: List[CppStatement] = []
        for local, info in imports.items():
            if info is None or info.get("is_parameter"):
                continue  # PARAMETER — inlined literal, no link symbol
            cpp_type = info.get("cpp_type")
            if cpp_type is None or is_void_cpp_type(cpp_type):
                continue
            orig = info.get("name") or local
            module = info.get("module")
            if not module:
                continue
            # The alias is declared as ``auto &<alias> = ...`` and every
            # reference is rewritten to it.  CppVarDecl emits ``name`` raw
            # while the rewritten refs render ``safe_name`` (safe_ident), so
            # both must carry the escaped spelling — otherwise a USE-imported
            # variable whose Fortran name is a C++ keyword (e.g. TEMPLATE)
            # declares ``auto &template`` and fails to compile
            # (gap: DEALLOCATE_TEMPLATE).
            local = _safe_ident(local)
            bindings[(module, orig)] = local
            alias_decls.append(CppVarDecl(
                name=local, type=CppFundamentalType("auto", 0),
                init_expr=CppVariableRef(name=orig, module_name=module)))
        if not alias_decls:
            return body
        _bind_refs(body, bindings)
        return alias_decls + list(body)

    def _lower_hir_unit_full(self, hu: Any, ctx: PassContext,
                             equiv_groups: List[list],
                             common_blocks: List[CppCommonBlock],
                             file_static_vars: List[CppGlobalVar],
                             file_id: str = "",
                             source_path: str = "",
                             ) -> List[CppFunction]:
        """Convert a HirUnit to one or more CppFunctions.

        Handles EQUIVALENCE aliases, COMMON refs, and ENTRY points.
        Returns a list of CppFunctions (multiple if unit has ENTRY points).
        """
        from src.hir.nodes import HirUnitKind
        name = hu.name.lower() if hu.name else "unnamed"
        is_func = hu.kind == HirUnitKind.FUNCTION
        is_prog = hu.kind == HirUnitKind.PROGRAM
        # A SUBMODULE is lowered with the same machinery (a specification
        # part of module entities + CONTAINS module procedures); only the
        # USE-facing passes may treat the two differently.
        is_mod = hu.is_module_scope
        if is_mod:
            return self._lower_module_body(hu, ctx, file_static_vars,
                                           common_blocks)

        declared: Dict[str, CppType] = {}
        has_alt_return, unit_implicit = self._enter_unit_context(
            hu, ctx, declared, file_id, name, is_func, is_prog, is_mod)

        body, f2c_assign_vars, is_array_ret = self._build_unit_main_body(
            hu, ctx, declared, name, is_func, is_mod, common_blocks,
            unit_implicit)
        body, early_decls = self._finalize_unit_body(
            hu, ctx, declared, body, f2c_assign_vars, is_array_ret,
            equiv_groups, common_blocks, file_static_vars, is_prog, is_mod)

        params, ret_type, func_name, body = self._build_unit_signature(
            hu, ctx, body, name, is_func, is_prog, has_alt_return,
            is_array_ret)
        # The unit's OWN PARAMETER constants — emitted into ``early_decls``
        # so they precede the void*-dereference block.  An array's shape is
        # recovered THERE (``std::array<int,1>{nums_size}`` from the dummy's
        # declared extent), so a constant used in a bound must already be
        # declared — putting these in the body would leave the shape
        # referencing a name declared below it (dynamic_parameters_1).
        # Widened to the CppStatement prologue list it is appended to (the
        # declarations ARE CppStatements; the narrower CppVarDecl return type
        # of the producer is what list invariance rejects).
        unit_params: List[CppStatement] = list(
            self._build_unit_param_decls(ctx, hu))
        # A PARAMETER's initializer may lower through the expression form of
        # a lowering temporary (an elemental expansion's array operand is
        # registered on ``pending_char_ret``), and that list belongs to the
        # unit's PROLOGUE — the same place these declarations go.  The body
        # lowerer opens its own scope and drops whatever it inherited, so an
        # entry registered here was declared nowhere while the initializer
        # named it (measured: gap_dg_index_6's
        # ``integer, parameter :: i2(*) = index(s1, s2, back=[...])``).
        from src.lowering.expr_hir import _char_ret_prelude as _crp
        _lctx = self._build_lower_ctx()
        if _lctx.pending_char_ret:
            unit_params = list(_crp(_lctx.pending_char_ret)) + unit_params
            _lctx.pending_char_ret = []
        if unit_params:
            # ``early_decls`` is the CppStatement prologue list (PARAMETER
            # consts + COMMON binds + deferred array decls); the new
            # declaration list is spliced in, not merged by element type.
            early_decls = list(early_decls) + unit_params
        body = self._bind_module_aliases(hu, ctx, body)
        return self._unit_functions(
            hu, ctx, func_name, ret_type, params, early_decls, body, is_prog,
            declared, common_blocks, equiv_groups, file_static_vars, file_id)

    def _lower_hir_body(self, body_stmts: List[Any], hu: Any,
                        ctx: PassContext,
                        declared: Dict[str, CppType]) -> List[CppStatement]:
        """Lower a list of HirStmt to CppStatement list."""
        from src.hir.nodes import HirDataStmt, HirOmpDirective, HirCppDirective
        from src.lowering.expr_hir import _char_ret_prelude

        result: List[CppStatement] = []
        data_stmts: List[CppStatement] = []
        #: Pragmas whose statement has not been lowered yet — see the same
        #: buffer, and the rule that places them, in `stmt_hir._lower_body`
        #: and `stmt_hir.attach_omp_directive`.
        pending_omp: List[CppStatement] = []

        for stmt in body_stmts:
            is_data = isinstance(stmt, HirDataStmt)
            r = self._lower_hir_stmt(stmt, hu, ctx, declared)
            # Flush pending char-ret materializations for THIS statement.
            # Re-fetch the LowerContext (a ctx switch can invalidate it).
            lctx = self._build_lower_ctx()
            if lctx.pending_char_ret:
                result.extend(_char_ret_prelude(lctx.pending_char_ret))
                lctx.pending_char_ret = []
                # The materialized-character temps are emitted here, so the
                # node → buffer map that points at them ends with them (same
                # scope: see LowerContext.char_ret_call_memo).
                lctx.char_ret_call_memo.clear()
            if r:
                items = r if isinstance(r, list) else [r]
                if isinstance(stmt, HirOmpDirective):
                    pending_omp.extend(items)
                    continue
                if isinstance(stmt, HirCppDirective):
                    # A cpp directive is a MARKER, not the statement a
                    # pending OpenMP directive applies to — it passes
                    # THROUGH the buffer (see the same branch in
                    # `stmt_hir._lower_body` for the measured case).
                    result.extend(items)
                    continue
                if pending_omp:
                    items = attach_omp_directive(pending_omp, items)
                    pending_omp = []
                if is_data:
                    data_stmts.extend(items)
                else:
                    result.extend(items)

        result.extend(pending_omp)
        # A directive whose Fortran name the mapping table does not know is
        # EMITTED (dropping it would delete a parallelism requirement) and
        # reported here, because lowering has no diagnostic channel.
        for payload in unmapped_omp_directives(result):
            self._dc.warning(
                'W_OMP_UNMAPPED',
                f'unrecognised OpenMP directive emitted verbatim as '
                f'"#pragma omp {payload}"',
                SourceLocation(file=str(getattr(hu, "source_file", "") or '')))

        # Insert DATA initializations after the unit's prologue (before any
        # executable statement, F2018 5.6.3).  "Where the prologue ends" is
        # ``_prologue_insert_pos`` — the ONE rule the CONTAINS lambda
        # placement reads too — so a declaration's initializer restatement
        # (``k = 42`` for ``integer, save :: k = 42``) is passed over and a
        # designator's own base object, declared after it, is still ahead of
        # the DATA statement that initializes it.
        if data_stmts:
            insert_pos = self._prologue_insert_pos(result)
            result[insert_pos:insert_pos] = data_stmts

        # ── Finalization of the unit's local objects ──
        # F2018 9.7.3.2: when a local object's scope ends, each finalizable
        # object is finalized.  This is the ONE scope boundary the lowering
        # has (a unit body and a CONTAINS child body both arrive here), so
        # the calls are appended once, after every executable statement and
        # before the implicit return.
        result.extend(_scope_exit_finalization(
            hu, self._build_lower_ctx(), _lower_call))
        # ...and on ENTRY, the INTENT(OUT) dummies become undefined and are
        # finalized before any executable statement runs (F2018 8.5.10 /
        # 9.7.3.2).  Prepended: an entry action precedes the body.  A
        # derived-type dummy is additionally given the partial definition
        # 8.5.10 mandates (default-initialized components defined,
        # allocatable components deallocated) — those actions run before the
        # finalization of the same dummy.
        entry = _entry_finalization(hu, self._build_lower_ctx(), _lower_call)
        # An INTENT(OUT) dummy of a type with default initialization is then
        # DEFINED with that default — after the finalization above, since the
        # value becoming undefined is what triggers the final call.  Lowered
        # through the ordinary statement path so it reaches the same
        # reference/ABI authority every other assignment does.
        # An ALLOCATABLE component is DEALLOCATED as well (F2018 8.5.10:
        # it becomes unallocated), which the whole-object ``T{}`` assignment
        # cannot express — a default member initializer runs only at
        # construction, not on assignment.  ``intent_hir`` states those
        # per-component actions from the same declaration tables.
        init_cpp: List[CppStatement] = list(_entry_initialization(
            hu, self._build_lower_ctx()))
        for init_stmt in _entry_default_init(hu, self._build_lower_ctx()):
            lowered = self._lower_hir_stmt(init_stmt, hu, ctx, declared)
            if lowered:
                init_cpp.extend(lowered if isinstance(lowered, list)
                                else [lowered])
        entry = list(entry) + init_cpp
        if entry:
            result = list(entry) + result

        return result

    def _lower_hir_stmt(self, stmt: Any, hu: Any, ctx: PassContext,
                        declared: Dict[str, CppType]) -> Optional[Any]:
        """Lower a single HirStmt — delegates to stmt_hir.lower_stmt."""
        from src.hir.nodes import (HirContinue, HirFormat, HirDataStmt)

        # ── Label handling (shared DO terminal dedup) ──
        if stmt.label:
            shared_labels: Set[int] = getattr(
                self, '_shared_terminal_labels', set())
            is_continue = isinstance(stmt, HirContinue)
            if stmt.label in shared_labels and not is_continue:
                inner = self._lower_hir_stmt(stmt, hu, ctx, declared)
                return inner
            if isinstance(stmt, HirFormat):
                return None
            lbl_stmt = CppLabel(label=stmt.label)
            # Clear label before recursion to prevent infinite loop
            saved_label = stmt.label
            stmt.label = 0
            inner = self._lower_hir_stmt(stmt, hu, ctx, declared)
            stmt.label = saved_label
            if inner:
                return [lbl_stmt] + (inner if isinstance(inner, list) else [inner])
            return [lbl_stmt]

        # ── DATA → COMMON collection (Pass concern) ──
        if isinstance(stmt, HirDataStmt):
            self._collect_data_stmt(stmt, hu, ctx)

        # ── Delegate to stmt_hir ──
        # The statement-level FINALIZATION sites (F2018 7.5.6.3) are applied
        # by ``stmt_hir.lower_stmt`` itself, so a statement nested in a DO or
        # IF body gets them too — see ``lowering.final_hir``.
        do_flow_by_key = getattr(self, '_do_flow_by_key', {}) or {}
        lctx = self._build_lower_ctx()
        lowered = _lower_stmt(stmt, hu, lctx, declared,
                              call_lowerer=_lower_call,
                              flow_info=do_flow_by_key)
        return lowered

    def _collect_data_stmt(self, stmt: Any, hu: Any,
                           ctx: PassContext) -> None:
        """Classify DATA pairs and collect COMMON/local DATA per the Pass."""
        from src.hir.nodes import HirUnitKind
        from src.lowering.equiv_hir import is_equiv_group_member
        gs = ctx.global_symbols
        # A statement is "mixed" when it initializes both a COMMON variable
        # and at least one local variable; gfortran's effective COMMON value
        # differs for such statements (see CommonDataInitPass).
        pair_info = []
        for pair in stmt.pairs:
            target_low = pair.target.lower()
            target_base = target_low.split('(')[0] \
                if '(' in target_low else target_low
            tsym = gs.get(target_base)
            is_common = tsym is not None and getattr(tsym, 'is_common', False)
            pair_info.append((pair, target_base, tsym, is_common))
        stmt_mixed = any(not is_common for _, _, _, is_common in pair_info)
        for pair, target_base, tsym, is_common in pair_info:
            if is_common and hu.kind not in \
                    (HirUnitKind.PROGRAM, HirUnitKind.BLOCK_DATA):
                self._collect_common_data(ctx, pair, target_base,
                                          mixed=stmt_mixed)
            elif (not is_common and hu.kind not in
                  (HirUnitKind.BLOCK_DATA, HirUnitKind.MODULE,
                   HirUnitKind.SUBMODULE)
                  and pair.target_substr_lo is None
                  and pair.target_substr_hi is None):
                # ── Scalar DATA init (bare identifier, single value) ──
                if pair.target == target_base and pair.value \
                        and not pair.array_values:
                    # A POINTER object's DATA value is not a value at all:
                    # ``data p / x /`` associates ``p`` with ``x`` (the
                    # same statement as ``p => x``), so it neither
                    # initializes storage nor can be a literal initializer.
                    # Lowering owns it — a static initializer holding the
                    # target's NAME would reference a symbol that may not
                    # even be declared yet (measured:
                    # gap_dg_data_stmt_pointer's ``static scalar_ptr p = x``
                    # emitted above ``static f2c_r4 x = 42``).
                    if tsym is not None and not tsym.is_array \
                            and getattr(tsym, 'is_f90_pointer', False):
                        continue
                    lctx = self._build_lower_ctx()
                    val_cpp = lower_expr(pair.value, lctx)
                    if val_cpp is not None:
                        # EQUIVALENCE group member: the DATA value is ALSO
                        # collected for the shared _f2c_equiv_* buffer
                        # (equiv_data_inits), where emit_equiv_aliases may
                        # apply it as a compile-time static initializer.
                        # Static init keeps the value present even when only
                        # an ENTRY of the unit is called — the parent body
                        # carrying the runtime assignment never runs then.
                        if is_equiv_group_member(
                                self._current_unit_equiv_groups(ctx),
                                target_base):
                            ctx._equiv_data_inits[target_base] = \
                                val_cpp.render()
                        data_key = tsym.cpp_name if tsym and tsym.cpp_name \
                            else target_base
                        ctx._local_data_inits[data_key] = val_cpp.render()
                # ── Array DATA init (whole-array value list or element
                # target) — collect element values so SAVE-hoisted arrays
                # can be statically initialized instead of being reset at
                # every function entry (SAVE semantics under
                # -fno-automatic / gfortran default). ──
                elif tsym is not None \
                        and isinstance(tsym.cpp_type, CppArrayType):
                    collected = self._collect_array_data_pair(
                        pair, target_base, tsym.cpp_type)
                    if collected is not None:
                        ctx._array_data_inits.setdefault(
                            self._current_unit_name, {}
                        ).setdefault(target_base, {}).update(collected)
                        # EQUIVALENCE member: also collect the value list for
                        # the shared-storage static-init path, so a cross-type
                        # member (e.g. REAL array aliasing an INTEGER primary)
                        # initializes the storage carrier once instead of as a
                        # per-call write that resets the implicit SAVE state.
                        if (pair.array_values
                                and is_equiv_group_member(
                                    self._current_unit_equiv_groups(ctx),
                                    target_base)):
                            ctx._equiv_data_inits[target_base] = [
                                collected[i] for i in sorted(collected)
                            ]

    def _collect_array_data_pair(self, pair: Any, target_base: str,
                                 cpp_type: CppArrayType
                                 ) -> Optional[Dict[int, str]]:
        """Collect one array-DATA pair as {0-based flat position: value}.

        Works for any rank: the ``f2c::arr`` dims+initializer-list
        constructor (runtime/array_v2.h) fills the flat column-major
        storage from the value list, so multi-dim arrays are exactly
        represented as a compile-time static initializer.

        Returns None when the array cannot be expressed as a compile-time
        static initializer (symbolic extent / function-call values like
        Hollerith) — the caller then keeps the entry-time element
        assignments unchanged.
        """
        if not cpp_type.extents:
            return None
        for e in cpp_type.extents:
            if _try_int(e) is None:
                return None  # symbolic extent — no compile-time known size
        lctx = self._build_lower_ctx()
        out: Dict[int, str] = {}
        if pair.array_values:
            # Consecutive values fill the array from its lower bound, in
            # column-major storage order (Fortran DATA semantics).
            for i, av in enumerate(pair.array_values):
                if av is None:
                    continue
                val_cpp = lower_expr(av, lctx)
                if val_cpp is None:
                    return None
                if isinstance(val_cpp, CppFunctionCall):
                    return None  # function-call value — keep body assignment
                out[i] = val_cpp.render()
            return out
        # Discrete element target: "arr(k)" or "arr(i,j)".
        if '(' not in pair.target or pair.value is None:
            return None
        inner = pair.target[pair.target.index('(') + 1:
                            pair.target.rindex(')')]
        idx_strs = [s.strip() for s in inner.split(',')]
        pos = self._data_flat_pos(idx_strs, cpp_type)
        if pos is None:
            return None
        val_cpp = lower_expr(pair.value, lctx)
        if val_cpp is None:
            return None
        if isinstance(val_cpp, CppFunctionCall):
            return None
        out[pos] = val_cpp.render()
        return out

    @staticmethod
    def _data_flat_pos(idx_strs: List[str],
                       cpp_type: CppArrayType) -> Optional[int]:
        """0-based storage position of a DATA element target.

        Two forms are accepted:
          - single index ``arr(k)``: flat storage access (the runtime
            ``operator()(int)`` treats a 1-arg call as flat for any rank),
          - full multi-dim index ``arr(i,j,...)``: column-major flat
            position ``(i-lb0) + dim0*(j-lb1) + ...``.
        """
        n = len(idx_strs)
        if n == 0:
            return None
        # Flat access: arr(k) — valid for any rank.
        if n == 1:
            k = _try_int(idx_strs[0])
            if k is None:
                return None
            lb = 1
            if cpp_type.lower_bounds:
                lbi = _try_int(cpp_type.lower_bounds[0])
                if lbi is not None:
                    lb = lbi
            return k - lb
        # Full multi-dim index.
        if n != len(cpp_type.extents):
            return None
        flat = 0
        stride = 1
        for d in range(n):
            k = _try_int(idx_strs[d])
            if k is None:
                return None
            lb = 1
            if cpp_type.lower_bounds and d < len(cpp_type.lower_bounds):
                lbi = _try_int(cpp_type.lower_bounds[d])
                if lbi is not None:
                    lb = lbi
            flat += (k - lb) * stride
            ext = _try_int(cpp_type.extents[d])
            if ext is None:
                return None
            stride *= ext
        return flat

    @classmethod
    def _data_flat_pos_from_call(cls, fcall: Any,
                                 cpp_type: CppArrayType
                                 ) -> Optional[int]:
        """0-based flat storage position of a lowered ``arr(k)`` call target."""
        args = list(fcall.args or [])
        idx_strs = []
        for a in args:
            if isinstance(a, CppLiteral):
                idx_strs.append(a.value.strip())
            else:
                return None
        return cls._data_flat_pos(idx_strs, cpp_type)

    @staticmethod
    def _build_array_static_init(name: str, cpp_type: CppArrayType,
                                 array_data_inits: Dict[str, Any]
                                 ) -> Optional[str]:
        """Full initializer-list string for a SAVE array's static init.

        ``array_data_inits`` is the per-unit map (array name →
        {flat position: value}).  Delegates to the shared CppIR helper
        (``src/cpp_ir/transform.build_array_static_init_list``) so the
        SAVE-array path and the EQUIVALENCE member path build identical
        initializers.
        """
        from src.cpp_ir.transform import build_array_static_init_list
        return build_array_static_init_list(
            cpp_type, array_data_inits.get(name, {}))

    def _collect_common_data(self, ctx: PassContext, pair: Any,
                             target_base: str,
                             mixed: bool = False) -> None:
        """Collect COMMON DATA init for emission in main().

        Stores ALL values per COMMON variable in order (1st DATA = idx 0),
        each tagged with whether its DATA statement also initialized local
        (non-COMMON) variables ("mixed").  CommonDataInitPass selects the
        compiler-appropriate entry:
          gfortran → idx 0 when all entries are pure (COMMON-only, block-data
                     style); otherwise idx -1 (last DATA wins)
          ifort    → idx -1 (last DATA wins, default)
        """
        from collections import defaultdict
        common_data = ctx._common_data_init
        if common_data is None:
            ctx._common_data_init = defaultdict(list)
            common_data = ctx._common_data_init
        # Handle both scalar and array DATA (array_values for aggregate init)
        array_vals = getattr(pair, 'array_values', None) or []
        if array_vals:
            val_strs = []
            for v in array_vals:
                vs = expr_to_str(v, self._build_lower_ctx())
                if vs:
                    val_strs.append(vs)
            if val_strs:
                common_data[target_base].append(("{" + ", ".join(val_strs) + "}", mixed))
        else:
            val_str = expr_to_str(pair.value, self._build_lower_ctx())
            if val_str:
                common_data[target_base].append((val_str, mixed))
