"""
CppIR expression nodes.

Replace raw C++ string building in ``CppExprStmt`` with typed expression
objects.  Each node has a ``render(emit_type_fn)`` method that produces
the C++ source text, given a type-to-string emitter function.
"""

from dataclasses import dataclass, field
from typing import Optional, Callable, List, Union, TYPE_CHECKING


if TYPE_CHECKING:
    from src.cpp_ir.cpp_types import CppType


# Type-to-string callable used by render()
EmitTypeFn = Callable[['CppType'], str]


@dataclass
class CppExpression:
    """Base for all C++ expressions.
    
    ``resolved_type`` carries the Fortran-level type string (e.g. "f2c_integer")
    from semantic analysis, for use in type-aware code generation.
    """
    resolved_type: str = ""

    def render(self, emit_type: EmitTypeFn = None) -> str:
        """Render this expression to C++ source text."""
        raise NotImplementedError


@dataclass
class CppLiteral(CppExpression):
    """A literal value (number, string, etc.)"""
    value: str = ""
    lit_type: str = "INTEGER"

    def render(self, emit_type: EmitTypeFn = None) -> str:
        return self.value


@dataclass
class CppVariableRef(CppExpression):
    """Reference to a variable by name."""
    name: str = ""

    def render(self, emit_type: EmitTypeFn = None) -> str:
        from src.transformer.transformer import _safe_ident
        return _safe_ident(self.name)


@dataclass
class CppVoidPtrRef(CppExpression):
    """(void*)&var — void-pointer reference for ABI."""
    name: str = ""

    def render(self, emit_type: EmitTypeFn = None) -> str:
        return f"(void*)&{self.name}"


@dataclass
class CppF2CArg(CppExpression):
    """f2c_arg(expr) — ABI argument wrapper for literals/expressions."""
    inner: CppExpression = None

    def render(self, emit_type: EmitTypeFn = None) -> str:
        return f"f2c_arg({self.inner.render(emit_type)})"


@dataclass
class CppBinaryOp(CppExpression):
    """Binary operation: left OP right."""
    left: CppExpression = None
    op: str = ""
    right: CppExpression = None

    def render(self, emit_type: EmitTypeFn = None) -> str:
        l = self.left.render(emit_type) if self.left else ""
        r = self.right.render(emit_type) if self.right else ""
        return f"({l}{self.op}{r})"


@dataclass
class CppUnaryOp(CppExpression):
    """Unary operation: OP operand."""
    op: str = ""
    operand: CppExpression = None

    def render(self, emit_type: EmitTypeFn = None) -> str:
        o = self.operand.render(emit_type) if self.operand else ""
        return f"{self.op}({o})"


@dataclass
class CppFunctionCall(CppExpression):
    """Function or subroutine call."""
    name: str = ""
    args: List[CppExpression] = field(default_factory=list)
    is_intrinsic: bool = False

    def render(self, emit_type: EmitTypeFn = None) -> str:
        rendered_args = [a.render(emit_type) for a in self.args]
        return f"{self.name}({', '.join(rendered_args)})"


@dataclass
class CppF2CAbiCall(CppExpression):
    """F2C_ABI_PROC(name)(args) — ABI-mangled function call."""
    name: str = ""
    args: List[CppExpression] = field(default_factory=list)

    def render(self, emit_type: EmitTypeFn = None) -> str:
        rendered_args = [a.render(emit_type) for a in self.args]
        return f"F2C_ABI_PROC({self.name})({', '.join(rendered_args)})"


@dataclass
class CppArrayRef(CppExpression):
    """Array element reference: name[index]."""
    name: str = ""
    indices: List[CppExpression] = field(default_factory=list)

    def render(self, emit_type: EmitTypeFn = None) -> str:
        idx_strs = [i.render(emit_type) for i in self.indices]
        # Flatten colon indices: [lo, hi] → "lo, hi" for multi-dim
        # See transformer._transform_array_ref for Fortran→C index logic
        return f"{self.name}[{', '.join(idx_strs)}]"


@dataclass
class CppVoidPtrCast(CppExpression):
    """(void*)expr — cast to void pointer."""
    inner: CppExpression = None

    def render(self, emit_type: EmitTypeFn = None) -> str:
        return f"(void*){self.inner.render(emit_type)}"


@dataclass
class CppStringLiteral(CppExpression):
    """A C++ string literal with quoted value."""
    value: str = ""

    def render(self, emit_type: EmitTypeFn = None) -> str:
        return self.value


@dataclass
class CppRawExpr(CppExpression):
    """Fallback raw C++ expression string (temporary bridge)."""
    text: str = ""

    def render(self, emit_type: EmitTypeFn = None) -> str:
        return self.text
