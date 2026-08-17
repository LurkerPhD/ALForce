"""
Regression: EQUIVALENCE with a scalar primary and a LARGER array alias
must redirect the group to a shared byte buffer — never bind the array
view to the scalar's 4-byte address.

Source: benchmarks/NASTRAN-95/source/mis/ffread.f
  INTEGER A1, A(94)
  EQUIVALENCE (A1, A(1))

Prod cycle: full_cpp_sweep (all 1846 stems as C++)  Failure: CRASHED
(D01-00-0A).  Generated ffread.cpp bound the 94-element view to the
scalar ``f2c_integer a1`` (only 4 bytes):

    f2c_integer a1 = {0};
    auto a = f2c::arr<f2c_integer, 1>(
        reinterpret_cast<f2c_integer*>(reinterpret_cast<char*>(&a1)),
        std::array<int, 1>{94});

Writes to A(67)..A(94) overflow the stack and clobber adjacent locals —
in ffread.f this overwrote the /MACHIN/ common_ref pointer mchn._ptr
(high 4 bytes ← 0x20202020), SIGSEGV on the next dereference
(``mach = mchn`` at ffread.cpp:309).

Root cause (src/lowering/equiv_hir.py):
  1. The "alias bigger than primary" overflow detection skips primaries
     without indices (``if not pname or not pidx: continue``), so a
     scalar primary A1 with array alias A(94) is never flagged.
  2. The no-anchor component detection treats a scalar local as owning
     its own memory (``_sym_owns_memory`` returns True for scalars), so
     the component is NOT redirected to a shared _f2c_equiv_* buffer.
  Net effect: the array view is bound to the scalar's address and
  writing past element 1 corrupts the stack.

Correct behavior: a shared _f2c_equiv_* buffer is allocated and BOTH
members bind into it — the array view must never point at &a1.
"""

from conftest import equiv_ref_names
from src.lowering.equiv_hir import emit_equiv_aliases
from src.symbol_table import ScopedSymbolTable
from src.hir.nodes import HirSymbol, HirDim
from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType
from src.cpp_ir.nodes import CppVarDecl


def _sym(name, **kw):
    return HirSymbol(name=name, cpp_name=name, **kw)


def _make_unit():
    """Build the symbol table + declared types for:

        INTEGER A1, A(94)
        EQUIVALENCE (A1, A(1))
    """
    st = ScopedSymbolTable()
    st.enter_scope("p")
    st.declare_current("a1", _sym("a1"))                       # scalar
    st.declare_current("a", _sym("a", is_array=True,
                                  dimensions=[HirDim(upper=94)]))
    body = [
        CppVarDecl(name="a1", type=CppFundamentalType("f2c_integer", 4),
                   init="{}"),
        CppVarDecl(name="a",
                   type=CppArrayType(
                       element_type=CppFundamentalType("f2c_integer", 4),
                       extents=["94"]),
                   init="{}"),
    ]
    declared = {
        "a1": CppFundamentalType("f2c_integer", 4),
        "a": CppArrayType(
            element_type=CppFundamentalType("f2c_integer", 4),
            extents=["94"]),
    }
    equiv_groups = [[
        {"name": "a1", "indices": [], "offset": 0,
         "substr_start": None, "substr_end": None},
        {"name": "a", "indices": ["1"], "offset": 0,
         "substr_start": None, "substr_end": None},
    ]]
    return st, body, declared, equiv_groups


class TestEquivScalarPrimaryArrayAlias:
    def test_shared_buffer_allocated(self):
        """The group must be redirected to a shared _f2c_equiv_* buffer."""
        st, body, declared, equiv_groups = _make_unit()
        emit_equiv_aliases(body, equiv_groups, declared, symtab=st)
        bufs = [d.name for d in body
                if isinstance(d, CppVarDecl)
                and d.name.startswith("_f2c_equiv_")]
        assert bufs, (
            "scalar primary + larger array alias must allocate a shared "
            "_f2c_equiv_* buffer (no-anchor overflow path)"
        )

    def test_array_view_not_bound_to_scalar_address(self):
        """A(94) must not be a view over &a1 (4-byte stack scalar)."""
        st, body, declared, equiv_groups = _make_unit()
        emit_equiv_aliases(body, equiv_groups, declared, symtab=st)
        decl_a = next(d for d in body
                      if isinstance(d, CppVarDecl) and d.name == "a")
        refs = equiv_ref_names(decl_a.init_expr)
        assert "a1" not in refs, (
            "array view must not bind to the scalar's storage: " + str(refs)
        )
        assert any("_f2c_equiv_" in n for n in refs), (
            "array view must bind into the shared buffer: " + str(refs)
        )
