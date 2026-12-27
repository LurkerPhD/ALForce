"""
CppIR expression nodes.

Replace raw C++ string building in ``CppExprStmt`` with typed expression
objects.  Each node has a ``render(emit_type_fn)`` method that produces
the C++ source text, given a type-to-string emitter function.
"""

from dataclasses import dataclass, field, fields as dataclass_fields
from typing import Optional, Callable, List, Any, TYPE_CHECKING, TypeGuard

from alforce.abi.names import (
    F2C_ARG_WRAPPER,
    default_int_type_name, default_logical_type_name,
    default_real_type_name, logical_literal_name,
    F2C_DOUBLE_CTOR,
)
from alforce.abi.target import DEFAULT_TARGET
from alforce.intrinsics import runtime_name as _runtime_name
from alforce.abi.names import (as_logical_fn_name, range_type_name,
                           open_section_arg)


if TYPE_CHECKING:
    from alforce.cpp_ir.cpp_types import CppType


# Type-to-string callable used by render()
EmitTypeFn = Callable[['CppType'], str]


# ── How an ELEMENT of a character array is subscripted ──────────────
#
# Four paths reach an element substring — read/write × single/multi index —
# and they must agree, or one statement addresses two different elements.
# The form is a property of the base's DECLARED TYPE, so it is carried as a
# value on the node rather than re-derived from booleans at each call site.
# The two container families are genuinely different:
#
#   OP_CALL — the base defines ``operator()`` and CARRIES its own lower
#             bound, so a bare ``a(i)`` is correct for ANY declared bound.
#             ``f2c::arr<T,N>`` (operator() subtracts ``_lb``) and
#             ``f2c::fortran_array`` (1-based descriptor).
#   FLAT    — the base has NO ``operator()`` at all, so the element is a
#             flat C-array subscript that must subtract the bound itself.
#             ``f2c::fstring_view`` (the assumed-length slice ABI, where
#             ``operator()`` is a 1-based CHARACTER index returning
#             ``char`` while ``[]`` is the 0-based element access), a
#             fixed-size derived-type member ``T m[N]``, and an
#             external-module explicit-shape array ``extern T n[N]``.
#
# Spelled as values, not booleans: a caller that forgets to set one gets the
# default (``OP_CALL``), and the *container* decides — which is the whole
# point.  Making them distinct strings (rather than True/False) is what lets
# the emitter's branches be read as the container families they are.
OP_CALL = "op_call"
FLAT = "flat"


@dataclass
class CppExpression:
    """Base for all C++ expressions.
    
    from semantic analysis, for use in type-aware code generation.
    """
    source_loc: Any = None  # SourceLocation of the originating Fortran expr

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        """Render this expression to C++ source text."""
        raise NotImplementedError


class CppNamedBase(CppExpression):
    """A reference node with a *named* base that may be module-mangled.

    Every node that renders an identifier — a variable, array, substring or
    slice reference — carries ``name`` and ``module_name``, and shares the
    one rule for turning them into text: a USE-imported cross-file module
    variable is referenced through its module-mangled linker symbol,
    everything else renders as the local spelling.

    That rule used to sit on ``CppExpression``, where ``self.module_name``
    and ``self.name`` do not exist — the two attributes are per-reference
    facts, not per-expression ones (a ``CppLiteral`` has neither).  Declaring
    them here states the contract the six reference nodes actually satisfy;
    each subclass declares both as real dataclass fields.
    """

    @property
    def name(self) -> str:
        raise NotImplementedError

    @property
    def module_name(self) -> str:
        raise NotImplementedError

    def _named_base(self, fallback: str) -> str:
        """The identifier a named reference renders under.

        A USE-imported cross-file module variable is referenced through its
        module-mangled linker symbol; everything else renders as the local
        spelling.  *fallback* is passed in rather than derived here because
        it genuinely differs by reference class — a keyword-escaped
        ``safe_name`` where the class precomputes one, the raw ``name``
        (already escaped by its own ``__post_init__``) where it does not.
        Deriving it here would silently change one of the two.
        """
        if self.module_name:
            return DEFAULT_TARGET.module_symbol(self.module_name, self.name)
        return fallback

    def reference_base(self) -> str:
        """The base identifier this reference renders for its named object.

        The same rule every ``render`` uses, exposed structurally so lowering
        can ask "which named objects does this expression reference?" without
        matching on rendered text.
        """
        return self._named_base(getattr(self, "safe_name", "") or self.name)


@dataclass
class CppLiteral(CppExpression):
    """A literal value (number, string, etc.)"""
    value: str = ""
    lit_type: str = ""
    # True when the written value ALREADY states its Fortran type — the
    # lowering emitted ``f2c_i4(16)`` for ``16_4``, an explicitly-kind-ed
    # literal.  Consumers that would otherwise re-type a literal to the
    # BUILD's default width (unformatted I/O widens a bare C++ ``int`` so the
    # record layout matches the compiler's default INTEGER) must not: the
    # kind the source wrote outranks the build default.  Measured:
    # ``write (10) 16_4, 1_4`` under --int8 emitted
    # ``f2c_i8(f2c_i4(16))`` — 4-byte items written as 8, so a truncated
    # unformatted file read back without error (gap_dg_unf_read_corrupted_1).
    explicit_type: bool = False

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        return self.value


@dataclass
class CppVariableRef(CppNamedBase):
    """Reference to a variable by name.

    ``safe_name`` is precomputed in ``__post_init__`` so that
    ``render()`` does not call ``safe_ident`` on every invocation
    (architecture audit N-7).
    """
    name: str = ""
    safe_name: str = ""
    module_name: str = ""                # parent module (non-empty → F2C_ABI_MODULE)

    def __post_init__(self) -> None:
        if not self.safe_name:
            from alforce.abi.mangle import safe_ident
            self.safe_name = safe_ident(self.name)

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        return self._named_base(self.safe_name)


@dataclass
class CppVoidPtrRef(CppExpression):
    """(void*)&var — void-pointer reference for ABI."""
    name: str = ""

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        return f"(void*)&{self.name}"


@dataclass
class CppPtrDeref(CppExpression):
    """(*static_cast<T*>(ptr)) — dereference a typed pointer from void*.

    Used for OPTIONAL parameters: preserves the void* for PRESENT()
    checks while enabling type-safe dereference when the value is needed.

    The parentheses are part of the spelling, not decoration: an OPTIONAL
    dummy is dereferenced at each USE SITE (the prologue cannot, because the
    pointer may be null), so this node is routinely the TARGET of a
    following postfix operator — ``x%member``, ``x(i)``.  ``C++`` binds
    ``.``/``[]``/``()`` tighter than ``*``, so an unparenthesized
    ``*static_cast<T*>(_p_x).member`` parses as ``*(cast(...).member)`` and
    g++ rejects it ("request for member in ... which is of pointer type").
    A deref whose operand is a cast can never be a primary expression, so
    the parens are correct by construction for every consumer.
    """
    ptr_name: str = ""       # void* pointer name (e.g. "_p_y")
    target_type: str = ""    # C++ type (e.g. "f2c_real")

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        return f"(*static_cast<{self.target_type}*>({self.ptr_name}))"


