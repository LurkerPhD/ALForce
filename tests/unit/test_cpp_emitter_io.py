"""
Unit tests for ``src/cpp_ir/emitter.py`` — deep coverage of I/O and
complex statement emission paths (WRITE/READ variants, OPEN specifiers,
WHERE, struct definitions, common block source).

These tests exercise the previously-uncovered branches of the emitter
to raise coverage beyond the basic control-flow tests in
``test_cpp_emitter.py``.
"""

import pytest

from src.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock, CppFunction, CppParam,
    CppVarDecl, CppExprStmt, CppReturn, CppCompound, CppIf, CppFor,
    CppWhile, CppGoto, CppLabel, CppSwitch, CppCase, CppBreak,
    CppContinue, CppGlobalVar, CppCommonBlock, CppCommonMember,
    CppWriteStmt, CppReadStmt, CppOpenStmt, CppCloseStmt, CppInquireStmt,
    CppRewindStmt, CppBackspaceStmt, CppEndfileStmt, CppWhereStmt,
    CppElsewhere, CppForallStmt, CppForallIndex, CppStructDef,
    CppStructMember,
)
from src.cpp_ir.expressions import (
    CppBinaryOp, CppVariableRef, CppLiteral, CppFunctionCall,
    CppMemberAccess, CppArrayRef,
)
from src.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType, CppStringType, CppNamedType,
)
from src.cpp_ir.emitter import (
    emit_translation_unit, emit_common_blocks_source,
    emit_common_blocks_header, emit_header,
)


def _int32():
    return CppFundamentalType("f2c_integer", 4)


def _void():
    return CppFundamentalType("void", 0)


def _vp(name):
    return CppParam(name=name, type=_void(), is_void_ptr=True)


def _tu(functions=None, **kw):
    defaults = dict(source_path="t.f", header_name="t.h")
    defaults.update(kw)
    if functions is not None:
        defaults["extern_c_blocks"] = [CppExternBlock(functions=functions)]
    return CppTranslationUnit(**defaults)


def _func(name="sub_", params=None, body=None, **kw):
    defaults = dict(name=name, return_type=_void(), params=params or [],
                    body=body or [])
    defaults.update(kw)
    return CppFunction(**defaults)


def _emit_func(func):
    return emit_translation_unit(_tu(functions=[func]))


# ── WRITE variants ──────────────────────────────────────────────

class TestWriteVariants:
    def test_list_directed_write(self):
        w = CppWriteStmt(unit="6", fmt="*", items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[w]))
        assert "x" in cpp

    def test_formatted_write(self):
        w = CppWriteStmt(unit="6", fmt='"(I5)"', items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[w]))
        assert '"(I5)"' in cpp

    def test_write_with_iostat(self):
        w = CppWriteStmt(unit="6", fmt="*", iostat_var="ios",
                         items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[w]))
        assert ".iostat(ios)" in cpp

    def test_write_with_err_label_and_iostat(self):
        w = CppWriteStmt(unit="6", fmt="*", iostat_var="ios", err_label=10,
                         items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[w]))
        assert "goto label_10" in cpp

    def test_write_with_err_label_no_iostat(self):
        w = CppWriteStmt(unit="6", fmt="*", err_label=10,
                         items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[w]))
        assert "auto&& _f2c_w" in cpp
        assert "goto label_10" in cpp

    def test_write_with_end_label(self):
        w = CppWriteStmt(unit="6", fmt="*", end_label=99,
                         items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[w]))
        assert ".was_eof()" in cpp
        assert "goto label_99" in cpp

    def test_write_unformatted(self):
        w = CppWriteStmt(unit="10", fmt="*", unformatted=True)
        cpp = _emit_func(_func(body=[w]))
        assert ".unformatted()" in cpp

    def test_write_rec(self):
        w = CppWriteStmt(unit="10", fmt="*", rec="5")
        cpp = _emit_func(_func(body=[w]))
        assert ".rec(5)" in cpp

    def test_write_advance_no(self):
        w = CppWriteStmt(unit="6", fmt="*", advance="NO")
        cpp = _emit_func(_func(body=[w]))
        assert '.advance("NO")' in cpp

    def test_write_internal_file(self):
        w = CppWriteStmt(unit="6", fmt="*", internal_file="buf")
        cpp = _emit_func(_func(body=[w]))
        assert "_SPRINTF" in cpp or "sprintf" in cpp

    def test_write_internal_file_substring(self):
        w = CppWriteStmt(unit="6", fmt="*", internal_file="buf",
                         internal_file_lo=1, internal_file_hi=5)
        cpp = _emit_func(_func(body=[w]))
        assert "_SPRINTF" in cpp or "sprintf" in cpp

    def test_write_namelist(self):
        w = CppWriteStmt(unit="6", fmt="*", nml_group="grp",
                         namelist_items=[("a", CppVariableRef(name="a")),
                                         ("b", CppVariableRef(name="b"))])
        cpp = _emit_func(_func(body=[w]))
        assert '"grp"' in cpp
        assert '.add("a", a)' in cpp

    def test_write_print(self):
        w = CppWriteStmt(unit="6", fmt="*", items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[w]))
        assert "x" in cpp


