"""Unit tests for ``src/hir/validation.py`` — HIR structural validation.

Covers audit finding #5: the HIR layer must have a validator (the audit
reported "HIR 验证器整体缺失").  Checks are structural-only and must not
false-positive on valid Fortran input.
"""

from src.hir.nodes import (
    HirUnit, HirUnitKind, HirAssignment, HirArrayRef, HirVariable,
    HirLiteral, HirCrayPointerStmt, HirCrayPointerPair, HirIoStmt,
    HirSymbol,
)
from src.hir.validation import validate_hir_units
from src.symbol_table import ScopedSymbolTable


def _unit(body, kind=HirUnitKind.PROGRAM, name="p"):
    return HirUnit(kind=kind, name=name, body=body)


def _assign(target, value, is_stmt_func=False):
    return HirAssignment(target=target, value=value, is_stmt_func=is_stmt_func)


class TestStatementFunctionChecks:
    def test_valid_stmt_func_passes(self):
        # F(X) = X + 1  →  target is an ArrayRef with one dummy-arg index
        target = HirArrayRef(name="f", indices=[HirVariable(name="x")])
        stmt = _assign(target, HirLiteral(value=1), is_stmt_func=True)
        assert validate_hir_units([_unit([stmt])]) == []

    def test_stmt_func_with_plain_variable_target_fails(self):
        # An assignment wrongly flagged is_stmt_func but with a plain
        # variable target is structurally invalid.
        stmt = _assign(HirVariable(name="f"), HirLiteral(value=1),
                       is_stmt_func=True)
        diags = validate_hir_units([_unit([stmt])])
        assert any(d.code == "H002" for d in diags)

    def test_stmt_func_without_indices_fails(self):
        target = HirArrayRef(name="f", indices=[])
        stmt = _assign(target, HirLiteral(value=1), is_stmt_func=True)
        diags = validate_hir_units([_unit([stmt])])
        assert any(d.code == "H003" for d in diags)


class TestCrayPointerChecks:
    def test_valid_cray_pointer_passes(self):
        stmt = HirCrayPointerStmt(
            pairs=[HirCrayPointerPair(pointer_name="p", pointee_name="a")])
        assert validate_hir_units([_unit([stmt])]) == []

    def test_missing_pointer_name_fails(self):
        stmt = HirCrayPointerStmt(
            pairs=[HirCrayPointerPair(pointer_name="", pointee_name="a")])
        diags = validate_hir_units([_unit([stmt])])
        assert any(d.code == "H004" for d in diags)

    def test_missing_pointee_name_fails(self):
        stmt = HirCrayPointerStmt(
            pairs=[HirCrayPointerPair(pointer_name="p", pointee_name="")])
        diags = validate_hir_units([_unit([stmt])])
        assert any(d.code == "H005" for d in diags)


class TestUnitChecks:
    def test_function_without_name_fails(self):
        diags = validate_hir_units(
            [HirUnit(kind=HirUnitKind.FUNCTION, name="")])
        assert any(d.code == "H001" for d in diags)

    def test_contains_units_validated_recursively(self):
        inner_bad = HirAssignment(target=HirVariable(name="f"),
                                  value=HirLiteral(value=1),
                                  is_stmt_func=True)
        outer = HirUnit(kind=HirUnitKind.PROGRAM, name="p",
                        contains=[_unit([inner_bad], name="inner")])
        diags = validate_hir_units([outer])
        assert any(d.code == "H002" for d in diags)


class TestPureChecks:
    def test_pure_unit_without_io_passes(self):
        body = [_assign(HirVariable(name="x"), HirLiteral(value=1))]
        unit = HirUnit(kind=HirUnitKind.FUNCTION, name="f", is_pure=True,
                       body=body)
        assert validate_hir_units([unit]) == []

    def test_pure_unit_with_io_fails(self):
        body = [HirIoStmt(io_type="WRITE")]
        unit = HirUnit(kind=HirUnitKind.FUNCTION, name="f", is_pure=True,
                       body=body)
        diags = validate_hir_units([unit])
        assert any(d.code == "H006" for d in diags)

    def test_nonpure_unit_with_io_passes(self):
        body = [HirIoStmt(io_type="WRITE")]
        unit = HirUnit(kind=HirUnitKind.FUNCTION, name="f", body=body)
        assert validate_hir_units([unit]) == []

    def test_pure_unit_with_an_internal_file_write_passes(self):
        """F2018 15.7.1 forbids only an EXTERNAL-file-unit (or ``*``) I/O.

        An internal file is the one form the standard leaves allowed in a
        PURE procedure, and it is how json-fortran's whole
        integer/real-to-string layer is written
        (``pure subroutine integer_to_string`` — 016).  ``internal_file``
        is the HIR's authority for which form a statement is: the parser
        records the CHARACTER variable there and leaves it None for a unit
        number and for ``*``.  Measured against the reference compilers:
        gfortran accepts ``write(s,'(I0)') n`` and rejects ``write(6,*) n``
        with "IO UNIT ... must be an internal file in a PURE procedure".
        """
        body = [HirIoStmt(io_type="WRITE",
                          internal_file=HirVariable(name="s"))]
        unit = HirUnit(kind=HirUnitKind.FUNCTION, name="f", is_pure=True,
                       body=body)
        assert validate_hir_units([unit]) == []

    def test_pure_unit_with_an_external_file_write_still_fails(self):
        """The other half of the same rule — the ban must not be relaxed."""
        body = [HirIoStmt(io_type="WRITE", unit=6)]
        unit = HirUnit(kind=HirUnitKind.FUNCTION, name="f", is_pure=True,
                       body=body)
        diags = validate_hir_units([unit])
        assert any(d.code == "H006" for d in diags)