@dataclass
class CppF2CArg(CppExpression):
    """f2c_arg(expr) — ABI argument wrapper for literals/expressions.

    ``int_width`` / ``real_width`` are the widths of the file being emitted.
    The widening below names a type as TEXT, so it must be told the width —
    the name is explicit (``f2c_i8``, not a runtime alias whose width a
    build-time macro would pick).
    """
    inner: Optional[CppExpression] = None
    int_width: int = 4
    real_width: int = 4

    def widened_inner(self) -> Optional[CppExpression]:
        """Return ``self.inner`` widened to the translation unit's Fortran ABI scalar type.

        Bare C++ integer/logical/real/double literals and relational ``bool``
        expressions have C++ built-in widths (e.g. 4-byte ``int`` or 1-byte
        ``bool``) that do not match ``-i8`` / ``-r8`` or canonical LOGICAL
        patterns when their address crosses the ``void*`` Fortran ABI.
        """
        if self.inner is None:
            return None
        # Widen a pure integer-literal expression to the file's INTEGER type
        # so the ABI temporary has the right width — a bare C++ literal is
        # int (4 bytes) even when the Fortran default INTEGER is 8.  Integer
        # literals are the only C++ built-in-int operands in generated code;
        # any variable or function operand is already f2c_*-typed.
        if self._is_integer_literal_expr(self.inner):
            return CppFunctionCall(name=default_int_type_name(self.int_width), args=[self.inner])
        # LOGICAL literals lower to C++ bool (1 byte).  A BARE literal becomes
        # the runtime's named constant (F2C_TRUE4 / F2C_FALSE4), a named static
        # object rather than a temporary: it is what the callee receives by
        # address, and it carries the target compiler's canonical .TRUE.
        # pattern, so it agrees with every .TRUE. the runtime's own operators
        # build.  Widening to the file's LOGICAL type instead (``f2c_l4(true)``)
        # produced a value that only agreed with the width, not with the rest
        # of the type; a COMPOSITE literal expression (``.NOT..TRUE.``) still
        # goes through the constructor, which now also yields the canonical
        # pattern.
        if self._is_logical_literal_expr(self.inner):
            if self._is_bare_logical_literal(self.inner):
                return CppLiteral(
                    value=logical_literal_name(self.int_width, self.inner.value == "true"),
                    lit_type="OTHER",
                )
            return CppFunctionCall(name=default_logical_type_name(self.int_width), args=[self.inner])
        # A RELATIONAL expression is LOGICAL in Fortran but ``bool`` (1 byte)
        # in C++.  The runtime defines ``f2c_l4``'s ``==``/``&&``/``||`` only
        # for LOGICAL operands, so a comparison of INTEGER (or REAL, or
        # CHARACTER) operands goes through C++'s BUILT-IN operator and yields
        # a plain ``bool``.  ``f2c_arg`` then hands the callee the address of
        # a 1-byte object while the callee's ABI deref block reads a 4-byte
        # ``f2c_l4`` — the high bytes are stack garbage, so ``.FALSE.`` comes
        # out ``.TRUE.``.
        if self._is_relational_expr(self.inner):
            return CppFunctionCall(name=default_logical_type_name(self.int_width), args=[self.inner])
        # DOUBLE PRECISION literals lower to a bare C++ double literal; widen
        # to f2c_r8 so the ABI temporary matches the Fortran DOUBLE PRECISION
        # dummy's storage (f2c_r8 is always 8 bytes).
        if self._is_double_literal_expr(self.inner):
            return CppFunctionCall(name=F2C_DOUBLE_CTOR, args=[self.inner])
        if self._is_float_literal_expr(self.inner):
            return CppFunctionCall(name=default_real_type_name(self.real_width), args=[self.inner])
        return self.inner

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        widened = self.widened_inner()
        widened_str = widened.render(emit_type) if widened is not None else ""
        return f"{F2C_ARG_WRAPPER}({widened_str})"

    @classmethod
    def _is_integer_literal_expr(cls, e: Any) -> bool:
        """True if e is a CppIR expression built solely from integer literals.

        Covers bare literals (5, -5) and arithmetic over them (2 * 5 - 4).
        Once any non-literal operand is involved, the expression's C++ type
        already carries the f2c_* width, so no cast is needed.
        """
        if e is None:
            return False
        if isinstance(e, CppLiteral):
            return cls._is_integer_literal(e.value) and (not e.lit_type or e.lit_type == "INTEGER")
        if isinstance(e, CppUnaryOp):
            return e.op == "-" and cls._is_integer_literal_expr(e.operand)
        if isinstance(e, CppBinaryOp):
            return e.op in (" + ", " - ", " * ", " / ") and \
                cls._is_integer_literal_expr(e.left) and cls._is_integer_literal_expr(e.right)
        if isinstance(e, CppParenExpr):
            return cls._is_integer_literal_expr(e.inner)
        return False

    @classmethod
    def _is_logical_literal_expr(cls, e: Any) -> bool:
        """True if e is a CppIR expression built solely from LOGICAL literals.

        Covers bare literals (true, false) and logical expressions over them
        (!true, true && false).  A ``&&``/``||`` over NON-literals is not
        covered here: whether such an expression needs widening is a WIDTH
        question, and ``_is_relational_expr`` below owns that for every
        expression whose C++ result is a plain ``bool``.
        """
        if e is None:
            return False
        if isinstance(e, CppLiteral):
            return e.lit_type == "LOGICAL" and e.value in ("true", "false")
        if isinstance(e, CppUnaryOp):
            return e.op == "!" and cls._is_logical_literal_expr(e.operand)
        if isinstance(e, CppBinaryOp):
            return e.op in (" && ", " || ") and \
                cls._is_logical_literal_expr(e.left) and cls._is_logical_literal_expr(e.right)
        if isinstance(e, CppParenExpr):
            return cls._is_logical_literal_expr(e.inner)
        return False

    @classmethod
    def _is_bare_logical_literal(cls, e: Any) -> TypeGuard[CppLiteral]:
        """True only for a literal with no operator over it.

        A bare literal maps to a named constant; a composite (``!true``,
        ``true && false``) is built by the runtime's overloads, which apply
        the canonical pattern themselves.

        Declared ``TypeGuard[CppLiteral]`` so the caller may read ``.value``
        off the node it just tested: ``inner`` is Optional on the dataclass,
        and a plain ``bool`` result would leave mypy unable to narrow it.
        """
        return isinstance(e, CppLiteral) and e.lit_type == "LOGICAL"

    # The operators whose C++ result is a plain ``bool`` — NOT an ``f2c_l4``.
    # Every spelling here is one ``_FORTRAN_OP_MAP`` (src/lowering/expr_hir.py)
    # can produce, including the padded form the renderer emits.
    _RELATIONAL_OPS = frozenset({
        " < ", " > ", " <= ", " >= ", " == ", " != ",
    })

    @classmethod
    def _is_relational_expr(cls, e: Any) -> bool:
        """True if e's C++ result is a plain ``bool``, not a 4-byte value.

        Exactly the expressions built from a relational operator: C++
        converts both operands and yields ``bool`` (1 byte).  ``&&``/``||``
        are deliberately absent — for an ``f2c_l4`` operand the runtime's
        overload returns ``f2c_l4``, and ``!x`` likewise.

        An operand that is itself a relational expression is covered by the
        recursion (``(a<b) == (c<d)`` is still a plain ``bool``), and so is a
        parenthesized one.
        """
        if e is None:
            return False
        if isinstance(e, CppBinaryOp) and e.op in cls._RELATIONAL_OPS:
            return True
        if isinstance(e, CppParenExpr):
            return cls._is_relational_expr(e.inner)
        return False

    @staticmethod
    def _is_integer_literal(s: str) -> bool:
        """Check if a string is a bare integer literal."""
        if not s:
            return False
        if s[0] == '-':
            s = s[1:]
        return s.isdigit()

    @staticmethod
    def _is_float_literal(s: str) -> bool:
        """Check if a string is a bare float literal (e.g. 5.0f, 1.5e-10f)."""
        import re
        return bool(re.match(r'^-?\d+\.\d+([eE][+-]?\d+)?f$', s.strip()))

    @classmethod
    def _is_float_literal_expr(cls, e: Any) -> bool:
        """True if e is a bare REAL literal (e.g. 5.0f) or a negated one (-5.0f)."""
        if isinstance(e, CppUnaryOp):
            return e.op == "-" and cls._is_float_literal_expr(e.operand)
        if isinstance(e, CppLiteral):
            return cls._is_float_literal(e.value)
        return False

    @staticmethod
    def _is_double_literal_expr(e: Any) -> bool:
        """True if e is a bare DOUBLE PRECISION literal (CppLiteral with
        lit_type "DOUBLE", e.g. 0.5D0 → CppLiteral("0.5", lit_type="DOUBLE"))
        or a negated one (-0.5D0 → CppUnaryOp("-", ...)).  Negated DOUBLE
        literals lower through CppUnaryOp, so without this the i8 ABI
        temporary would be 8 bytes while the callee reads a 16-byte
        f2c_r8 (high bytes uninitialized — gap_char_substr_out_arg)."""
        if isinstance(e, CppUnaryOp):
            return e.op == "-" and CppF2CArg._is_double_literal_expr(e.operand)
        return isinstance(e, CppLiteral) and e.lit_type == "DOUBLE"


_CPP_BINOP_PRECEDENCE = {
    " * ": 5, " / ": 5,  # multiplicative
    " + ": 6, " - ": 6,  # additive
    " < ": 10, " <= ": 10, " > ": 10, " >= ": 10,  # relational
    " == ": 11, " != ": 11,  # equality
    " && ": 14,  # logical AND
    " || ": 15,  # logical OR
}


@dataclass
class CppBinaryOp(CppExpression):
    """Binary operation: left OP right."""
    left: Optional[CppExpression] = None
    op: str = ""
    right: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        lhs = self._render_child(self.left, emit_type, side="left")
        rhs = self._render_child(self.right, emit_type, side="right")
        return f"{lhs}{self.op}{rhs}"

    def _render_child(self, child: Optional["CppExpression"],
                      emit_type: Optional[EmitTypeFn], side: str) -> str:
        """Render child, wrapping in parens if needed for C++ precedence."""
        if child is None:
            return ""
        text = child.render(emit_type)
        if not isinstance(child, CppBinaryOp):
            return text
        child_prec = _CPP_BINOP_PRECEDENCE.get(child.op, 99)
        my_prec = _CPP_BINOP_PRECEDENCE.get(self.op, 99)
        # Wrap if child has lower precedence (e.g. `-` inside `/`)
        # For right side, also wrap on equal precedence since C++ is
        # left-associative for arithmetic ops.
        if child_prec > my_prec:
            return f"({text})"
        if side == "right" and child_prec == my_prec:
            return f"({text})"
        return text


@dataclass
class CppConditional(CppExpression):
    """C++ conditional expression, preserving the value category of its arms."""
    condition: Optional[CppExpression] = None
    when_true: Optional[CppExpression] = None
    when_false: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        assert self.condition is not None and self.when_true is not None and self.when_false is not None
        return (f"({self.condition.render(emit_type)} ? "
                f"{self.when_true.render(emit_type)} : {self.when_false.render(emit_type)})")