# ── READ variants ───────────────────────────────────────────────

class TestReadVariants:
    def test_list_directed_read(self):
        r = CppReadStmt(unit="5", fmt="*", items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[r]))
        assert "x" in cpp

    def test_read_formatted(self):
        r = CppReadStmt(unit="5", fmt='"(I5)"', items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[r]))
        assert '"(I5)"' in cpp

    def test_read_iostat_rec_pos(self):
        r = CppReadStmt(unit="5", fmt="*", rec="3", pos="1", iostat_var="ios",
                        items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[r]))
        assert ".rec(3)" in cpp
        assert ".pos(1)" in cpp
        assert ".iostat(ios)" in cpp

    def test_read_with_end_label(self):
        r = CppReadStmt(unit="5", fmt="*", end_label=10,
                        items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[r]))
        assert "auto _f2c_r" in cpp
        assert "goto label_10" in cpp
        # …and the handler must ALSO reach the builder.  The branch alone is
        # what an earlier version emitted, and it is not enough: the runtime
        # terminates the program on an unhandled read failure (Fortran
        # semantics), and it can only tell "handled" from "unhandled" by what
        # the chain declares.  Without `.end()` here every `READ(…,END=…)`
        # in the corpus exited 2 before its own branch could run.
        assert ".end(10)" in cpp, (
            "`END=` 必须写进 chain —— 运行期靠它区分有没有 handler；"
            "只发 `if (…was_eof()) goto` 会让运行期先终止进程：\n" + cpp)

    def test_read_with_err_label(self):
        r = CppReadStmt(unit="5", fmt="*", err_label=20,
                        items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[r]))
        assert "goto label_20" in cpp
        assert ".err(20)" in cpp, (
            "`ERR=` 同样必须写进 chain：\n" + cpp)

    def test_read_with_both_labels_declares_both(self):
        """`END=` 与 `ERR=` 同时给出时两个都要告知运行期。"""
        r = CppReadStmt(unit="5", fmt="*", end_label=10, err_label=20,
                        items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[r]))
        assert ".end(10)" in cpp and ".err(20)" in cpp, cpp

    def test_read_without_labels_declares_none(self):
        """反向红线：没有 handler 时**不许**声明 —— 那正是"应终止"的情形。"""
        r = CppReadStmt(unit="5", fmt="*", items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[r]))
        assert ".end(" not in cpp and ".err(" not in cpp, (
            "无 handler 的 READ 声明了 handler —— 运行期就不会终止，"
            "CGET36 那类靠 EOF 退出的循环会重新变成死循环：\n" + cpp)

    def test_read_no_items_with_err(self):
        r = CppReadStmt(unit="5", fmt="*", err_label=20)
        cpp = _emit_func(_func(body=[r]))
        assert "_consume_record" in cpp

    def test_read_internal_file(self):
        r = CppReadStmt(unit="5", fmt="*", internal_file="buf",
                        items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[r]))
        assert "f2c::sscanf(buf), x" in cpp

    def test_read_internal_with_err(self):
        r = CppReadStmt(unit="5", fmt="*", internal_file="buf", err_label=30,
                        items=[CppVariableRef(name="x")])
        cpp = _emit_func(_func(body=[r]))
        assert "auto _f2c_rd" in cpp

    def test_read_unformatted(self):
        r = CppReadStmt(unit="10", fmt="*", unformatted=True)
        cpp = _emit_func(_func(body=[r]))
        assert ".unformatted()" in cpp

    def test_read_namelist(self):
        r = CppReadStmt(unit="5", fmt="*", nml_group="grp",
                        namelist_items=[("a", CppVariableRef(name="a"))],
                        iostat_var="ios")
        cpp = _emit_func(_func(body=[r]))
        assert "f2c::read_namelist" in cpp
        assert ".iostat(ios)" in cpp