class TestNoFalsePositivesOnRealCorpus:
    def test_empty_units_pass(self):
        assert validate_hir_units([]) == []

    def test_normal_program_passes(self):
        body = [
            _assign(HirVariable(name="x"), HirLiteral(value=1)),
            _assign(HirVariable(name="x"), HirVariable(name="y")),
        ]
        assert validate_hir_units([_unit(body)]) == []


class TestNameResolutionCheckH007:
    """H007: variable references must resolve (pre-lowering gate)."""

    def _sym(self, name):
        return HirSymbol(name=name, cpp_name=name)

    def test_resolved_names_pass(self):
        syms = ScopedSymbolTable()
        syms.set_current_unit("p")
        syms.declare_current("x", self._sym("x"))
        syms.declare_current("y", self._sym("y"))
        syms.set_current_unit(None)
        body = [
            _assign(HirVariable(name="x"), HirLiteral(value=1)),
            _assign(HirVariable(name="x"), HirVariable(name="y")),
        ]
        diags = validate_hir_units(
            [_unit(body)], symbols=syms)
        assert diags == []

    def test_unresolved_name_fails(self):
        syms = ScopedSymbolTable()
        syms.set_current_unit("p")
        syms.declare_current("x", self._sym("x"))
        syms.set_current_unit(None)
        body = [_assign(HirVariable(name="x"), HirVariable(name="zz"))]
        diags = validate_hir_units([_unit(body)], symbols=syms)
        assert any(d.code == "H007" for d in diags)

    def test_external_module_import_resolves(self):
        syms = ScopedSymbolTable()
        syms.set_current_unit("p")
        syms.declare_current("x", self._sym("x"))
        syms.set_current_unit(None)
        # 'grid' is a USE-imported native-module array → external_module_use.
        ext_use = {("", "p"): {"grid": {"cpp_type": None}}}
        body = [_assign(HirVariable(name="x"),
                        HirArrayRef(name="grid", indices=[HirLiteral(value=1)]))]
        diags = validate_hir_units(
            [_unit(body)], symbols=syms, external_module_use=ext_use)
        assert diags == []

    def test_contained_unit_scoped_resolution(self):
        syms = ScopedSymbolTable()
        # outer declares 'a'; inner declares its own 'b' but references 'c'.
        syms.set_current_unit("outer")
        syms.declare_current("a", self._sym("a"))
        syms.set_current_unit(None)
        inner = _unit([_assign(HirVariable(name="b"), HirVariable(name="c"))],
                      kind=HirUnitKind.SUBROUTINE, name="inner")
        outer = HirUnit(kind=HirUnitKind.PROGRAM, name="outer",
                        contains=[inner])
        diags = validate_hir_units([outer], symbols=syms)
        assert any(d.code == "H007" for d in diags)