@dataclass
class CppUnaryOp(CppExpression):
    """Unary operation: OP operand."""
    op: str = ""
    operand: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        o = self.operand.render(emit_type) if self.operand else ""
        if self.op == "*" and isinstance(self.operand, (CppStaticCast, CppReinterpretCast, CppConstCast)):
            return f"*{o}"
        if self.op == "&" and isinstance(self.operand, CppVariableRef):
            return f"&{o}"
        return f"{self.op}({o})"


@dataclass
class CppPreprocessorArgArm:
    directive: str
    expr: Optional[CppExpression] = None


@dataclass
class CppPreprocessorArgChoice(CppExpression):
    arms: List[CppPreprocessorArgArm] = field(default_factory=list)
    end_directive: str = "#endif"

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        return _render_arg_choice(self, emit_type, with_comma=False)


def _arg_choice_partial(choice: CppPreprocessorArgChoice) -> bool:
    return any(arm.expr is None or (isinstance(arm.expr, CppPreprocessorArgChoice)
                                    and _arg_choice_partial(arm.expr)) for arm in choice.arms)


def _render_arg_choice(choice: CppPreprocessorArgChoice, emit_type: Optional[EmitTypeFn],
                       *, with_comma: bool) -> str:
    lines = []
    for arm in choice.arms:
        lines.append(arm.directive)
        if isinstance(arm.expr, CppPreprocessorArgChoice):
            lines.append(_render_arg_choice(arm.expr, emit_type, with_comma=with_comma).strip("\n"))
        elif arm.expr is not None:
            lines.append((", " if with_comma else "") + arm.expr.render(emit_type))
    lines.append(choice.end_directive)
    return "\n" + "\n".join(lines) + "\n"


def _render_call_args(args: List[CppExpression], emit_type: Optional[EmitTypeFn]) -> str:
    if not any(isinstance(arg, CppPreprocessorArgChoice) for arg in args):
        return ", ".join(arg.render(emit_type) for arg in args)
    result = ""
    has_previous = False
    for arg in args:
        if isinstance(arg, CppPreprocessorArgChoice) and _arg_choice_partial(arg):
            if not has_previous:
                raise ValueError("conditionally absent call argument requires a preceding argument")
            result += _render_arg_choice(arg, emit_type, with_comma=True)
        else:
            if has_previous:
                result += ", "
            result += arg.render(emit_type)
            has_previous = True
    return result


@dataclass
class CppIifeExpr(CppExpression):
    stmts: List[Any] = field(default_factory=list)
    return_type: Optional['CppType'] = None
    capture: str = "&"

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        from alforce.cpp_ir.emitter import _emit_statement, emit_type as default_emit_type
        render_type = emit_type or default_emit_type
        result_type = " -> " + render_type(self.return_type) if self.return_type else ""
        lines = [f"[{self.capture}](){result_type} {{"]
        for stmt in self.stmts:
            _emit_statement(stmt, lines, 1)
        lines.append("}()")
        return "\n".join(lines)


@dataclass
class CppFunctionCall(CppExpression):
    """Function or subroutine call."""
    name: str = ""
    args: List[CppExpression] = field(default_factory=list)
    is_intrinsic: bool = False

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        return f"{self.name}({_render_call_args(self.args, emit_type)})"


@dataclass
class CppF2CAbiCall(CppExpression):
    """F2C_ABI_PROC(name)(args) or F2C_ABI_MODULE(mod, name)(args) — ABI-mangled function call."""
    name: str = ""
    args: List[CppExpression] = field(default_factory=list)
    mod_name: str = ""                   # parent module name (non-empty → F2C_ABI_MODULE)
    # An EXPLICIT linker symbol, when the call's own name→attribute authority
    # names one the mangling rules do not derive.  The one producer is a
    # procedure DEFINED with the BIND(C) attribute: its definition is emitted
    # under the bare C name (``unit_hir._resolve_return_and_name``), so every
    # reference must spell THAT name rather than a mangled one no translation
    # unit defines.  Empty for every other call, which keeps the mangling
    # authority (``AbiTarget.call_symbol``) the single rule there.
    symbol: str = ""

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        sym = self.symbol or DEFAULT_TARGET.call_symbol(self.name,
                                                        self.mod_name)
        return f"{sym}({_render_call_args(self.args, emit_type)})"


@dataclass
class CppArrayRef(CppNamedBase):
    """Array element reference — ``name(i, j)`` for an array that HAS
    ``operator()``, ``name[i]`` for the containers that do not.

    The converted source is the user-facing interface and carries no explicit
    ``operator[]`` (author's rule, 2026-09-29) — EXCEPT where the container has
    no array-element ``operator()`` to call.  That exception is not a
    judgment call made here: it is the declared type's, stated by
    ``expr_hir.elem_form_of`` (``OP_CALL`` vs ``FLAT``) and carried on
    ``elem_form``.  The one live case is a CHARACTER array, whose element is
    an ``fstring_view``: ``operator[]`` yields the element VIEW while
    ``operator()`` yields a bare ``char&``, so ``()`` is not merely
    unreadable there, it is a type error (R92 regression line).

    ``module_name`` set → the base renders as the Fortran-mangled module
    symbol ``F2C_ABI_MODULE(mod, name)`` (external-module array stored as
    native-Fortran flat data), matching ``CppVariableRef``'s mangling.
    """
    name: str = ""
    module_name: str = ""                # parent module (non-empty → F2C_ABI_MODULE)
    indices: List[CppExpression] = field(default_factory=list)
    # "" / OP_CALL → parentheses; FLAT → brackets (see the class docstring).
    elem_form: str = ""

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        idx_strs = [i.render(emit_type) for i in self.indices]
        base = self._named_base(self.name)
        # Brackets are this node's historical and default form: ``CppArrayRef``
        # is the FLAT subscript (a bare C array, a pointer, or a container with
        # no array-element ``operator()``).  A site that KNOWS the base carries
        # ``operator()`` says so by setting ``elem_form`` from the declared
        # type's answer (``expr_hir.elem_form_of`` -> ``OP_CALL``); only then is
        # the readable ``a(i, j)`` emitted.  Defaulting the other way turned
        # every flat site into a call, which is a type error for the one
        # container where the two forms genuinely differ (an assumed-size
        # CHARACTER array's ``fstring_view``: ``[i]`` is the element view,
        # ``operator()(i)`` a bare ``char&``).
        if self.elem_form == OP_CALL:
            return f"{base}({', '.join(idx_strs)})"
        return f"{base}[{', '.join(idx_strs)}]"


@dataclass


@dataclass
class CppStringLiteral(CppExpression):
    """A C++ string literal with quoted value."""
    value: str = ""

    def interior(self) -> str:
        """The literal's content: ``value`` without its surrounding quotes.

        The delimiters are removed POSITIONALLY — exactly one leading and one
        trailing ``"`` — never with ``str.strip('"')``.  ``value`` is already
        C-escaped, so a literal whose content ends with an escaped quote
        (``"...\\""``) would have that escaped quote eaten by a character-class
        strip, losing the real closing delimiter and leaving a "stray '\\'"
        unterminated literal.
        """
        v = self.value
        if len(v) >= 2 and v.startswith('"') and v.endswith('"'):
            return v[1:-1]
        return v

    def decoded_bytes(self) -> bytes:
        """Decode C++ escape sequences in ``interior()`` into runtime bytes."""
        interior = self.interior()
        out = bytearray()
        idx = 0
        n = len(interior)
        simple_escapes = {
            "a": 0x07,
            "b": 0x08,
            "f": 0x0C,
            "n": 0x0A,
            "r": 0x0D,
            "t": 0x09,
            "v": 0x0B,
            "\\": 0x5C,
            "'": 0x27,
            '"': 0x22,
            "?": 0x3F,
        }
        while idx < n:
            ch = interior[idx]
            if ch != "\\":
                out.extend(ch.encode("utf-8"))
                idx += 1
                continue
            if idx + 1 >= n:
                out.append(0x5C)
                idx += 1
                continue
            nxt = interior[idx + 1]
            if "0" <= nxt <= "7":
                end = min(idx + 4, n)
                j = idx + 2
                while j < end and "0" <= interior[j] <= "7":
                    j += 1
                out.append(int(interior[idx + 1 : j], 8) & 0xFF)
                idx = j
            elif nxt == "x":
                j = idx + 2
                while j < n and interior[j] in "0123456789abcdefABCDEF":
                    j += 1
                if j > idx + 2:
                    out.append(int(interior[idx + 2 : j], 16) & 0xFF)
                else:
                    out.append(ord("x"))
                idx = j
            elif nxt in simple_escapes:
                out.append(simple_escapes[nxt])
                idx += 2
            else:
                out.extend(nxt.encode("utf-8"))
                idx += 2
        return bytes(out)

    def byte_length(self) -> int:
        """Return the runtime byte length of this C++ string literal."""
        return len(self.decoded_bytes())

    def has_embedded_nul(self) -> bool:
        """Return True iff the runtime byte payload contains a NUL byte."""
        return b"\x00" in self.decoded_bytes()

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        return self.value


