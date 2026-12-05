"""
Unit tests for ``src/cpp_ir/emitter.py`` — deep coverage of I/O and
complex statement emission paths (WRITE/READ variants, OPEN specifiers,
WHERE, struct definitions, common block source).

These tests exercise the previously-uncovered branches of the emitter
to raise coverage beyond the basic control-flow tests in
``test_cpp_emitter.py``.
"""

import json

import pytest

from src.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock, CppFunction, CppParam,
    CppVarDecl, CppExprStmt, CppReturn, CppCompound, CppIf, CppFor,
    CppWhile, CppGoto, CppLabel, CppSwitch, CppCase, CppBreak,
    CppContinue, CppGlobalVar, CppCommonBlock, CppCommonMember,
    CppWriteStmt, CppReadStmt, CppOpenStmt, CppCloseStmt, CppInquireStmt,
    CppRewindStmt, CppBackspaceStmt, CppEndfileStmt, CppWhereStmt,
    CppElsewhere, CppForallStmt, CppForallIndex, CppStructDef,
    CppStructMember, CppIolengthStmt, CppStatement, CppDefinedIoWriteStmt,
)
from src.cpp_ir.expressions import (
    CppBinaryOp, CppVariableRef, CppLiteral, CppFunctionCall,
    CppMemberAccess, CppArrayRef, CppConditional, CppFortranArrayRef,
)
from src.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType, CppStringType, CppNamedType,
)
from src.cpp_ir.emitter import (
    emit_translation_unit, emit_common_blocks_source,
    emit_common_blocks_header, emit_header, extract_line_map, _render_iostat_arg,
)

from src.diagnostics import SourceLocation
from src.pipeline_utils import PipelineError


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


@pytest.mark.parametrize(("statement_type", "operation"), [
    (CppRewindStmt, "rewind"), (CppBackspaceStmt, "backspace"), (CppEndfileStmt, "endfile"),
])
@pytest.mark.parametrize(("status", "message", "error_label", "expected"), [
    ("", "", None, "{call};"),
    ("ios", "", None, "{call}.iostat(ios);"),
    ("ios", "msg", None, "{call}.iostat(ios).iomsg(msg);"),
    ("", "", 91, "if (!{call}.exec()) goto label_91;"),
    ("ios", "", 91, "if (!{call}.iostat(ios).exec()) goto label_91;"),
    ("ios", "msg", 91, "if (!{call}.iostat(ios).iomsg(msg).exec()) goto label_91;"),
])
def test_positioning_statement_keeps_the_status_and_performs_the_error_jump(
    statement_type, operation, status, message, error_label, expected,
):
    statement = statement_type(unit="unit", iostat_var=status, iomsg_var=message, err_label=error_label)
    cpp = _emit_func(_func(body=[statement]))
    call = f"f2c::{operation}(unit)"
    assert [line.strip() for line in cpp.splitlines() if call in line] == [expected.format(call=call)]


def test_open_keeps_typed_character_specifiers_and_status_lvalue():
    option_names = ("file", "status", "access", "form", "action", "position", "delim", "sign", "pad", "blank")
    options = {f"{name}_expr": CppVariableRef(name=f"source_{name}") for name in option_names}
    statement = CppOpenStmt(
        unit="ignored_unit", newunit_var="available", err_label=91, recl="record_size",
        iostat_var=CppMemberAccess(target=CppVariableRef(name="state"), member="status"),
        **options,
    )
    cpp = _emit_func(_func(body=[statement]))
    assert (
        "if (!f2c::open().newunit(available).file(source_file).status(source_status)"
        ".access(source_access).form(source_form).recl(record_size).action(source_action)"
        ".position(source_position).delim(source_delim).sign(source_sign).pad(source_pad)"
        ".blank(source_blank).iostat(state.status).exec()) goto label_91;"
    ) in cpp
    assert "ignored_unit" not in cpp


def test_open_keeps_a_legacy_filename_call_and_quotes_literal_modes():
    statement = CppOpenStmt(unit="8", file="filename()", delim="QUOTE", sign="PLUS", pad="YES", blank="ZERO")
    cpp = _emit_func(_func(body=[statement]))
    assert 'f2c::open(8).file(filename()).delim("QUOTE").sign("PLUS").pad("YES").blank("ZERO");' in cpp