class TestGateEdgeCases:
    """H007/H008 gate accepts the real-corpus edge shapes (audit 3.5 gate)."""

    def _sym(self, name):
        return HirSymbol(name=name, cpp_name=name)

    def test_parameter_name_accepted(self):
        # PARAMETER names are registered after the gate; the unit's own
        # PARAMETER declaration is the authority.
        syms = ScopedSymbolTable()
        syms.set_current_unit("p")
        syms.declare_current("x", self._sym("x"))
        syms.set_current_unit(None)
        body = [_assign(HirVariable(name="x"), HirVariable(name="n1"))]
        unit = _unit(body)
        unit_params = {"p": {"n1": True}}
        diags = validate_hir_units([unit], symbols=syms, unit_params=unit_params)
        assert diags == []

    def test_keyword_arg_left_not_a_variable_ref(self):
        # ``keyword = value`` (struct constructor / intrinsic keyword): the
        # left name is not a variable reference.
        from src.hir.nodes import HirBinaryOp
        syms = ScopedSymbolTable()
        syms.set_current_unit("p")
        syms.declare_current("x", self._sym("x"))
        syms.set_current_unit(None)
        body = [HirAssignment(
            target=HirVariable(name="x"),
            value=HirBinaryOp(op="=", left=HirVariable(name="mode"),
                              right=HirLiteral(value=2)))]
        unit = _unit(body)
        diags = validate_hir_units([unit], symbols=syms)
        assert diags == []

    def test_numeric_token_name_skipped(self):
        # DATA repeat counts / complex-part literals modeled as names.
        syms = ScopedSymbolTable()
        syms.set_current_unit("p")
        syms.declare_current("x", self._sym("x"))
        syms.set_current_unit(None)
        body = [_assign(HirVariable(name="x"), HirVariable(name="2"))]
        unit = _unit(body)
        diags = validate_hir_units([unit], symbols=syms)
        assert diags == []

    def test_host_association_resolves(self):
        # A CONTAINS subprogram sees its host's local variables.
        syms = ScopedSymbolTable()
        syms.set_current_unit("outer")
        syms.declare_current("cc", self._sym("cc"))
        syms.set_current_unit(None)
        syms.set_current_unit("inner")
        syms.declare_current("b", self._sym("b"))
        syms.set_current_unit(None)
        inner = _unit([_assign(HirVariable(name="b"), HirVariable(name="cc"))],
                      kind=HirUnitKind.SUBROUTINE, name="inner")
        outer = HirUnit(kind=HirUnitKind.PROGRAM, name="outer", contains=[inner])
        diags = validate_hir_units([outer], symbols=syms)
        assert diags == []

    def test_intrinsic_module_constant_accepted(self):
        # USE, INTRINSIC-module named constant (IEEE_QUIET_NAN, ...).
        syms = ScopedSymbolTable()
        syms.set_current_unit("p")
        syms.declare_current("nan", self._sym("nan"))
        syms.set_current_unit(None)
        body = [_assign(HirVariable(name="nan"),
                        HirVariable(name="ieee_quiet_nan"))]
        unit = _unit(body)
        diags = validate_hir_units([unit], symbols=syms)
        assert diags == []


class TestNestedContainsHostChain:
    """H007 host-association chain spans nested (≥2-level) CONTAINS (review
    finding 2)."""

    def _sym(self, name):
        return HirSymbol(name=name, cpp_name=name)

    def test_grandchild_sees_top_and_mid_vars(self):
        syms = ScopedSymbolTable()
        for u in ("top", "mid", "leaf"):
            syms.enter_scope(u)
        syms.set_current_unit("top")
        syms.declare_current("t", self._sym("t"))
        syms.set_current_unit("mid")
        syms.declare_current("m", self._sym("m"))
        syms.set_current_unit("leaf")
        syms.declare_current("a", self._sym("a"))
        syms.set_current_unit(None)
        leaf = _unit(
            [_assign(HirVariable(name="a"), HirVariable(name="t")),
             _assign(HirVariable(name="a"), HirVariable(name="m"))],
            kind=HirUnitKind.SUBROUTINE, name="leaf")
        mid = HirUnit(kind=HirUnitKind.SUBROUTINE, name="mid",
                      contains=[leaf])
        top = HirUnit(kind=HirUnitKind.PROGRAM, name="top", contains=[mid])
        assert validate_hir_units([top], symbols=syms) == []

    def test_grandchild_unresolved_still_reported_once(self):
        syms = ScopedSymbolTable()
        for u in ("top", "mid", "leaf"):
            syms.enter_scope(u)
        syms.set_current_unit("leaf")
        syms.declare_current("a", self._sym("a"))
        syms.set_current_unit(None)
        leaf = _unit(
            [_assign(HirVariable(name="a"), HirVariable(name="zz"))],
            kind=HirUnitKind.SUBROUTINE, name="leaf")
        mid = HirUnit(kind=HirUnitKind.SUBROUTINE, name="mid",
                      contains=[leaf])
        top = HirUnit(kind=HirUnitKind.PROGRAM, name="top", contains=[mid])
        diags = validate_hir_units([top], symbols=syms)
        h7 = [d for d in diags if d.code == "H007"]
        assert len(h7) == 1  # not duplicated by the recursion

    def test_gate_diags_carry_source_file(self):
        syms = ScopedSymbolTable()
        syms.enter_scope("p")
        syms.set_current_unit("p")
        syms.declare_current("x", self._sym("x"))
        syms.set_current_unit(None)
        unit = _unit([_assign(HirVariable(name="x"),
                              HirVariable(name="zz"))])
        unit.source_file = "src/a.f"
        diags = validate_hir_units([unit], symbols=syms)
        h7 = [d for d in diags if d.code == "H007"]
        assert h7 and h7[0].location.file == "src/a.f"
