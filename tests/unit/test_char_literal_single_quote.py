"""The ``char ← single-character literal`` arm must strip ONE delimiter pair.

``_char_literal_single_quote`` fires when an assignment's target symbol is the
C++ ``char`` scalar and the value is a single-character literal.  It located the
literal's content with ``CppStringLiteral.value.strip('"')`` — a character-class
strip that removes EVERY leading/trailing quote instead of the one outer pair.
The interior arrives already C-escaped, so for a literal whose value ends with a
quote (Fortran ``'"'``, emitted as ``"\\""``) the strip ate the escape and the
closing delimiter together and emitted the invalid C++ character constant
``'\\'``; a value ending with a backslash was mangled the same way.

The arm currently has no end-to-end trigger: no producer gives a symbol the
scalar ``char`` cpp_type any more (CHARACTER lowering yields ``CppStringType``,
and none of the corpora's generated code contains a scalar ``char``
declaration).  These tests therefore exercise the arm where its behaviour
lives — calling it directly — and pin the emitted character constant, which is
what the C++ compiler sees.
"""

from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.expressions import CppLiteral, CppStringLiteral
from src.hir.nodes import HirAssignment, HirSymbol, HirVariable
from src.lowering.expr_hir import LowerContext, _lower_char_literal
from src.lowering.stmt_hir import _char_literal_single_quote
from src.symbol_table import ScopedSymbolTable


def _char_ctx(name: str = "q") -> LowerContext:
    """A context whose one symbol is the C++ ``char`` scalar (the arm's guard)."""
    st = ScopedSymbolTable()
    st.enter_scope("p")
    st.declare_current(name, HirSymbol(
        name=name, cpp_name=name, cpp_type=CppFundamentalType("char", 1)))
    return LowerContext(global_symbols=st)


def _arm(fortran_literal: str) -> str:
    """Lower *fortran_literal* and run the arm; return the emitted text."""
    val = _lower_char_literal(fortran_literal)
    out = _char_literal_single_quote(
        HirAssignment(target=HirVariable(name="q")), val, _char_ctx())
    assert isinstance(out, CppLiteral), (
        f"{fortran_literal!r} did not lower to a character constant: "
        f"{type(out).__name__} {getattr(out, 'value', None)!r}")
    return out.value


class TestSingleCharArm:
    def test_plain_character_keeps_its_value(self):
        assert _arm("'a'") == "'a'"

    def test_quote_only_literal_is_a_valid_character_constant(self):
        # Forbidden result: the character-class strip produced '\' (an
        # unterminated escape ⇒ "stray '\'" / "missing terminating" in C++).
        assert _arm("'\"'") == "'\\\"'"

    def test_backslash_only_literal_is_a_valid_character_constant(self):
        assert _arm("'\\'") == "'\\\\'"

    def test_apostrophe_only_literal_escapes_the_delimiter(self):
        assert _arm("''''") == "'\\''"


class TestNonSingleCharacterFallsThrough:
    def test_quote_in_the_middle_is_not_a_single_character(self):
        # Control: the same character in the MIDDLE stays a string literal —
        # "contains a quote" alone must not enter this arm.
        val = _lower_char_literal("'a\"b'")
        out = _char_literal_single_quote(
            HirAssignment(target=HirVariable(name="q")), val, _char_ctx())
        assert out is val
        assert isinstance(out, CppStringLiteral)

    def test_non_char_target_is_left_alone(self):
        val = _lower_char_literal("'a'")
        st = ScopedSymbolTable()
        st.enter_scope("p")
        st.declare_current("q", HirSymbol(
            name="q", cpp_name="q",
            cpp_type=CppFundamentalType("f2c_integer", 4)))
        out = _char_literal_single_quote(
            HirAssignment(target=HirVariable(name="q")), val,
            LowerContext(global_symbols=st))
        assert out is val