def test_close_accommodates_no_status_and_takes_the_expression_over_text():
    body = [CppCloseStmt(unit="input"), CppCloseStmt(unit="output", status="DELETE",
            status_expr=CppVariableRef(name="close_mode"))]
    cpp = _emit_func(_func(body=body))
    assert "f2c::close(input);" in cpp
    assert "f2c::close(output).status(close_mode);" in cpp
    assert "DELETE" not in cpp


def test_file_inquiry_distinguishes_literal_and_expression_and_routes_the_error():
    body = [
        CppInquireStmt(file="input.txt", exist_var="exists"),
        CppInquireStmt(file_expr=CppVariableRef(name="path"), size_var="length",
                       access_var="mode", iostat_var="status", err_label=91),
        CppInquireStmt(),
    ]
    cpp = _emit_func(_func(body=body))
    assert 'f2c::inquire_file("input.txt").exist(exists);' in cpp
    assert (
        "if (!f2c::inquire_file(path).size(length).access(mode.data(), mode.capacity())"
        ".iostat(status).exec()) goto label_91;"
    ) in cpp
    assert "// INQUIRE: no unit or file" in cpp


def test_nonadvancing_read_sets_size_message_decimal_and_end_of_record_handler():
    statement = CppReadStmt(
        unit="input", fmt='"(I3)"', items=[CppVariableRef(name="value")], advance="no",
        iomsg_var="message", iostat_var="status", size_var="size", eor_label=77,
        decimal_expr=CppVariableRef(name="decimal_mode"),
    )
    cpp = _emit_func(_func(body=[statement]))
    assert (
        'auto _f2c_r = f2c::read(input, "(I3)").iostat(status).iomsg(message).advance("NO")'
        '.decimal(decimal_mode).eor(77).size(size);'
    ) in cpp
    assert cpp.index("_f2c_r, value;") < cpp.index("if (_f2c_r.eor()) goto label_77;")


def test_external_read_quotes_literal_decimal_mode():
    stmt = CppReadStmt(unit="input", decimal="COMMA", items=[CppVariableRef(name="fraction")])
    cpp = _emit_func(_func(body=[stmt]))
    assert 'f2c::read(input).decimal("COMMA"), fraction;' in cpp


@pytest.mark.parametrize(("read_options", "expected_branches"), [
    ({"iostat_var": "status", "iomsg_var": "message", "end_label": 80},
     ["_f2c_nml.iostat(status);", "_f2c_nml.iomsg(message);", "if (_f2c_nml.was_eof()) goto label_80;"]),
    ({"err_label": 90}, ["if (!_f2c_nml.ok()) goto label_90;"]),
])
def test_internal_namelist_read_binds_builder_before_branching(read_options, expected_branches):
    statement = CppReadStmt(
        internal_file="buffer", nml_group="settings",
        namelist_items=[("counter", CppVariableRef(name="counter"))], **read_options,
    )
    cpp = _emit_func(_func(body=[statement]))
    start = cpp.index('auto _f2c_nml = f2c::read_namelist_internal(buffer, "settings");')
    add = cpp.index('_f2c_nml.add("counter", counter);', start)
    branches = [line.strip() for line in cpp[add:].splitlines()[1:] if "_f2c_nml" in line]
    assert branches == expected_branches


def test_internal_namelist_write_keeps_status_and_message_sinks():
    statement = CppWriteStmt(
        internal_file="buffer", nml_group="settings", iostat_var="status", iomsg_var="message",
        namelist_items=[("counter", CppVariableRef(name="counter"))],
    )
    cpp = _emit_func(_func(body=[statement]))
    assert (
        'f2c::write_namelist_internal(buffer, "settings").add("counter", counter)'
        '.iostat(status).iomsg(message);'
    ) in cpp