@dataclass
class CppMemberAccess(CppExpression):
    """Member access: obj.member (Fortran derived type `%`).

    ``indices`` (optional) holds array subscripts applied to the member
    itself: ``obj.member(i, j)`` — the Fortran ``obj%member(i, j)`` form
    (array member of a derived type, e.g. an ALLOCATABLE member array).

    ``via_pointer`` selects ``obj->member`` over ``obj.member``: the target
    is a scalar POINTER/ALLOCATABLE descriptor, and the member belongs to the
    object the descriptor HOLDS.  C++ looks a member up in the object's own
    type before applying any conversion, so ``.`` there is a compile error
    ("has no member named 'stat'") rather than a conversion that silently
    reaches the pointee.  The flag is structured — set from the HIR by the
    lowering, never recovered from rendered text.
    """
    target: Optional[CppExpression] = None
    member: str = ""
    indices: List[CppExpression] = field(default_factory=list)
    via_pointer: bool = False
    is_section: bool = False

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        t = self.target.render(emit_type) if self.target else "/* ? */"
        op = "->" if self.via_pointer else "."
        if self.indices:
            idx_strs = [i.render(emit_type) for i in self.indices]
            return f"{t}{op}{self.member}({', '.join(idx_strs)})"
        return f"{t}{op}{self.member}"


@dataclass
class CppMethodCall(CppExpression):
    """Method call on an object expression: obj.method(args).

    Used for descriptor whole-array assignment (``me.fill(val)``) where the
    callee is a mangled module-variable reference, not a bare identifier.
    """
    target: Optional[CppExpression] = None
    method: str = ""
    args: List[CppExpression] = field(default_factory=list)
    template_args: List[str] = field(default_factory=list)  # obj.method<T>(args)

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        t = self.target.render(emit_type) if self.target else "/* ? */"
        # A member-access target is a POSTFIX-expression in C++: a binary or
        # unary operand must be parenthesized or the operator binds inside the
        # member name's own primary expression — ``a > 0.to_arr()`` parses as
        # ``a > (0.to_arr())``, not ``(a > 0).to_arr()``.  The rule is C++
        # syntax and holds for every method call, so it is stated here once
        # rather than at each lowering site that materializes a value.
        if isinstance(self.target, (CppBinaryOp, CppUnaryOp)):
            t = f"({t})"
        tpl = f"<{', '.join(self.template_args)}>" if self.template_args else ""
        rendered = [a.render(emit_type) for a in self.args]
        return f"{t}.{self.method}{tpl}({', '.join(rendered)})"


@dataclass
class CppSubstringRef(CppNamedBase):
    """Character substring: s.substr(lo, hi) or s.substr_from(lo).

    With indices: arr[i].substr(lo, hi) for a 1-D character array element
    substring (C-style 0-based ``[]``), arr(i, j).substr(lo, hi) for a
    multi-dim element (the runtime ``arr<T,N>`` wrapper only exposes
    ``operator()`` for N >= 2 — the mirror of CppSubstringWrite), or
    arr(i).substr(lo, hi) when ``fortran_style_indices`` is set
    (native-Fortran descriptor arrays expose only 1-based ``operator()``,
    see ``f2c::fortran_array``).
    For array slices: .slice({lo, hi}) or .slice({lo, hi, step}) with stride.
    """
    name: str = ""
    safe_name: str = ""                  # precomputed in __post_init__
    module_name: str = ""                # parent module (non-empty → F2C_ABI_MODULE)
    lo: Optional[CppExpression] = None   # 1-based start index
    hi: Optional[CppExpression] = None   # 1-based end index (None = to end)
    step: Optional[CppExpression] = None  # stride for array section slices
    is_char_array: bool = False          # True → .slice({lo, hi}) instead of .substr
    numeric_slice: bool = False          # True → the sliced base is a NUMERIC /
                                         # logical (non-CHARACTER) 1-D array, so
                                         # the section is a value-section (not a
                                         # character substring).  The runtime 1-D
                                         # ``.slice({lo, hi})`` returns a WRITE-
                                         # handle ``slice_proxy`` that cannot bind
                                         # to consumers requiring ``const
                                         # arr<T,1>&`` (f2c::sum / maxval / ...);
                                         # ``_lower_intrinsic_call`` materializes
                                         # those args with ``.to_arr()``.  audit
                                         # round-13 R13-D4: SUM(A(1:5)) failed to
                                         # compile.
    whole_array: bool = False            # True → the numeric 1-D section reads the
                                         # array's WHOLE declared extent (A(:) /
                                         # A(lb:)), the exact form round-12 emitted
                                         # as the bare array.  Render the bare
                                         # array (zero-copy, the dedicated arr
                                         # read/write/intrinsic overloads) — never
                                         # a .slice() proxy: round-13 D4's blanket
                                         # .slice() for these reads was the +8s
                                         # MYSTRAN regression.  Lowering resolves
                                         # the missing bounds from the declared
                                         # dims before setting this; the renderer
                                         # never fabricates lower/upper bounds.
    indices: List[CppExpression] = field(default_factory=list)  # arr indices for arr(i)(start:end)
    fortran_style_indices: bool = False  # True → arr(i) 1-based operator() (descriptor arrays)
    flat_0based_indices: bool = False    # True → indices is ONE already-flattened
                                         # 0-based column-major subscript (a bare
                                         # C array element) — render arr[idx] with
                                         # no -1 (the lowering did the 1→0 shift)
    #: HOW the base is subscripted for an ELEMENT — the one fact the four
    #: element-substring paths must agree on.  It is a REQUIRED property of
    #: the base's declared type, carried as a value rather than inferred from
    #: flags at each call site, because the previous shape (three independent
    #: booleans a caller had to remember to set) is what let the read path and
    #: the write path disagree, and let a new container silently fall through
    #: to another container's spelling.
    elem_form: str = ""

    base_only: bool = False  # Render the selected character object without taking a substring.
    raw_array_elem: str = ""             # fixed-size member slice: base is a raw
                                         # C array ``T member[N]`` (no .slice()) —
                                         # render f2c::raw_array_slice<T>(base, ...)
    raw_array_lb: str = "1"              # Fortran lower bound of the raw array
                                         # (``dimension(0:9)`` → 0) — the flat
                                         # offset ``base[lo - lb]`` matches the
                                         # scalar-subscript path
    address_mode: bool = False           # True → render the ADDRESS of the
                                         # substring's first character
                                         # (``&s(lo)``) instead of the substring
                                         # value (``s.substr(lo, hi)``).  A
                                         # variable substring is a contiguous
                                         # region of its parent's own storage,
                                         # so the ABI passes it by reference —
                                         # the callee's fstring<N>& deref
                                         # aliases exactly that region (Fortran
                                         # passes variable substrings by
                                         # reference; a temporary copy would
                                         # lose INTENT(OUT) writes).
    single_char: bool = False            # True → render ``s(lo)`` (the runtime
                                         # 1-based fstring::operator() char
                                         # access, no std::string allocation)
                                         # instead of ``s.substr(lo, hi)``.
                                         # Set only by the string-comparison
                                         # lowering for a 1-char substring
                                         # s(J:J) (lo == hi): a length-1
                                         # Fortran substring is exactly the
                                         # J-th char, and comparing two chars
                                         # never needs space-padding.  Never
                                         # set for general (non-comparison)
                                         # substring uses, where a char value
                                         # would not be type-compatible.

    base_expr: Optional[CppExpression] = None  # Arbitrary designator parent
                                               # (e.g. derived-type component
                                               # array element ``d.hdr(1)``).
                                               # When set, ``render()`` uses
                                               # this expression as the prefix
                                               # instead of ``name``/``indices``.

    def __post_init__(self) -> None:
        if self.base_expr is None and not self.safe_name:
            from alforce.abi.mangle import safe_ident
            self.safe_name = safe_ident(self.name)

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        lo_s = self.lo.render(emit_type) if self.lo else "1"
        hi_s = self.hi.render(emit_type) if self.hi else None
        step_s = self.step.render(emit_type) if self.step else None

        if self.base_expr is not None:
            prefix = self.base_expr.render(emit_type)
            if isinstance(self.base_expr, (CppBinaryOp, CppUnaryOp, CppConditional)):
                prefix = f"({prefix})"
        else:
            sn = self._named_base(self.safe_name)
            # Build array index prefix: arr[i][j]... → prefix is "arr[i][j]"
            # (C-style 0-based); fortran_style_indices → arr(i, j) 1-based
            # operator(), matching CppFortranArrayRef for native-Fortran
            # descriptor arrays (f2c::fortran_array has no operator[]).
            prefix = sn
            if self.indices:
                idx_strs = [idx.render(emit_type) for idx in self.indices]
                if self.fortran_style_indices:
                    prefix = f"{sn}({', '.join(idx_strs)})"
                elif self.flat_0based_indices:
                    # Bare external-module C array: the lowering already
                    # flattened the multi-dim indices into one 0-based
                    # column-major subscript — use it as-is.
                    prefix = f"{sn}[{idx_strs[0]}]"
                elif len(self.indices) > 1:
                    # Multi-dim local character array element: the runtime
                    # arr<T,N> wrapper only exposes operator() for N >= 2 — a
                    # chained [] would subscript the ELEMENT type (fstring::operator[]
                    # returns char), so .substr() after it cannot compile.  The
                    # exact mirror of CppSubstringWrite, keeping element substring
                    # READS and WRITES on the same subscripting form.
                    prefix = f"{sn}({', '.join(idx_strs)})"
                elif self.elem_form == FLAT:
                    # The base has NO operator(): an assumed-size character
                    # array dummy (f2c::fstring_view — its ``[i]`` is the 0-based
                    # ELEMENT access while ``operator()(i)`` is a 1-based
                    # character index returning ``char``) or a raw C array
                    # (fixed-size derived-type member / external-module
                    # explicit-shape storage).  Flat ``[i - lb]``, lb from
                    # raw_array_lb.
                    _lb = self.raw_array_lb or "1"
                    c_indices = [f"({s}) - {_lb}" for s in idx_strs]
                    prefix = sn + "".join(f"[{ci}]" for ci in c_indices)
                else:
                    # Fortran index → the array's OWN lower bound.
                    #
                    # The runtime `f2c::arr<T,N>` CARRIES its lbound and its
                    # operator() subtracts it, so `sn(i)` is correct for any
                    # declared bound.  `sn[(i) - 1]` assumed the bound was 1 and
                    # silently read the wrong element otherwise: NASTRAN-95
                    # declares `character(len=80), dimension(11:21) :: ftn`, and
                    # `ftn(15)(1:4) == 'NONE'` was computed from element 5
                    # (index 14 - 1 = 4), so every unit whose name came from the
                    # /funits/ deck was mis-read as its default (T00-00-1A printed
                    # `(NONE )` where the golden has `(t00001a.ftn15 )`).
                    prefix = f"{sn}({', '.join(idx_strs)})"

        if self.base_only:
            return prefix

        if self.is_char_array:
            if self.raw_array_elem:
                # Fixed-size derived-type member / external-module bare C
                # array: raw C array, no .slice().  Slice over the raw
                # storage via the runtime helper (Fortran lower bound lb).
                _raw_slice = _runtime_name("raw_array_slice")
                if lo_s and hi_s:
                    if self.step is not None and not is_one_literal(self.step):
                        return (f"{_raw_slice}<{self.raw_array_elem}>"
                                f"({prefix}, {lo_s}, {hi_s}, {step_s}, "
                                f"{self.raw_array_lb})")
                    return (f"{_raw_slice}<{self.raw_array_elem}>"
                            f"({prefix}, {lo_s}, {hi_s}, 1, "
                            f"{self.raw_array_lb})")
                return prefix
            if self.numeric_slice:
                # Numeric / logical 1-D array SECTION read.  Lowering has
                # already resolved bare-':' and open-end bounds from the
                # array's declared dims, so lo/hi here are authoritative —
                # the renderer never fabricates a "1" lower bound (Root #1
                # uniformity).  Two shapes:
                #  - ``whole_array``: the section IS the whole array (A(:),
                #    A(lb:)) — render the BARE array.  This is round-12's
                #    fast form (zero-copy, the dedicated arr read/write /
                #    intrinsic overloads); round-13 D4's blanket .slice()
                #    here was the MYSTRAN +8s regression.
                #  - otherwise the section is a genuine sub-range and the
                #    .slice() proxy (or .slice_stride() owning arr for a
                #    stride) carries the cutoff.  A bound left None after
                #    lowering is an ELIDED bound and renders as the open-form
                #    tag (f2c::sec::all / upto / from) resolved by the array
                #    itself — never 0: 0 IS a legal Fortran subscript when
                #    lbound <= 0, so Z(-5:0) is a 6-element section.
                if self.whole_array:
                    return prefix
                _nls = self.lo.render(emit_type) if self.lo is not None else None
                _nhs = self.hi.render(emit_type) if self.hi is not None else None
                if self.step is not None and not is_one_literal(self.step):
                    if _nls is None:
                        # Lowering resolves BOTH bounds of a strided section to
                        # a value (a stride cannot ride an open-form tag), so a
                        # None here would be a lowering bug — fail loudly rather
                        # than fabricate a bound.
                        raise ValueError(
                            f"strided section {self.safe_name!r} needs a "
                            f"concrete lower bound, got None")
                    if _nhs is None:
                        raise ValueError(
                            f"strided section {self.safe_name!r} needs a "
                            f"concrete upper bound, got None")
                    # ``{lo, hi, step}`` — the runtime's brace overload
                    # routes a stepped triple to slice_stride (a plain
                    # ``slice`` treats its range as a contiguous run and would
                    # silently take every element between the bounds).  The
                    # section notation keeps the shape the Fortran source has.
                    return f"{prefix}({{{_nls}, {_nhs}, {step_s}}})"
                return f"{prefix}({open_section_arg(_nls, _nhs)})"
            if lo_s and hi_s:
                if self.step is not None and not is_one_literal(self.step):
                    return f"{prefix}.slice_stride({{{lo_s}, {hi_s}, {step_s}}})"
                return f"{prefix}({{{lo_s}, {hi_s}}})"
            return prefix
        if self.address_mode:
            # Address of the substring's first character (1-based).  The
            # substring is a contiguous region of the parent's storage, so
            # ``&s(lo)`` aliases it — the ABI passes variable substrings by
            # reference and the callee's fstring<N>& deref writes the parent.
            return f"&{prefix}({lo_s})"
        if self.single_char:
            # s(J:J) → s(J): runtime 1-based operator() char access (no
            # std::string allocation).  Used by string-comparison lowering.
            return f"{prefix}({lo_s})"
        # A substring is a SECTION, written the way Fortran writes it:
        # ``s(1:3)`` → ``s({1, 3})``.  The runtime's substr_proxy is both
        # readable and writable, so the read and write paths of an assignment
        # spell the same thing.
        #
        # An ELIDED upper bound (``s(3:)``) is NOT a value: it is the owner's
        # own last character, and only the owner knows where that is
        # (compile-time ``N`` for fstring<N>, a runtime value for
        # fstring_view / fstring_dyn / fortran_char).  Resolve it through the
        # owner's ``len()`` — the same authority, and the same spelling, the
        # substring WRITE path already uses (``_lower_simple_substring_assign``
        # and ``_lower_substring_assign``'s element branch both answer
        # ``.len()`` for an elided upper bound).
        #
        # The bound pair cannot carry an in-band marker for "elided": every
        # int IS a legal upper bound, so the runtime's old ``-1`` marker was
        # indistinguishable from a bound that is -1.  ``c(:-1)`` — a
        # zero-length substring — rendered ``c({1, -1})`` and the runtime
        # returned the WHOLE string, and ``s(0:-1) = 'foo'`` wrote the whole
        # string instead of nothing (gfortran.dg pr85521_1 / pr85521_2 /
        # substr_3.f, all four alforce configs).
        if lo_s and hi_s:
            return f"{prefix}({{{lo_s}, {hi_s}}})"
        if lo_s:
            # ``static_cast<int>`` because the braces carry ints: len() is a
            # size_t, and a size_t → int narrowing inside a braced-init-list
            # is ill-formed, not merely lossy (the ABI's string lengths are
            # int-sized by construction — the same quantity the write path
            # passes as a bound).
            return f"{prefix}({{{lo_s}, static_cast<int>({prefix}.len())}})"
        if hi_s:
            return f"{prefix}({{1, {hi_s}}})"
        # Single character access
        return f"{prefix}({lo_s})"


