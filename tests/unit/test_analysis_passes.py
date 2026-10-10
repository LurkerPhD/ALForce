"""
Unit tests for Phase-2 analysis passes (audit C3) plus the C1 call-arity
diagnostic folded into CalleeSignaturePass.
"""

from src.passes.infrastructure import PassContext, DefSite
from src.passes.callee_signature_pass import CalleeSignaturePass
from src.passes.array_result_pass import ArrayResultPass
from src.passes.call_arg_count import CallArgCountPass
from src.passes.format_collector import FormatCollectorPass
from src.passes.cross_file_map import CrossFileMapPass
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirParam, HirCall, HirCallArg, HirFormat,
    HirVariable, HirLiteral, HirReturn, HirSymbol, HirDim,
)


def _sub(name, params=None, body=None, file_id="f1"):
    return HirUnit(kind=HirUnitKind.SUBROUTINE, name=name,
                   params=params or [], body=body or [], file_id=file_id)


def _call(name, nargs):
    args = [HirCallArg(expr=HirVariable(name=f"a{i}"))
            for i in range(nargs)]
    return HirCall(name=name, args=args)


class TestCalleeSignatureArityDiagnostic:
    def test_excess_args_warns_c001(self):
        callee = _sub("callee", params=[HirParam(name="x")])
        caller = _sub("caller", body=[_call("callee", 3)])
        ctx = PassContext()
        ctx.hir_units = [callee, caller]
        result = CalleeSignaturePass().run(ctx, {})
        codes = {d.code for d in result.diagnostics.warnings()}
        assert "C001" in codes

    def test_exact_args_no_warning(self):
        callee = _sub("callee", params=[HirParam(name="x")])
        caller = _sub("caller", body=[_call("callee", 1)])
        ctx = PassContext()
        ctx.hir_units = [callee, caller]
        result = CalleeSignaturePass().run(ctx, {})
        codes = {d.code for d in result.diagnostics.warnings()}
        assert "C001" not in codes
        assert "C002" not in codes

    def test_missing_required_arg_warns_c002(self):
        callee = _sub("callee", params=[HirParam(name="x"),
                                        HirParam(name="y")])
        caller = _sub("caller", body=[_call("callee", 1)])
        ctx = PassContext()
        ctx.hir_units = [callee, caller]
        result = CalleeSignaturePass().run(ctx, {})
        codes = {d.code for d in result.diagnostics.warnings()}
        assert "C002" in codes

    def test_unknown_callee_no_warning(self):
        caller = _sub("caller", body=[_call("external_routine", 5)])
        ctx = PassContext()
        ctx.hir_units = [caller]
        result = CalleeSignaturePass().run(ctx, {})
        assert not list(result.diagnostics.warnings())

    def test_optional_params_not_required(self):
        callee = _sub("callee", params=[HirParam(name="x"),
                                        HirParam(name="y", is_optional=True)])
        caller = _sub("caller", body=[_call("callee", 1)])
        ctx = PassContext()
        ctx.hir_units = [callee, caller]
        result = CalleeSignaturePass().run(ctx, {})
        codes = {d.code for d in result.diagnostics.warnings()}
        assert "C002" not in codes