# ── OPEN specifiers ─────────────────────────────────────────────

class TestOpen:
    def test_newunit(self):
        o = CppOpenStmt(newunit_var="iu")
        cpp = _emit_func(_func(body=[o]))
        assert ".newunit(iu)" in cpp

    def test_file_expr(self):
        o = CppOpenStmt(unit="10", file_expr=CppVariableRef(name="fname"))
        cpp = _emit_func(_func(body=[o]))
        assert ".file(fname)" in cpp

    def test_file_literal(self):
        # file field is a bare string (no quotes); emitter adds them
        o = CppOpenStmt(unit="10", file="data.txt")
        cpp = _emit_func(_func(body=[o]))
        assert '.file("data.txt")' in cpp

    def test_all_specifiers(self):
        o = CppOpenStmt(unit="10", file='"d.txt"', status='"old"',
                        access='"sequential"', form='"formatted"',
                        recl="100", action='"read"', position='"asis"',
                        delim='"quote"', pad='"yes"', blank='"null"',
                        iostat_var="ios", err_label=5)
        cpp = _emit_func(_func(body=[o]))
        for spec in ('"old"', '"sequential"', '"formatted"', "100",
                     '"read"', '"asis"', '"quote"', '"yes"', '"null"'):
            assert spec in cpp

    def test_no_unit_falls_back_to_6(self):
        o = CppOpenStmt(file='"d.txt"')
        cpp = _emit_func(_func(body=[o]))
        assert "open(6)" in cpp


# ── Other I/O statements ────────────────────────────────────────

class TestOtherIO:
    def test_close(self):
        c = CppCloseStmt(unit="10", status='"delete"', iostat_var="ios")
        cpp = _emit_func(_func(body=[c]))
        assert "10" in cpp

    def test_rewind(self):
        r = CppRewindStmt(unit="10", err_label=5)
        cpp = _emit_func(_func(body=[r]))
        assert "rewind" in cpp.lower() or "_RN" in cpp

    def test_backspace(self):
        b = CppBackspaceStmt(unit="10")
        cpp = _emit_func(_func(body=[b]))
        assert "backspace" in cpp.lower()

    def test_endfile(self):
        e = CppEndfileStmt(unit="10")
        cpp = _emit_func(_func(body=[e]))
        assert "endfile" in cpp.lower()

    def test_inquire(self):
        iq = CppInquireStmt(unit="10", exist_var="ex", opened_var="op",
                            named_var="nm", recl_var="rl", iostat_var="ios")
        cpp = _emit_func(_func(body=[iq]))
        assert "inquire" in cpp.lower()


# ── WHERE / FORALL ──────────────────────────────────────────────