def test_read_and_write_materialize_a_character_array_format_with_the_array_helper():
    read = CppReadStmt(unit="input", fmt_expr=CppVariableRef(name="read_formats"),
                       fmt_expr_is_array=True, items=[CppVariableRef(name="value")])
    write = CppWriteStmt(unit="output", fmt_expr=CppVariableRef(name="write_formats"),
                         fmt_expr_is_array=True, items=[CppVariableRef(name="value")])
    cpp = _emit_func(_func(body=[read, write]))
    assert cpp.count("f2c::_array_fmt_text(") == 2
    assert cpp.index("f2c::_array_fmt_text(read_formats)") < cpp.index("f2c::read(input, _f2c_fmt_s), value;")
    assert cpp.index("f2c::_array_fmt_text(write_formats)") < cpp.index("f2c::write(output, _f2c_fmt_s), value;")
    assert "_f2c_fmt_s.c_str()" not in cpp


@pytest.mark.parametrize(("array_ref", "element"), [
    (CppArrayRef, "format_words[2]"), (CppFortranArrayRef, "format_words(2)"),
])
def test_read_hollerith_array_element_binds_the_array_alongside_the_element(array_ref, element):
    ref = array_ref(name="format_words", indices=[CppLiteral(value="2")])
    statement = CppReadStmt(unit="input", fmt_expr=ref, fmt_expr_is_char=False)
    cpp = _emit_func(_func(body=[statement]))
    assert f"const auto& _f2c_fmt = {element};" in cpp
    assert "f2c::hollerith_format_text(format_words, _f2c_fmt)" in cpp
    assert "f2c::read(input, _f2c_fmt_s.c_str());" in cpp


def test_read_hollerith_scalar_uses_the_storage_width():
    operand = CppVariableRef(name="format_word")
    statement = CppReadStmt(unit="input", fmt_expr=operand, fmt_expr_is_char=False)
    cpp = _emit_func(_func(body=[statement]))
    assert "const auto& _f2c_fmt = format_word;" in cpp
    assert "reinterpret_cast<const char*>(&_f2c_fmt), sizeof(_f2c_fmt)" in cpp
    assert "f2c::read(input, _f2c_fmt_s.c_str());" in cpp


def test_internal_array_read_passes_conditional_format_directly_and_routes_end_label():
    fmt = CppConditional(condition=CppVariableRef(name="wide"),
                         when_true=CppLiteral(value='"(I5)"'), when_false=CppLiteral(value='"(I2)"'))
    statement = CppReadStmt(
        internal_file="records", internal_file_array=True, fmt_expr=fmt,
        iostat_var="status", iomsg_var="message", decimal_expr=CppVariableRef(name="mode"),
        end_label=28, items=[CppVariableRef(name="value")],
    )
    cpp = _emit_func(_func(body=[statement]))
    assert (
        'auto _f2c_rd = f2c::sscanf_array(records, (wide ? "(I5)" : "(I2)"))'
        '.iostat(status).iomsg(message).decimal(mode).end(28);'
    ) in cpp
    assert cpp.index("_f2c_rd, value;") < cpp.index("if (_f2c_rd.was_eof()) goto label_28;")
    assert "const std::string" not in cpp


def test_internal_read_quotes_the_decimal_mode_without_a_runtime_expression():
    statement = CppReadStmt(internal_file="record", decimal="COMMA", end_label=42)
    cpp = _emit_func(_func(body=[statement]))
    assert 'auto _f2c_rd = f2c::sscanf(record).decimal("COMMA").end(42);' in cpp
    assert "if (_f2c_rd.was_eof()) goto label_42;" in cpp
    assert "_f2c_rd," not in cpp


def test_write_preserves_default_and_explicit_integer_widths_in_an_unformatted_record():
    stmt = CppWriteStmt(unit="output", unformatted=True, int_width=8, items=[
        CppLiteral(value="16", lit_type="INTEGER"),
        CppLiteral(value="f2c_i4(32)", lit_type="INTEGER", explicit_type=True),
        CppVariableRef(name="already_typed"),
    ])
    cpp = _emit_func(_func(body=[stmt]))
    assert "f2c::write(output).unformatted(), f2c_i8(16), f2c_i4(32), already_typed;" in cpp
    assert "f2c_i8(f2c_i4(" not in cpp