class TestArrayResultPass:
    """The symbol table's declared element type is ``HirSymbol``.

    The fixtures declare through ``declare_current``, whose contract is a
    ``HirSymbol`` — earlier they hand-rolled a duck-typed stand-in carrying
    only the attributes the pass happened to read at the time, so the pass
    grew a second reader (the result's declared ``dimensions``, which the
    caller re-renders its own result temp from) and the stand-in broke on a
    contract it never modelled.  Declare the real element type instead.
    """

    def test_detects_array_result(self):
        fn = HirUnit(kind=HirUnitKind.FUNCTION, name="arr_fn",
                     result_name="res", file_id="f1")
        ctx = PassContext()
        ctx.hir_units = [fn]
        ctx.global_symbols.enter_scope("arr_fn")
        sym = HirSymbol(name="res", is_array=True,
                        dimensions=[HirDim(lower=1, upper=10)])
        ctx.global_symbols.declare_current("res", sym)
        ctx.global_symbols.set_current_unit(None)
        ArrayResultPass().run(ctx, {})
        assert "arr_fn" in ctx.array_result_functions

    def test_scalar_result_not_detected(self):
        fn = HirUnit(kind=HirUnitKind.FUNCTION, name="scalar_fn",
                     result_name="res", file_id="f1")
        ctx = PassContext()
        ctx.hir_units = [fn]
        ctx.global_symbols.enter_scope("scalar_fn")
        sym = HirSymbol(name="res", is_array=False)
        ctx.global_symbols.declare_current("res", sym)
        ctx.global_symbols.set_current_unit(None)
        ArrayResultPass().run(ctx, {})
        assert "scalar_fn" not in ctx.array_result_functions


class TestCallArgCountPass:
    def test_counts_max_args_per_callee(self):
        body = [_call("sub", 2), _call("sub", 3), _call("other", 1)]
        hu = _sub("caller", body=body)
        ctx = PassContext()
        ctx.hir_units = [hu]
        CallArgCountPass().run(ctx, {})
        assert ctx.call_arg_counts["sub"] == 3
        assert ctx.call_arg_counts["other"] == 1

    def test_recurses_into_nested_bodies(self):
        from src.hir.nodes import HirIf
        inner = _call("nested", 2)
        stmt = HirIf(condition=HirVariable(name="c"), then_body=[inner])
        hu = _sub("caller", body=[stmt])
        ctx = PassContext()
        ctx.hir_units = [hu]
        CallArgCountPass().run(ctx, {})
        assert ctx.call_arg_counts["nested"] == 2


class TestFormatCollectorPass:
    def test_collects_format_labels_per_unit(self):
        fmt = HirFormat(label=100, format_string="(I5)")
        hu = _sub("unit_a", body=[fmt], file_id="fa")
        ctx = PassContext()
        ctx.hir_units = [hu]
        FormatCollectorPass().run(ctx, {})
        # Keyed by (file_id, unit name) — a label belongs to an executable
        # program unit, and two FILES routinely define a same-named one
        # (BLAS TESTING's sblat2.f/sblat3.f both have SCHK1).  See
        # format_collector._labels_key.
        assert ctx.format_labels[("fa", "unit_a")][100] == "(I5)"

    def test_a_same_named_unit_in_another_file_does_not_overwrite(self):
        """两个文件各有同名单元时，两份标签表都必须留存。

        只用单元名做键时后者覆盖前者 —— sblat2.f 的 `9999`（`A10`）因此
        拿到了 sblat3.f 的同名 `SCHK1` 的 `A11`。
        """
        ctx = PassContext()
        ctx.hir_units = [
            _sub("chk1", body=[HirFormat(label=9999, format_string="(A10)")],
                 file_id="fa"),
            _sub("chk1", body=[HirFormat(label=9999, format_string="(A11)")],
                 file_id="fb"),
        ]
        FormatCollectorPass().run(ctx, {})
        assert ctx.format_labels[("fa", "chk1")][9999] == "(A10)"
        assert ctx.format_labels[("fb", "chk1")][9999] == "(A11)"


class TestCrossFileMapPass:
    def test_maps_func_to_file_and_header(self):
        hu = _sub("sub1", file_id="f1")
        hu.source_file = "/proj/mis/sub1.f"
        hu2 = _sub("sub2", file_id="f2")
        hu2.source_file = "/proj/mis/sub2.f"
        ctx = PassContext()
        ctx.hir_units = [hu, hu2]
        CrossFileMapPass().run(ctx, {})
        # The value is the SET of places the name is defined — one entry per
        # defining file, since a name may have several (see DefSite).
        assert ctx.func_def_file["sub1"] == {DefSite("f1")}
        assert ctx.func_def_file["sub2"] == {DefSite("f2")}
        assert ctx.file_id_to_header["f1"] == "sub1.h"
