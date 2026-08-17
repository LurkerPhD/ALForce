"""
Regression: an EQUIVALENCE group whose members are TWO UNINDEXED arrays of
DIFFERENT element widths must allocate a shared byte buffer spanning the
widest member — even under SAVE (-fno-automatic) where every local is a
file-scope static.

Source: benchmarks/NASTRAN-95/source/mis/ofp.f
  CHARACTER*1 CFMT(300)   (300 bytes)
  INTEGER     FMT(300)    (300 * 4 = 1200 bytes)
  EQUIVALENCE (CFMT, FMT)

Prod cycle: edd stem mis/ofp  Failure: CRASHED D01-06-1A
(heap corruption — "double free or corruption (out)" in the exit-handler
path __run_exit_handlers -> __GI___libc_free -> __GI_exit -> pexit_).
Generated ofp.cpp kept the anchor as a 300-byte buffer and emitted:

    static f2c::arr<f2c::fstring<1>> cfmt(300);          // 300 B
    auto fmt = f2c::arr<f2c_integer, 1>(
        reinterpret_cast<f2c_integer*>(reinterpret_cast<char*>(cfmt.data())),
        std::array<int, 1>{300});                        // 1200 B view

so fmt(300) writes 900 bytes past the 300-byte storage -> heap metadata
corruption that only blows up in exit handlers as a double-free.

Root cause (src/lowering/equiv_hir.py): two independent gates both skip
this group when every local is SAVE'd (the NASTRAN build uses
--fno-automatic, which marks all locals is_save):
  1. _group_alias_overflows only inspects members that carry explicit
     indices (midx non-empty); EQUIVALENCE (CFMT, FMT) has none, so the
     anchor-storage overflow scan never fires.
  2. _detect_no_anchor_components drops any component containing an
     _sym_owns_memory member; is_save=True makes _sym_owns_memory return
     True for the local arrays, so the no-anchor shared-buffer path is
     skipped too.
  Net effect: no _f2c_equiv_* buffer is ever allocated; the wider member
  view runs off the end of the primary.

Correct behavior: a shared _f2c_equiv_* byte buffer of >= 1200 bytes must
be allocated and BOTH members (cfmt, fmt) must bind into it.
"""

from conftest import equiv_ref_names
from src.lowering.equiv_hir import emit_equiv_aliases
from src.symbol_table import ScopedSymbolTable
from src.hir.nodes import HirSymbol, HirDim
from src.cpp_ir.cpp_types import CppArrayType, CppStringType, CppFundamentalType
from src.cpp_ir.nodes import CppVarDecl


def _sym(name, **kw):
    return HirSymbol(name=name, cpp_name=name, **kw)


def _make_unit(is_save=True):
    """Build the symbol table + declared types for:

        CHARACTER*1 CFMT(300)
        INTEGER     FMT(300)
        EQUIVALENCE (CFMT, FMT)

    ``is_save`` mirrors the NASTRAN build's --fno-automatic flag, which
    marks every local as SAVE (file-scope static).
    """
    st = ScopedSymbolTable()
    st.enter_scope("p")
    st.declare_current("cfmt", _sym("cfmt", is_array=True,
                                    dimensions=[HirDim(upper=300)],
                                    is_save=is_save))
    st.declare_current("fmt", _sym("fmt", is_array=True,
                                   dimensions=[HirDim(upper=300)],
                                   is_save=is_save))
    fstring1 = CppStringType(length=1)
    f2c_int = CppFundamentalType("f2c_integer", 4)
    body = [
        CppVarDecl(name="cfmt",
                   type=CppArrayType(element_type=fstring1, extents=["300"]),
                   init="{}"),
        CppVarDecl(name="fmt",
                   type=CppArrayType(element_type=f2c_int, extents=["300"]),
                   init="{}"),
    ]
    declared = {
        "cfmt": CppArrayType(element_type=fstring1, extents=["300"]),
        "fmt": CppArrayType(element_type=f2c_int, extents=["300"]),
    }
    equiv_groups = [
        [
            {"name": "cfmt", "indices": [], "offset": 0,
             "substr_start": None, "substr_end": None},
            {"name": "fmt", "indices": [], "offset": 0,
             "substr_start": None, "substr_end": None},
        ],
    ]
    return st, body, declared, equiv_groups


class TestEquivUnindexedArraysSave:
    def test_shared_buffer_allocated_under_save(self):
        """SAVE'd (--fno-automatic) unindexed char/int array pair must get
        a shared _f2c_equiv_* buffer (ofp: CFMT + FMT needs >= 1200 B)."""
        st, body, declared, equiv_groups = _make_unit(is_save=True)
        emit_equiv_aliases(body, equiv_groups, declared, symtab=st)
        bufs = [d for d in body
                if isinstance(d, CppVarDecl)
                and d.name.startswith("_f2c_equiv_")]
        assert bufs, (
            "SAVE'd unindexed char/int array EQUIVALENCE must allocate a "
            "shared _f2c_equiv_* buffer (ofp: CFMT(300B) + FMT(1200B))"
        )

    def test_wider_view_not_bound_to_narrow_storage(self):
        """FMT must not bind a 1200-byte view over the 300-byte CFMT
        storage — the integer view must point into the shared buffer."""
        st, body, declared, equiv_groups = _make_unit(is_save=True)
        emit_equiv_aliases(body, equiv_groups, declared, symtab=st)
        decl_fmt = next(d for d in body
                        if isinstance(d, CppVarDecl) and d.name == "fmt")
        refs = equiv_ref_names(decl_fmt.init_expr)
        assert any("_f2c_equiv_" in n for n in refs), (
            "wider integer member must bind into the shared buffer, got: "
            + str(refs)
        )

    def test_buffer_covers_widest_member(self):
        """The buffer must span the widest member: 300 ints * 4 B = 1200 B
        (i4), never just the primary's 300 B."""
        st, body, declared, equiv_groups = _make_unit(is_save=True)
        emit_equiv_aliases(body, equiv_groups, declared, symtab=st)
        bufs = [d for d in body
                if isinstance(d, CppVarDecl)
                and d.name.startswith("_f2c_equiv_")]
        assert bufs
        buf = bufs[0]
        extents = [e for e in getattr(buf.type, 'extents', [])]
        assert extents and int(extents[0]) >= 1200, (
            "shared buffer must be >= 1200 bytes for the 300-int member, "
            f"got extents={extents}"
        )