@pytest.mark.parametrize(("extra", "expected"), [
    ({}, 'f2c::write(output, "(\'text\')", f2c::literal);'),
    ({"pos": "offset"}, 'f2c::write(output, "(\'text\')").pos(offset);'),
    ({"iomsg_var": "error_message"}, 'f2c::write(output, "(\'text\')").iomsg(error_message);'),
    ({"advance": "NO"}, 'f2c::write(output, "(\'text\')").advance("NO");'),
])
def test_write_literal_fast_path_is_reserved_for_transfers_without_builder_options(extra, expected):
    statement = CppWriteStmt(unit="output", fmt='"(\'text\')"', **extra)
    cpp = _emit_func(_func(body=[statement]))
    assert [line.strip() for line in cpp.splitlines() if "f2c::write(output" in line] == [expected]


def test_write_checks_iostat_after_the_transfer_even_when_the_list_is_empty():
    stmt = CppWriteStmt(unit="output", iostat_var="status", err_label=60, end_label=70)
    cpp = _emit_func(_func(body=[stmt]))
    assert cpp.index("f2c::write(output).iostat(status);") < cpp.index("if (status < 0) goto label_70;")
    assert cpp.index("if (status < 0) goto label_70;") < cpp.index("if (status != 0) goto label_60;")


def test_iolength_assignment_uses_the_precomputed_length_or_zero():
    cpp = _emit_func(_func(body=[
        CppIolengthStmt(target="active", length=CppLiteral(value="24")),
        CppIolengthStmt(target="empty"),
    ]))
    assert "active = 24;" in cpp
    assert "empty = 0;" in cpp


def test_unknown_statement_reports_its_type_instead_of_disappearing():
    class UnhandledStatement(CppStatement):
        pass

    with pytest.raises(PipelineError, match="no emission rule for statement type UnhandledStatement"):
        _emit_func(_func(body=[UnhandledStatement()]))


def test_unset_iostat_has_no_designator():
    assert _render_iostat_arg(None) == ""


@pytest.mark.parametrize(("is_read", "terminate", "advance", "continue_record"), [
    (False, False, "", True), (False, True, "no", True),
    (False, True, "yes", False), (True, False, "no", False),
])
def test_defined_io_continues_the_record_before_a_nonterminating_write_only(
    is_read, terminate, advance, continue_record,
):
    statement = CppDefinedIoWriteStmt(
        proc_symbol="transfer", object_expr=CppVariableRef(name="item"),
        is_read=is_read, terminate=terminate, advance=advance,
    )
    cpp = _emit_func(_func(body=[statement]))
    call = (
        "transfer((void*)(&(item)), (void*)&_f2c_dtio_unit, (void*)_f2c_dtio_iotype, "
        "(void*)&_f2c_dtio_vlist, &_f2c_dtio_iostat, (void*)_f2c_dtio_iomsg.data(), 2, 256);"
    )
    assert call in cpp
    assert "f2c_i4 _f2c_dtio_unit = 6;" in cpp
    assert "f2c::array<f2c_i4, 1, f2c::abi> _f2c_dtio_vlist = {};" in cpp
    assert 'f2c::fstring<256> _f2c_dtio_iomsg = "";' in cpp
    if continue_record:
        assert cpp.index("f2c::listdirected_continue(6);") < cpp.index(call)
    else:
        assert "f2c::listdirected_continue" not in cpp


def test_defined_io_for_an_internal_file_brackets_the_callee_and_uses_caller_sinks():
    iotype = 'DTlead"\\tail'
    statement = CppDefinedIoWriteStmt(
        proc_symbol="transfer", object_expr=CppVariableRef(name="pointer"),
        object_is_descriptor=True, internal_file="buffer", iotype=iotype,
        iostat_var=CppMemberAccess(target=CppVariableRef(name="state"), member="code"),
        iomsg_var="message", int_width=8,
    )
    cpp = _emit_func(_func(body=[statement]))
    call = "transfer(f2c::target_object(pointer), (void*)&_f2c_dtio_unit,"
    assert cpp.index("f2c::internal_io_begin();") < cpp.index(call) < cpp.index("f2c::internal_io_end(buffer);")
    assert "f2c_i8 _f2c_dtio_unit = f2c::internal_unit_number;" in cpp
    assert f"char _f2c_dtio_iotype[] = {json.dumps(iotype)};" in cpp
    assert f"&(state.code), ((void*)(message).data()), {len(iotype)}, static_cast<f2c_i8>((message).size())" in cpp
    assert "_f2c_dtio_iomsg" not in cpp