@dataclass
class CppSubstringWrite(CppNamedBase):
    """Substring write: name.write_substr(lo, hi, value).

    The correct way to assign to a substring range (unlike CppSubstringRef
    which is read-only).  Renders as: name.write_substr(lo, hi, value).
    With array indices: arr[i-1].write_substr(lo, hi, value) for a 1D
    character array element, arr(i, j).write_substr(lo, hi, value) for a
    multi-dim element (the runtime ``arr<T,N>`` wrapper only supports
    ``operator()`` for N >= 2), or arr(i).write_substr(lo, hi, value) when
    ``fortran_style_indices`` is set (a USE-imported native-Fortran
    descriptor array exposes only 1-based ``operator()`` — the mirror of
    ``CppSubstringRef``'s same-named flag, so element substring WRITES can
    never diverge from element substring READS on how an imported character
    array is subscripted).  ``module_name`` set → the base renders as the
    Fortran-mangled module symbol (``F2C_ABI_MODULE(mod, name)``).
    """
    name: str = ""
    safe_name: str = ""
    module_name: str = ""                # parent module (non-empty → F2C_ABI_MODULE)
    lo: Optional[CppExpression] = None
    hi: Optional[CppExpression] = None
    value: Optional[CppExpression] = None
    indices: List[CppExpression] = field(default_factory=list)
    fortran_style_indices: bool = False  # True → arr(i) 1-based operator() (descriptor arrays)
    flat_0based_indices: bool = False    # True → indices is ONE already-flattened
                                         # 0-based column-major subscript (a bare
                                         # C array element) — render arr[idx] with
                                         # no -1 (the lowering did the 1→0 shift)
    #: HOW the base is subscripted for an ELEMENT — the one fact the four
    #: element-substring paths must agree on.  It is a REQUIRED property of
    #: the base's declared type, carried as a value rather than inferred from
    #: flags at each call site, because the previous shape (three independent
    #: booleans a caller had to remember to set) is what let the read path and
    #: the write path disagree, and let a new container silently fall through
    #: to another container's spelling.
    elem_form: str = ""

    raw_array_elem: str = ""             # raw C array element substring: base is
                                         # a fixed-size ``T member[N]`` (no
                                         # operator()) — the mirror of
                                         # CppSubstringRef's same-named field
    raw_array_lb: str = "1"              # Fortran lower bound of that raw array

    def __post_init__(self) -> None:
        if not self.safe_name:
            from alforce.abi.mangle import safe_ident
            self.safe_name = safe_ident(self.name)

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        lo_s = self.lo.render(emit_type) if self.lo else "1"
        hi_s = self.hi.render(emit_type) if self.hi else "1"
        val_s = self.value.render(emit_type) if self.value else ""
        base = self._named_base(self.safe_name)
        prefix = base
        if self.indices:
            idx_strs = [idx.render(emit_type) for idx in self.indices]
            if self.elem_form == FLAT and not self.flat_0based_indices:
                # Base has no array-element operator() (an assumed-size
                # CHARACTER array dummy is an f2c::fstring_view, whose ``[i]``
                # is the 0-based element access while ``operator()(i)`` is a
                # 1-based CHARACTER index returning ``char``) — the exact
                # mirror of CppSubstringRef's branch, because both key on the
                # same field with the same value.  This is tested FIRST: the
                # declared type's answer outranks the positional fallbacks
                # below, which is what keeps a read and a write of one element
                # on one spelling.
                _lb = self.raw_array_lb or "1"
                prefix = f"{base}[({idx_strs[0]}) - {_lb}]"
            elif self.fortran_style_indices or len(self.indices) > 1:
                # native-Fortran descriptor (1-based operator()) / multi-dim
                # character array element: the runtime wrappers only expose
                # `operator()` here.
                prefix = f"{base}({', '.join(idx_strs)})"
            elif self.flat_0based_indices:
                # Bare external-module C array: the lowering already
                # flattened the multi-dim indices into one 0-based
                # column-major subscript — use it as-is.
                prefix = f"{base}[{idx_strs[0]}]"
            else:
                # 1D character array element.  The runtime ``arr<T,N>``
                # carries its lower bound and its operator() subtracts it, so
                # ``base(i)`` is correct for ANY declared bound — the exact
                # mirror of CppSubstringRef's read path, which this must stay
                # in lockstep with.  A flat ``base[(i) - 1]`` silently wrote
                # the wrong element for a non-1 bound (`character(len=80),
                # dimension(11:21)`).
                prefix = f"{base}({idx_strs[0]})"
        return f"{prefix}({{{lo_s}, {hi_s}}}) = {val_s}"