class TestWhereForall:
    def test_where(self):
        w = CppWhereStmt(loop_bound="n", mask_var="mask[i]",
                         body=[CppExprStmt(expr_obj=CppBinaryOp(
                             left=CppVariableRef(name="a"), op=" = ",
                             right=CppLiteral(value="0")))])
        cpp = _emit_func(_func(body=[w]))
        assert "where" in cpp.lower() or "mask" in cpp

    def test_where_elsewhere(self):
        w = CppWhereStmt(loop_bound="n", mask_var="m[i]",
                         body=[CppContinue()],
                         elsewhere=[CppElsewhere(body=[CppBreak()])])
        cpp = _emit_func(_func(body=[w]))
        # F2018 10.2.3 defines WHERE and each ELSEWHERE as separate MASKED
        # assignments, so the construct emits one sweep per branch with its
        # own mask (plus, once materialized, the negation of the earlier
        # ones).  What the emission must show is that BOTH branches are
        # guarded by their masks — not the C++ keyword "else".
        assert "m[i]" in cpp
        # One sweep of the mask VALUE (materialized once, so the branches
        # cannot observe each other's writes) plus one sweep per branch.
        assert "for (" in cpp
        assert "_f2c_wmask_0(" in cpp      # ELSEWHERE tests the captured mask
        assert "!_f2c_wmask_0(" in cpp    # ... and excludes WHERE's elements

    def test_forall(self):
        f = CppForallStmt(indices=[CppForallIndex(var="i", start="1", end="10")],
                          mask_var="m", body=[CppContinue()])
        cpp = _emit_func(_func(body=[f]))
        assert "forall" in cpp.lower() or "for" in cpp


# ── Struct definitions ──────────────────────────────────────────

class TestStructs:
    def test_struct_in_translation_unit(self):
        # struct defs go to the header, not the .cpp body
        s = CppStructDef(name="Point", members=[
            CppStructMember(name="x", type=CppFundamentalType("f2c_real", 4)),
            CppStructMember(name="y", type=CppFundamentalType("f2c_real", 4)),
        ])
        tu = CppTranslationUnit(source_path="t.f", header_name="t.h",
                                struct_defs=[s])
        hdr = emit_header(tu)
        assert "Point" in hdr
        assert "x" in hdr


# ── Common block source emission ────────────────────────────────

class TestCommonBlocksSource:
    def test_common_blocks_source(self):
        cb = CppCommonBlock(name="blk", cpp_name="blk_", size=16,
                            members=[CppCommonMember(name="a", offset=0)])
        src = emit_common_blocks_source([cb])
        assert "blk" in src

    def test_common_blocks_source_with_bd(self):
        cb = CppCommonBlock(name="blk", cpp_name="blk_", size=8)
        src = emit_common_blocks_source([cb], bd_blocks={"blk"})
        assert "blk" in src


# ── Var decl edge cases ─────────────────────────────────────────

class TestVarDeclEdges:
    def test_static_const_var(self):
        d = CppVarDecl(name="c", type=_int32(), init_expr=CppLiteral(value="5"),
                       is_static=True, is_const=True)
        cpp = _emit_func(_func(body=[d]))
        assert "static const f2c_integer c = 5;" in cpp

    def test_constexpr_var(self):
        d = CppVarDecl(name="c", type=_int32(), init_expr=CppLiteral(value="5"),
                       is_constexpr=True)
        cpp = _emit_func(_func(body=[d]))
        assert "constexpr f2c_integer c = 5;" in cpp

    def test_array_var_decl(self):
        arr = CppArrayType(element_type=_int32(), extents=["10"])
        d = CppVarDecl(name="a", type=arr)
        cpp = _emit_func(_func(body=[d]))
        assert "f2c::array<f2c_integer> a(10);" in cpp

    def test_array_var_decl_lower_bound(self):
        arr = CppArrayType(element_type=_int32(), extents=["10"], lower_bounds=["0"])
        d = CppVarDecl(name="a", type=arr)
        cpp = _emit_func(_func(body=[d]))
        assert "set_lbound" in cpp

    def test_var_decl_comment(self):
        d = CppVarDecl(name="x", type=_int32(), comment="fortran x")
        cpp = _emit_func(_func(body=[d]))
        assert "// fortran x" in cpp

    def test_string_var_no_init(self):
        st = CppStringType(length=10)
        d = CppVarDecl(name="s", type=st)
        cpp = _emit_func(_func(body=[d]))
        assert "f2c::fstring<10> s;" in cpp

    def test_string_var_zero_init_omitted(self):
        st = CppStringType(length=10)
        d = CppVarDecl(name="s", type=st, init_expr=CppLiteral(value="{0}"))
        cpp = _emit_func(_func(body=[d]))
        assert "s;" in cpp  # {0} init dropped for strings