@pytest.mark.parametrize("use_explicit_descriptor", [False, True])
def test_deferred_defined_io_looks_up_the_binding_and_passes_the_existing_abi_slot(use_explicit_descriptor):
    lookup = CppVariableRef(name="descriptor") if use_explicit_descriptor else None
    statement = CppDefinedIoWriteStmt(
        dispatch_binding="formatted_read", dispatch_expr=lookup,
        object_expr=CppVariableRef(name="dtv_slot"), object_is_abi_arg=True,
        unit="connected_unit", is_read=True,
    )
    cpp = _emit_func(_func(body=[statement]))
    expected_lookup = "descriptor" if use_explicit_descriptor else "dtv_slot"
    assert (
        '(*reinterpret_cast<void(*)(void*, void*, void*, void*, void*, void*, f2c_i4, f2c_i4)>'
        f'(f2c::poly_binding_addr({expected_lookup}, "formatted_read")))(dtv_slot, '
        '(void*)&_f2c_dtio_unit,'
    ) in cpp
    assert "f2c_i4 _f2c_dtio_unit = connected_unit;" in cpp
    assert "&(dtv_slot)" not in cpp


def test_case_labels_share_one_body_with_its_own_declaration_scope():
    stmt = CppSwitch(expr_obj=CppVariableRef(name="selector"), cases=[
        CppCase(value="1", extra_labels=["2"], body=[
            CppVarDecl(name="temporary", type=_int32(), init_expr=CppLiteral(value="3")), CppBreak(),
        ]),
        CppCase(value="4"),
        CppCase(is_default=True, body=[CppReturn()]),
    ])
    cpp = _emit_func(_func(body=[stmt]))
    begin = cpp.index("case 1:")
    end = cpp.index("default:", begin)
    assert [line.strip() for line in cpp[begin:end].splitlines() if line.strip()] == [
        "case 1:", "case 2: {", "f2c_integer temporary = 3;", "break;", "}", "case 4:", "break;",
    ]
    assert "switch (selector) {" in cpp
    assert "default:\n            return;" in cpp


@pytest.mark.parametrize("with_else", [False, True])
def test_nested_if_chain_keeps_each_condition_and_an_optional_final_else(with_else):
    last = CppIf(cond_obj=CppVariableRef(name="third"),
                 then_body=[CppExprStmt(expr_obj="handle_third()")],
                 else_body=[CppExprStmt(expr_obj="handle_other()")] if with_else else [])
    second = CppIf(cond_obj=CppVariableRef(name="second"),
                   then_body=[CppExprStmt(expr_obj="handle_second()")], else_body=[last])
    first = CppIf(cond_obj=CppVariableRef(name="first"),
                  then_body=[CppExprStmt(expr_obj="handle_first()")], else_body=[second])
    cpp = _emit_func(_func(body=[first]))
    assert [line.strip() for line in cpp.splitlines() if "if (" in line] == [
        "if (first) {", "} else if (second) {", "} else if (third) {",
    ]
    assert ("} else {" in cpp) is with_else
    assert ("handle_other();" in cpp) is with_else


def test_source_map_deduplicates_locations_and_round_trips_escaped_filenames():
    path = 'checkout\\path/"named".f90'
    positions = [None, SourceLocation(path), SourceLocation(path, 7, 2),
                 SourceLocation(path, 7, 9), SourceLocation(line=8)]
    statements = []
    for index, location in enumerate(positions):
        statement = CppExprStmt(expr_obj=f"step_{index}()")
        statement.source_loc = location
        statements.append(statement)
    tu = _tu(functions=[_func(body=statements)])

    assert extract_line_map(emit_translation_unit(tu)) == []
    cpp = emit_translation_unit(tu, source_map=True)
    mapping = extract_line_map(cpp)
    assert [(point["in_file"], point["in_line"]) for point in mapping] == [(path, 7), ("", 8)]
    lines = cpp.splitlines()
    assert [lines[point["out_line"]].strip() for point in mapping] == ["step_2();", "step_4();"]