@dataclass
class CppSliceRange:
    """One dimension of a Fortran array-section operand.

    Fortran sections take exactly two shapes:
      - ``kind == "range"`` → ``a(lo:hi[:step])`` → runtime
        ``f2c::range{lo, hi[, step]}`` on the ``arr::slice()`` member path;
        the ``raw_array_slice`` parse path reads lo/hi/step directly.
      - ``kind == "index"`` → a fixed scalar subscript ``a(i)``: bare ``i``
        on the mixed ``slice()`` overload (rank-reducing, ``A(K,:)``), and
        lo == hi == i on the all-range / raw paths.

    Lowering builds these; the emitter spells the C++ via
    ``abi.names.range_type_name()`` — no ``f2c::`` strings in lowering.
    """
    kind: str = "range"                  # "range" | "index"
    lo: str = ""
    hi: Optional[str] = None
    step: Optional[str] = None


@dataclass
class CppSliceRef(CppNamedBase):
    """Array slice: name.slice({lo1, hi1}, {lo2, hi2}, ...).

    ``module_name`` set → the base renders as the Fortran-mangled module
    symbol ``F2C_ABI_MODULE(mod, name)`` (USE-imported external-module
    array), matching ``CppVariableRef``'s mangling.

    ``raw_array`` set (element type of a bare C array) → the target has no
    ``.slice()`` member (a USE-imported external-module explicit-shape array
    is flat column-major storage, ``extern T F2C_ABI_MODULE(...)[N]``): the
    emitter renders the runtime flattened slice
    ``f2c::raw_array_slice<T>(base, {extents}, {lbs}, {los}, {his})`` over
    the raw storage instead.  ``raw_extents``/``raw_lower_bounds`` carry the
    per-dimension extents / Fortran lower bounds (``dimension(0:9)`` → 0).

    ``descriptor_slice`` marks a section of a NATIVE-FORTRAN DESCRIPTOR
    (USE-imported ALLOCATABLE/POINTER array).  That section is a
    ``slice_view`` with NO ``data()`` member, so passing it as an actual
    argument needs ``.to_arr()`` to materialize the contiguous temporary the
    Fortran ABI requires (``abi.call_lowering.pack_descriptor_slice``).  The
    marker is set where the SHAPE is known — the ``is_descriptor_view``
    branch of ``expr_hir._lower_array_slice`` — so the pack keys on the
    declaration rather than on ``module_name``, which only ever IMPLIED a
    descriptor while every explicit-shape module array was a bare C array.
    An explicit-shape module array declared ``f2c::farrs`` is not a
    descriptor: its contiguous section is already a non-owning view with
    ``data()``, exactly like a bare array's, and copying it would discard
    the callee's write-back (gap_module_array_slice_out_arg).
    """
    name: str = ""
    safe_name: str = ""                  # precomputed in __post_init__
    slices: List[CppSliceRange] = field(default_factory=list)
    module_name: str = ""                # parent module (non-empty → F2C_ABI_MODULE)
    raw_array: str = ""                  # bare C array element type (no .slice())
    raw_extents: List[str] = field(default_factory=list)  # per-dim extents
    raw_lower_bounds: List[str] = field(default_factory=list)  # per-dim lbs
    descriptor_slice: bool = False       # native-descriptor section → pack on pass

    def __post_init__(self) -> None:
        if not self.safe_name:
            from alforce.abi.mangle import safe_ident
            self.safe_name = safe_ident(self.name)

    def _range_text(self, r: CppSliceRange) -> str:
        """Render one dimension for the ``A({lo,hi})`` member path.

        A section is bare braces (``{lo, hi}``), NOT ``f2c::range{lo, hi}``:
        the subscript is written the way Fortran writes the section, and the
        type name would also defeat the overload — a braced-init-list is not
        deduced, so it binds to the runtime's ``std::initializer_list<int>``
        overloads (see arr::_as_range).
        """
        if r.kind == "index":
            # A fixed subscript stays BARE (``director({1,-1}, gp)``): Fortran
            # writes it bare, and the runtime's mixed (range, int) overloads
            # take it that way.
            return r.lo
        if r.step is not None:
            # A STEPPED section is ``{lo, hi, step}``.  All three must be
            # concrete: an open-form tag cannot carry a stride, and the
            # runtime's brace overload routes a stepped triple to
            # slice_stride (a plain slice() would take the gaps too).
            return f"{{{r.lo}, {r.hi}, {r.step}}}"
        # A bound that lowering left EMPTY is ELIDED and becomes the open-form
        # tag, which replaces the brace pair (``a(f2c::sec::upto(3))``) — the
        # tag cannot ride inside the braces, which carry ints only.  A "0"
        # here is a real subscript, not a marker: the runtime resolves an
        # elided bound against the array's OWN lbound/ubound, and Z(-5:0) is
        # a 6-element section.
        return open_section_arg(r.lo or None, r.hi or None)

    def _range_text_typed(self, r: CppSliceRange) -> str:
        """The typed ``f2c::range{...}`` spelling, for ``.slice(...)`` calls.

        Only the STRIDED path still needs it (see ``render``): a step cannot
        ride the brace notation yet.  A stride also cannot ride an open-form
        tag, so both bounds must be concrete here.
        """
        if r.kind == "index":
            return r.lo
        if not r.lo or not r.hi:
            raise ValueError(
                f"strided section {self.safe_name!r} needs concrete bounds, "
                f"got lo={r.lo!r} hi={r.hi!r} — a stride cannot ride an "
                f"open-form tag")
        inner = f"{r.lo}, {r.hi}"
        if r.step is not None:
            inner += f", {r.step}"
        return f"{range_type_name()}{{{inner}}}"

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        base = self._named_base(self.safe_name)
        if self.raw_array:
            # Bare C array: flattened slice over raw column-major storage.
            _raw = _runtime_name("raw_array_slice")
            los: List[str] = []
            his: List[str] = []
            steps: List[str] = []
            for r in self.slices:
                if r.kind == "index":
                    los.append(r.lo)
                    his.append(r.lo)
                    steps.append("1")
                else:
                    los.append(r.lo)
                    his.append(r.hi if r.hi is not None else r.lo)
                    steps.append(r.step if r.step is not None else "1")
            lbs = self.raw_lower_bounds or (["1"] * len(self.raw_extents))
            return (f"{_raw}<{self.raw_array}>({base}, "
                    f"{{{', '.join(self.raw_extents)}}}, "
                    f"{{{', '.join(lbs)}}}, "
                    f"{{{', '.join(los)}}}, {{{', '.join(his)}}}, "
                    f"{{{', '.join(steps)}}})")
        # One spelling for every section, stepped or not: ``a({1,9,2})`` and
        # ``a({2,3})`` are written the way the Fortran source writes them.
        # The step rides in the braces because the runtime's brace overload
        # routes a stepped triple to slice_stride — a plain slice() treats
        # its range as a contiguous run and would take the gaps too.
        return f"{base}({', '.join(self._range_text(r) for r in self.slices)})"


