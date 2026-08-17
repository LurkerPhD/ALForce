"""
Regression: EQUIVALENCE group anchored by a CHARACTER scalar with a
LARGER CHARACTER-array alias must allocate a shared byte buffer spanning
the whole component — never bind the array view / offset members past the
scalar's own bytes.

Source: benchmarks/NASTRAN-95/source/mis/na12if.f
  CHARACTER*12   TEMP,  NEXT,  BLNK
  CHARACTER*1    T(24), C(1), NUM(10)
  EQUIVALENCE    (TEMP,T(1)), (NEXT,T(13))

Prod cycle: edd stem mis/na12if  Failure: CRASHED D01-06-2A
(SIGSEGV in nk12if_ at na12if.f:26 — the free-field input path
xread -> ffread -> nk12if).  Generated na12if.cpp kept the anchor as a
plain 12-byte ``static f2c::fstring<12> temp`` and emitted:

    auto t = f2c::arr<f2c::fstring<1>, 1>(
        reinterpret_cast<f2c::fstring<1>*>(reinterpret_cast<char*>(&temp)),
        std::array<int, 1>{24});
    f2c::fstring<12>& next = *reinterpret_cast<f2c::fstring<12>*>(
        reinterpret_cast<char*>(&temp) + 12 * sizeof(f2c::fstring<1>));

The equivalence component spans 24 bytes (TEMP = T(1..12), NEXT = T(13..24)),
so T(13..24) and NEXT write past the 12-byte anchor → memory corruption.

Root cause (src/lowering/equiv_hir.py): three layers all skip this group —
  1. _scan_buffer_overflow_redirects line ~652: `if isinstance(ptype,
     CppStringType): continue` — CHARACTER primaries are never overflow-
     scanned (comment assumes the char-buffer path handles them).
  2. _detect_char_equiv_groups line ~823: only registers a group when the
     ALIAS is also a CppStringType with a DIFFERENT length; here the alias
     T(24) is a CHARACTER*1 ARRAY (CppArrayType of fstring<1>), so the
     (temp, t) pair is not registered.
  3. _build_char_buffers guard: no registered (primary, member) pair →
     no char buffer is built; the bridge group (next, t(13)) is skipped too.
  Net effect: no shared buffer is ever allocated — the anchor stays a
  12-byte scalar and every offset view runs off the end.

Correct behavior: a shared _f2c_equiv_* byte buffer of >= 24 bytes must be
allocated and ALL members (temp, t(1..24), next) bind into it.
"""

from conftest import equiv_ref_names
from src.lowering.equiv_hir import emit_equiv_aliases
from src.symbol_table import ScopedSymbolTable
from src.hir.nodes import HirSymbol, HirDim
from src.cpp_ir.cpp_types import CppArrayType, CppStringType
from src.cpp_ir.nodes import CppVarDecl


def _sym(name, **kw):
    return HirSymbol(name=name, cpp_name=name, **kw)


def _make_unit():
    """Build the symbol table + declared types for:

        CHARACTER*12 TEMP, NEXT
        CHARACTER*1  T(24)
        EQUIVALENCE  (TEMP,T(1)), (NEXT,T(13))
    """
    st = ScopedSymbolTable()
    st.enter_scope("p")
    st.declare_current("temp", _sym("temp"))
    st.declare_current("next", _sym("next"))
    st.declare_current("t", _sym("t", is_array=True,
                                  dimensions=[HirDim(upper=24)]))
    fstring12 = CppStringType(length=12)
    fstring1 = CppStringType(length=1)
    body = [
        CppVarDecl(name="temp", type=fstring12, init="{}"),
        CppVarDecl(name="next", type=fstring12, init="{}"),
        CppVarDecl(name="t",
                   type=CppArrayType(element_type=fstring1, extents=["24"]),
                   init="{}"),
    ]
    declared = {
        "temp": fstring12,
        "next": fstring12,
        "t": CppArrayType(element_type=fstring1, extents=["24"]),
    }
    equiv_groups = [
        [
            {"name": "temp", "indices": [], "offset": 0,
             "substr_start": None, "substr_end": None},
            {"name": "t", "indices": ["1"], "offset": 0,
             "substr_start": None, "substr_end": None},
        ],
        [
            {"name": "next", "indices": [], "offset": 0,
             "substr_start": None, "substr_end": None},
            {"name": "t", "indices": ["13"], "offset": 0,
             "substr_start": None, "substr_end": None},
        ],
    ]
    return st, body, declared, equiv_groups


class TestEquivCharScalarArrayOverflow:
    def test_shared_buffer_allocated(self):
        """The 24-byte component must be redirected to a shared
        _f2c_equiv_* buffer (anchor-storage overflow path)."""
        st, body, declared, equiv_groups = _make_unit()
        emit_equiv_aliases(body, equiv_groups, declared, symtab=st)
        bufs = [d for d in body
                if isinstance(d, CppVarDecl)
                and d.name.startswith("_f2c_equiv_")]
        assert bufs, (
            "CHARACTER scalar + larger CHARACTER-array alias must allocate "
            "a shared _f2c_equiv_* buffer (na12if: TEMP + T(24) needs 24B)"
        )

    def test_array_view_not_bound_to_scalar_address(self):
        """T(24) must not be a view over &temp (12-byte scalar storage)."""
        st, body, declared, equiv_groups = _make_unit()
        emit_equiv_aliases(body, equiv_groups, declared, symtab=st)
        decl_t = next(d for d in body
                      if isinstance(d, CppVarDecl) and d.name == "t")
        refs = equiv_ref_names(decl_t.init_expr)
        assert "temp" not in refs, (
            "array view must not bind to the scalar's storage: " + str(refs)
        )
        assert any("_f2c_equiv_" in n for n in refs), (
            "array view must bind into the shared buffer: " + str(refs)
        )

    def test_offset_member_not_past_buffer(self):
        """NEXT (T(13..24), offset 12) must bind inside the buffer, not at
        &temp + 12 which is past the 12-byte scalar anchor."""
        st, body, declared, equiv_groups = _make_unit()
        emit_equiv_aliases(body, equiv_groups, declared, symtab=st)
        decl_next = next(d for d in body
                         if isinstance(d, CppVarDecl) and d.name == "next")
        refs = equiv_ref_names(decl_next.init_expr)
        assert any("_f2c_equiv_" in n for n in refs), (
            "offset member must bind into the shared buffer, got: " + str(refs)
        )