@dataclass
class CppRowRef(CppNamedBase):
    """2D array row access: name.row(i).

    Writable row proxy — Fortran ``arr(i, :)`` maps to ``arr.row(i)``.
    Runtime ``row_proxy`` supports assignment from initializer list and 1D arrays.
    ``slice_range`` set → a partial-row section write ``arr(i, lo:hi)``
    renders ``arr.row(i, f2c::range{lo, hi[, step]})`` (runtime
    ``range_proxy`` keeps the bounds).

    ``module_name`` is what makes the proxy agree with the declaration: a
    row of an own-module PUBLIC array is DEFINED under the mangled symbol
    (``F2C_ABI_MODULE(mod, var)``), so the base must render through
    ``_named_base`` exactly as every other named reference does.  This node
    and ``CppColRef`` were the only identifier-rendering references deriving
    from bare ``CppExpression``, which is why a module array written as
    ``a(1:2, j)`` emitted ``a.col(j)`` against a declaration named
    ``__m_MOD_a`` — CPP_BUILD_FAIL.
    """
    name: str = ""
    safe_name: str = ""                  # precomputed in __post_init__
    module_name: str = ""                # parent module (non-empty → F2C_ABI_MODULE)
    row_index: Optional[CppExpression] = None
    slice_range: Optional[CppSliceRange] = None

    def __post_init__(self) -> None:
        if not self.safe_name:
            from alforce.abi.mangle import safe_ident
            self.safe_name = safe_ident(self.name)

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        base = self._named_base(self.safe_name)
        idx = self.row_index.render(emit_type) if self.row_index else "1"
        if self.slice_range is not None:
            # An EMPTY bound is ELIDED: the runtime resolves it against THIS
            # array's own extent (``f2c::sec::all`` / ``from`` / ``upto``).
            # Only a strided section needs the typed ``f2c::range{...}``
            # spelling — a stride cannot ride an open-form tag.
            r = self.slice_range
            if r.step is not None:
                return (f"{base}.row({idx}, "
                        f"{range_type_name()}"
                        f"{{{r.lo or 1}, {r.hi or 1}, {r.step}}})")
            return (f"{base}.row({idx}, "
                    f"{open_section_arg(r.lo or None, r.hi or None)})")
        return f"{base}.row({idx})"


@dataclass
class CppColRef(CppNamedBase):
    """2D array column access: name.col(j).

    Writable column proxy — Fortran ``arr(:, j)`` maps to ``arr.col(j)``.
    Runtime ``col_proxy`` supports assignment from initializer list and 1D arrays.
    ``slice_range`` set → a partial-column section write ``arr(lo:hi, j)``
    renders ``arr.col(j, f2c::range{lo, hi[, step]})`` (runtime
    ``range_proxy`` keeps the bounds).

    ``module_name`` — see ``CppRowRef``: the proxy must render the module's
    mangled symbol, not the bare Fortran name.
    """
    name: str = ""
    safe_name: str = ""                  # precomputed in __post_init__
    module_name: str = ""                # parent module (non-empty → F2C_ABI_MODULE)
    col_index: Optional[CppExpression] = None
    slice_range: Optional[CppSliceRange] = None

    def __post_init__(self) -> None:
        if not self.safe_name:
            from alforce.abi.mangle import safe_ident
            self.safe_name = safe_ident(self.name)

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        base = self._named_base(self.safe_name)
        idx = self.col_index.render(emit_type) if self.col_index else "1"
        if self.slice_range is not None:
            # An EMPTY bound is ELIDED: the runtime resolves it against THIS
            # array's own extent (``f2c::sec::all`` / ``from`` / ``upto``).
            # Only a strided section needs the typed ``f2c::range{...}``
            # spelling — a stride cannot ride an open-form tag.
            r = self.slice_range
            if r.step is not None:
                return (f"{base}.col({idx}, "
                        f"{range_type_name()}"
                        f"{{{r.lo or 1}, {r.hi or 1}, {r.step}}})")
            return (f"{base}.col({idx}, "
                    f"{open_section_arg(r.lo or None, r.hi or None)})")
        return f"{base}.col({idx})"


@dataclass
class CppInitializerList(CppExpression):
    """Brace-enclosed initializer: {a, b, c}."""
    elements: List[CppExpression] = field(default_factory=list)

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        vals = [e.render(emit_type) for e in self.elements]
        return "{" + ", ".join(vals) + "}"


@dataclass
class CppAggregateInit(CppExpression):
    """A VALUE of *type_name* built from a braced list: ``T{a, b}``.

    Unlike ``CppInitializerList`` this IS an expression: a bare ``{a, b}``
    may appear only where the surrounding construct supplies the type (a
    declaration's initializer), so emitting one as a call actual produced
    ``f2c_arg({4, 2})``, which does not compile.  Naming the type makes the
    aggregate a prvalue usable anywhere — an argument, a comparison operand,
    an assignment value — and it stays valid in an initializer position.

    C++17 has no parenthesized form for aggregates, so the braces are not
    interchangeable with ``T(a, b)``: the spelling is fixed by the language,
    which is why it is a node here and not an emitter decision.
    """
    type_name: str = ""
    elements: List[CppExpression] = field(default_factory=list)

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        vals = [e.render(emit_type) for e in self.elements]
        return f"{self.type_name}" + "{" + ", ".join(vals) + "}"


def is_zero_init(expr: Optional[CppExpression]) -> bool:
    """True for a trivial empty/zero initializer.

    Structured replacement for render-output text judgments (Invariant 6): the
    original check treated only the empty render (None / empty literal) and
    the single-zero brace-init ``{0}`` as zero.  A plain ``0`` literal
    renders ``"0"`` and is a REAL initializer value (F90
    ``integer :: x = 0``) — it must be preserved, NOT treated as zero-init.
    Match those two exact shapes structurally:
      - None / CppLiteral(value="")  → renders ""
      - CppInitializerList of exactly one ``0`` literal → renders "{0}"
    """
    if expr is None:
        return True
    if isinstance(expr, CppLiteral):
        return expr.value == ""
    if isinstance(expr, CppInitializerList):
        return (len(expr.elements) == 1
                and isinstance(expr.elements[0], CppLiteral)
                and expr.elements[0].value == "0")
    return False


def is_one_literal(expr: Optional[CppExpression]) -> bool:
    """True when *expr* is structurally the literal ``1``.

    Structured replacement for render-output text judgments (Invariant 6): the
    original check compared ``expr.render() != "1"`` to decide whether an
    implied-DO step is the default unity.  Match the shape directly so a
    change to literal rendering (whitespace, type suffix) cannot silently
    flip the judgment.
    """
    return isinstance(expr, CppLiteral) and expr.value == "1"


@dataclass
class CppParenExpr(CppExpression):
    """Parenthesized expression: (expr)."""
    inner: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        inner = self.inner.render(emit_type) if self.inner is not None else ""
        return f"({inner})"


@dataclass
class CppDataRef(CppExpression):
    """.data() — get raw pointer to array/string data."""
    inner: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        inner = self.inner.render(emit_type) if self.inner is not None else ""
        return f"{inner}.data()"


@dataclass
class CppAddrOf(CppExpression):
    """&expr — address-of operator."""
    inner: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        inner = self.inner.render(emit_type) if self.inner is not None else ""
        return f"&{inner}"


@dataclass
class CppReinterpretCast(CppExpression):
    """reinterpret_cast<T>(expr)."""
    target_type: str = "void*"
    inner: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        inner = self.inner.render(emit_type) if self.inner is not None else ""
        return f"reinterpret_cast<{self.target_type}>({inner})"



@dataclass
class CppStaticCast(CppExpression):
    """static_cast<T>(expr) — for user-defined conversion operators."""
    target_type: str = "void"
    inner: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        inner = self.inner.render(emit_type) if self.inner is not None else ""
        return f"static_cast<{self.target_type}>({inner})"


@dataclass
class CppConstCast(CppExpression):
    """const_cast<T>(expr)."""
    target_type: str = "void*"
    inner: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        inner = self.inner.render(emit_type) if self.inner is not None else ""
        return f"const_cast<{self.target_type}>({inner})"


@dataclass
class CppSubscript(CppExpression):
    """target[index] (optionally (target)[index])."""
    target: Optional[CppExpression] = None
    index: Optional[CppExpression] = None
    parenthesize_target: bool = False

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        t = self.target.render(emit_type) if self.target is not None else ""
        i = self.index.render(emit_type) if self.index is not None else ""
        return f"({t})[{i}]" if self.parenthesize_target else f"{t}[{i}]"


@dataclass
class CppIndirectCall(CppExpression):
    """callee(args...) (optionally (callee)(args...))."""
    callee: Optional[CppExpression] = None
    args: List[CppExpression] = field(default_factory=list)
    parenthesize_callee: bool = False

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        c = self.callee.render(emit_type) if self.callee is not None else ""
        rendered_args = _render_call_args(self.args, emit_type)
        return f"({c})({rendered_args})" if self.parenthesize_callee else f"{c}({rendered_args})"



@dataclass
class CppStringLen(CppExpression):
    """.len() — string length (for CHARACTER*(*))."""
    inner: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        inner = self.inner.render(emit_type) if self.inner is not None else ""
        return f"{inner}.len()"


@dataclass
class CppFortranArrayRef(CppNamedBase):
    """Fortran-style array access: name(i, j) using operator().

    Unlike CppArrayRef which uses C++ ``[]`` syntax, this uses ``()``
    because the f2c runtime array wrapper overloads ``operator()``.
    """
    name: str = ""
    safe_name: str = ""                  # precomputed in __post_init__
    module_name: str = ""                # parent module (non-empty → F2C_ABI_MODULE)
    indices: List[CppExpression] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.safe_name:
            from alforce.abi.mangle import safe_ident
            self.safe_name = safe_ident(self.name)

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        idx_strs = [i.render(emit_type) for i in self.indices]
        base = self._named_base(self.safe_name)
        return f"{base}({', '.join(idx_strs)})"


@dataclass
class CppF2CCommonBind(CppExpression):
    """F2C_COMMON(block), member1, member2, ... — COMMON block binding macro."""
    block_name: str = ""
    safe_block: str = ""                 # precomputed in __post_init__
    block_size: int = 0                  # total bytes (for the source comment)
    comment_name: str = ""               # raw Fortran block name (for the comment)
    members: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.safe_block:
            # Strip exactly ONE trailing underscore (the ABI suffix),
            # so F2C_COMMON(x) → common_binder(x_) matches the symbol.
            # NOTE: no safe_ident here — safe_block is a F2C_COMMON macro
            # argument; the macro expands to common_binder(block##_), and
            # the appended '_' already keeps the token clear of C++ keywords
            # and C library globals (class_ / system_ are never reserved).
            name = self.block_name
            if name.endswith('_'):
                name = name[:-1]
            self.safe_block = name
        if not self.comment_name:
            name = self.block_name
            if name.endswith('_'):
                name = name[:-1]
            self.comment_name = name

    def comment(self) -> str:
        """Original Fortran COMMON declaration as a source comment."""
        sz = self.block_size or 8
        return f"// COMMON /{self.comment_name}/ ({sz} bytes)"

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        return f"F2C_COMMON({self.safe_block}), {', '.join(self.members)}"


@dataclass
class CppDeref(CppExpression):
    """*expr — pointer dereference."""
    inner: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        inner = self.inner.render(emit_type) if self.inner is not None else ""
        return f"*{inner}"


@dataclass
class CppPtrAdd(CppExpression):
    """ptr + offset — pointer arithmetic (used for COMMON offset access)."""
    base: Optional[CppExpression] = None
    offset: str = "0"

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        base = self.base.render(emit_type) if self.base is not None else ""
        return f"{base} + {self.offset}"


@dataclass
class CppLambdaExpr(CppExpression):
    """Inline C++ lambda: [&](params) { return body; }.

    Used for f2c::ido() and other cases where a runtime callable
    argument is needed.  Captures by reference (``[&]``) by default.
    """
    capture: str = "&"
    params: List[str] = field(default_factory=list)
    body: Optional[CppExpression] = None
    return_type: str = ""

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        param_str = ", ".join(self.params)
        body_str = self.body.render(emit_type) if self.body else ""
        ret = f" -> {self.return_type}" if self.return_type else ""
        return f"[{self.capture}]({param_str}){ret}{{ return {body_str}; }}"


@dataclass
class CppAsLogical(CppExpression):
    """List-directed logical item tag — ``f2c::as_logical(expr)``.

    LOGICAL*1 / LOGICAL*2 / LOGICAL*16 alias their INTEGER storage type in
    the runtime (int8_t / int16_t / __int128), so a value of one of those
    types is indistinguishable from its INTEGER counterpart and
    list-directed output printed " 1"/" 0".  The emitter wraps exactly
    those items of a list-directed WRITE; the runtime helper (spelled via
    ``abi.names.as_logical_fn_name``, implemented in
    src/runtime/write.h) converts the operand to the bool / f2c_logical
    shape the existing output path already formats as " T"/" F".
    """
    inner: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        inner = self.inner.render(emit_type) if self.inner is not None else ""
        return f"{as_logical_fn_name()}({inner})"


@dataclass
class CppCommaExpr(CppExpression):
    """(a, b) — comma expression (for subroutine ENTRY calls returning void)."""
    left: Optional[CppExpression] = None
    right: Optional[CppExpression] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        lhs = self.left.render(emit_type) if self.left else ""
        rhs = self.right.render(emit_type) if self.right else ""
        return f"({lhs}, {rhs})"


@dataclass
class CppFunctionPtrCall(CppExpression):
    """(*reinterpret_cast<ret(*)(arg_types)>(ptr))(args) — call via function pointer in void* ABI."""
    ptr_name: str = ""          # e.g. "_p_fun"
    return_type: str = "void"   # e.g. "f2c_real"
    n_args: int = 1             # number of void* args in the signature
    call_args: List[CppExpression] = field(default_factory=list)
    # The called address when it is not a bare parameter name: a derived
    # type's procedure-pointer component (``test%test(error)``).  Preferred
    # over ``ptr_name`` when set, so the pointer slot keeps its own typed
    # expression instead of being flattened to text by its producer.
    ptr_expr: Optional[CppExpression] = None
    # Explicit parameter TYPES for the cast signature.  When set, they replace
    # the all-``void*`` spelling: a BIND(C) call casts the C symbol to the
    # interface's own signature (``const char*, void**`` for strtod), which is
    # a real C prototype, not the Fortran void*-ABI form.
    arg_types: Optional[List[str]] = None

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        if self.arg_types is not None:
            void_sig = ", ".join(self.arg_types)
        else:
            void_sig = ", ".join(["void*"] * self.n_args) if self.n_args else ""
        rendered = ", ".join(a.render(emit_type) for a in self.call_args)
        if self.ptr_expr is not None:
            ptr = self.ptr_expr.render(emit_type)
        else:
            ptr = self.ptr_name
        return (f"(*reinterpret_cast<{self.return_type}(*)({void_sig})>"
                f"({ptr}))({rendered})")


@dataclass
class CppTemplateInstantiation(CppExpression):
    """template_name<T, N>(args) — C++ template instantiation expression."""
    template_name: str = ""     # e.g. the runtime arr template or std::array
    template_args: List[str] = field(default_factory=list)  # e.g. ["f2c_integer", "1"]
    ctor_args: List[CppExpression] = field(default_factory=list)
    is_aggregate: bool = False  # aggregate template (std::array): brace-init

    def render(self, emit_type: Optional[EmitTypeFn] = None) -> str:
        tpl = ", ".join(self.template_args)
        cargs = ", ".join(a.render(emit_type) for a in self.ctor_args)
        # Aggregates (e.g. std::array) must use brace initialization, not
        # parens — decided structurally via is_aggregate, never by name.
        if self.is_aggregate:
            return f"{self.template_name}<{tpl}>{{{cargs}}}"
        return f"{self.template_name}<{tpl}>({cargs})"


def contains_call(expr: Any) -> bool:
    """True when ``expr`` performs an invocation anywhere in its tree.

    Structured predicate for the SAVE re-seed removal: a declaration
    initializer that is a *value* expression may be duplicated by the
    entry-time assignment it replaces, but one that calls something may
    not — the assignment's call could have side effects (a Hollerith
    fill, an allocation) that simply dropping the statement would lose.
    """
    if expr is None:
        return False
    if isinstance(expr, (CppFunctionCall, CppF2CAbiCall, CppMethodCall,
                         CppFunctionPtrCall, CppIndirectCall, CppTemplateInstantiation,
                         CppLambdaExpr)):
        return True
    if not isinstance(expr, CppExpression):
        return False  # a raw string or opaque payload — no call inside
    for f in dataclass_fields(expr):
        v = getattr(expr, f.name, None)
        if isinstance(v, CppExpression):
            if contains_call(v):
                return True
        elif isinstance(v, (list, tuple)):
            if any(contains_call(x) for x in v):
                return True
    return False


def rewrite_child_expressions(
        holder: Any, fn: Callable[['CppExpression'], Any]) -> None:
    """Replace every child expression of *holder* with ``fn(child)``, in place.

    The slots are *holder*'s own dataclass fields — that declaration is the
    authority for "which fields hold child expressions".  A hand-written
    ``isinstance`` chain answers only for the classes it names and silently
    skips everything added later: measured on gap_dg_cray_pointers_13, where a
    Cray pointee passed as a call actual survived inside ``CppF2CAbiCall.args``
    because the chain never named that class, and the emitted code took the
    address of the pointee's placeholder declaration instead of the pointer's
    value.

    *holder* may be an expression or a statement: both are dataclass nodes,
    and a statement's statement-BODY lists contain no expressions, so they
    pass through untouched — recursing into those bodies is the caller's job
    (``cpp_stmt_body_attrs`` in ``src/cpp_ir/nodes.py``).
    """
    for f in dataclass_fields(holder):
        value = getattr(holder, f.name, None)
        if isinstance(value, CppExpression):
            setattr(holder, f.name, fn(value))
        elif isinstance(value, list):
            setattr(holder, f.name, [_rewrite_in_slot(v, fn) for v in value])


def _rewrite_in_slot(value: Any, fn: Callable[['CppExpression'], Any]) -> Any:
    """Apply *fn* to a list element that is (or carries) a child expression."""
    if isinstance(value, CppExpression):
        return fn(value)
    if isinstance(value, CppPreprocessorArgArm) and value.expr is not None:
        value.expr = fn(value.expr)
        return value
    # ``namelist_items`` pairs a member path with the expression it names.
    if (isinstance(value, tuple) and len(value) == 2
            and isinstance(value[1], CppExpression)):
        return (value[0], fn(value[1]))
    return value
