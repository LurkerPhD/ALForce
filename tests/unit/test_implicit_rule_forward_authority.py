"""
Forward ``(type, kind) → CppType`` convergence for implicit-typing rule values
(audit round 18 F-2).

Two consumers answered "what C++ type does this IMPLICIT rule mean?" and had
drifted apart on kinded rules:

  * ``ImplicitResolverPass._fort_str_to_cpp`` — implicitly-typed variables,
    undeclared dummies and FUNCTION return types.
  * ``ParamCollectPass._param_target_type`` — a PARAMETER whose declaration
    carries no explicit type (a meta declaration has ``fortran_type=""``), so
    its type comes from the declaring unit's IMPLICIT rules.

``type_mapping.fortran_rule_to_cpp_type`` is now the single authority both
call.  These tests pin the authority's output and, more importantly, assert
the two consumers agree for every rule value the parser can produce — the
disagreement itself is the regression.

Also pins the COMMON-member ``TYPE*N`` mapping (``common_lowering``) against
the ``fortran_scalar_cpp_name``/``fortran_scalar_size`` authorities: the
hand-written table it replaced mislabelled INTEGER*1/INTEGER*16 as
``f2c_i4``, REAL*16 as ``f2c_r4``, LOGICAL*8 as ``f2c_l4`` and
COMPLEX*32 as ``f2c_c8``.
"""

import pytest
from types import SimpleNamespace

from src.type_mapping import (
    TypeMappingFlags,
    fortran_rule_to_cpp_type,
    fortran_scalar_cpp_name,
    fortran_scalar_size,
)
from src.cpp_ir.cpp_types import CppFundamentalType, CppStringType

_FLAGS = [
    TypeMappingFlags(int_width=4, real_width=4),
    TypeMappingFlags(int_width=8, real_width=8),
    TypeMappingFlags(int_width=4, real_width=8),
    TypeMappingFlags(int_width=8, real_width=4),
]

# Rule values the parser can actually produce: the bare spellings, plus a
# ``*N`` for each base the IMPLICIT parser threads a kind through
# (COMPLEX*N is halved at parse time — component kind).
#
# CHARACTER*N is listed too.  It is the one base whose kind is a LENGTH
# rather than a width, and the earlier version of this list carried only
# ``("CHARACTER", 0)`` — so the parametrization encoded the defect as the
# spec and stayed green while ``IMPLICIT CHARACTER*10`` silently lost its
# length (audit R27-3).  A base whose kind the parser can carry belongs here
# with a non-default kind, or the guard cannot see the branch at all.
_RULES = [
    ("INTEGER", 0), ("INTEGER", 1), ("INTEGER", 2), ("INTEGER", 4),
    ("INTEGER", 8), ("INTEGER", 16),
    ("REAL", 0), ("REAL", 4), ("REAL", 8), ("REAL", 16),
    ("LOGICAL", 0), ("LOGICAL", 1), ("LOGICAL", 2), ("LOGICAL", 4),
    ("LOGICAL", 8), ("LOGICAL", 16),
    ("COMPLEX", 0), ("COMPLEX", 4), ("COMPLEX", 8),
    ("CHARACTER", 0), ("CHARACTER", 1), ("CHARACTER", 10), ("CHARACTER", 20),
    ("DOUBLE PRECISION", 0), ("DOUBLE", 0), ("BYTE", 0),
]


def _param_rule_type(rule, flags, vname="kx"):
    """Type ParamCollectPass assigns to an untyped PARAMETER under *rule*.

    Drives the real pass method with the minimal HIR shape it reads: a unit
    whose IMPLICIT declaration carries *rule* for *vname*'s first letter, a
    meta PARAMETER declaration symbol (``fortran_type=""``) and a symbol
    table that has no entry for the name.
    """
    from src.hir.nodes import HirDeclaration, HirSymbol
    from src.passes.param_collect_pass import ParamCollectPass
    from src.symbol_table import ScopedSymbolTable

    letter = vname[0]
    hu = SimpleNamespace(
        name="U", file_id="f",
        body=[HirDeclaration(var_type="IMPLICIT", implicit_rules={letter: rule})],
    )
    sym = HirSymbol(name=vname, cpp_name=vname, fortran_type="", cpp_type=None)
    stmt = SimpleNamespace(kind=0)
    ctx = SimpleNamespace(global_symbols=ScopedSymbolTable())
    return ParamCollectPass()._param_target_type(
        sym, stmt, vname, ctx, flags, hu)


def _kind(t):
    return (getattr(t, "name", t), getattr(t, "size", None))


class TestAuthority:
    """``fortran_rule_to_cpp_type`` output for the kinded rules."""

    @pytest.mark.parametrize("rule,name,size,alias_default", [
        # ``alias_default``: when the kind EQUALS the flag's default width the
        # plain ctor name is kept (INTEGER*4@-i4, REAL*8@-r8) — same
        # underlying type, historical "default kind" identity.
        (("INTEGER", 1), "f2c_i1", 1, False),
        (("INTEGER", 2), "f2c_i2", 2, False),
        (("INTEGER", 4), "f2c_i4", 4, True),
        (("INTEGER", 8), "f2c_i8", 8, True),
        (("INTEGER", 16), "f2c_i16", 16, False),
        (("REAL", 4), "f2c_r4", 4, True),
        (("REAL", 8), "f2c_r8", 8, True),
        (("REAL", 16), "f2c_r16", 16, False),
        # LOGICAL*N are distinct storage types in the runtime — the width
        # must never collapse to the default integer width.
        (("LOGICAL", 1), "f2c_l1", 1, False),
        (("LOGICAL", 2), "f2c_l2", 2, False),
        (("LOGICAL", 8), "f2c_l8", 8, False),
        (("LOGICAL", 16), "f2c_l16", 16, False),
        # COMPLEX rule kinds are the COMPONENT width (parser halves *N).
        (("COMPLEX", 4), "f2c_c8", 8, False),
        (("COMPLEX", 8), "f2c_c16", 16, False),
    ])
    def test_kinded_rules_keep_their_width(self, rule, name, size,
                                           alias_default):
        base, kind = rule
        for flags in _FLAGS:
            t = fortran_rule_to_cpp_type(rule, flags)
            assert t.size == size, (rule, flags)
            if alias_default:
                default = flags.int_width if base == "INTEGER" \
                    else flags.real_width
                if kind == default:
                    continue
            assert t.name == name, (rule, flags)

    @pytest.mark.parametrize("flags,bare_int,bare_real", [
        (TypeMappingFlags(int_width=4, real_width=4), "f2c_i4", "f2c_r4"),
        (TypeMappingFlags(int_width=8, real_width=8), "f2c_i8", "f2c_r8"),
    ])
    def test_bare_rules_follow_the_flags(self, flags, bare_int, bare_real):
        assert fortran_rule_to_cpp_type(("INTEGER", 0), flags).name == bare_int
        assert fortran_rule_to_cpp_type(("INTEGER", 0), flags).size \
            == flags.int_width
        assert fortran_rule_to_cpp_type(("REAL", 0), flags).name == bare_real
        assert fortran_rule_to_cpp_type(("REAL", 0), flags).size \
            == flags.real_width
        assert fortran_rule_to_cpp_type(("LOGICAL", 0), flags).size \
            == flags.int_width

    def test_default_width_kind_names_its_own_width(self):
        """An explicit kind that IS the default names that width explicitly.

        ``INTEGER*4`` under -i4 is the same C++ type as the bare ``INTEGER``
        there, but its name is still the width it declares — the historical
        "default kind keeps the plain spelling" identity is gone, because a
        plain spelling is exactly what a build-time macro used to decide.
        """
        f_i4 = TypeMappingFlags(int_width=4, real_width=4)
        assert fortran_rule_to_cpp_type(("INTEGER", 4), f_i4).name == "f2c_i4"
        assert fortran_rule_to_cpp_type(("REAL", 4), f_i4).name == "f2c_r4"
        # REAL*8 is 8 bytes whatever the -r8 flag says, and now says so.
        f_r8 = TypeMappingFlags(int_width=4, real_width=8)
        assert fortran_rule_to_cpp_type(("REAL", 8), f_r8).name == "f2c_r8"
        assert fortran_rule_to_cpp_type(("REAL", 8), f_r8).size == 8
        f_r4 = TypeMappingFlags(int_width=4, real_width=4)
        assert fortran_rule_to_cpp_type(("REAL", 8), f_r4).name == "f2c_r8"

    def test_bare_string_and_list_rule_shapes(self):
        """The historical bare-string and JSON list forms are accepted."""
        f = TypeMappingFlags(int_width=4, real_width=4)
        assert fortran_rule_to_cpp_type("INTEGER", f).name == "f2c_i4"
        assert fortran_rule_to_cpp_type("REAL", f).name == "f2c_r4"
        assert fortran_rule_to_cpp_type(["REAL", 8], f).name == "f2c_r8"
        assert fortran_rule_to_cpp_type(("DOUBLE PRECISION", 0), f).name \
            == "f2c_r8"
        # CHARACTER answers a CppStringType, not a CppFundamentalType, so it
        # has no ``.name`` — assert the structural node and its length.  The
        # node class matters: the emitter's string-only handling keys on
        # ``isinstance(t, CppStringType)``, so a fundamental merely SPELLED
        # ``f2c::fstring<n>`` would lose every one of those decisions.
        bare = fortran_rule_to_cpp_type(("CHARACTER", 0), f)
        assert isinstance(bare, CppStringType) and bare.length == 1
        kinded = fortran_rule_to_cpp_type(("CHARACTER", 10), f)
        assert isinstance(kinded, CppStringType) and kinded.length == 10

    def test_unknown_base_raises(self):
        from src.pipeline_utils import PipelineError
        with pytest.raises(PipelineError):
            fortran_rule_to_cpp_type(("NONSENSE", 0), _FLAGS[0])


class TestConsumersAgree:
    """The two rule consumers must produce the SAME CppType."""

    @pytest.mark.parametrize("rule", _RULES)
    def test_resolver_and_param_collect_agree(self, rule):
        from src.passes.implicit_resolver import ImplicitResolverPass
        for flags in _FLAGS:
            resolver = ImplicitResolverPass._fort_str_to_cpp(rule, flags)
            param = _param_rule_type(rule, flags)
            assert _kind(resolver) == _kind(param), \
                f"rule {rule} under i{flags.int_width}/r{flags.real_width}: " \
                f"resolver={_kind(resolver)} param={_kind(param)}"

    @pytest.mark.parametrize("rule", _RULES)
    def test_both_consumers_use_the_authority(self, rule):
        from src.passes.implicit_resolver import ImplicitResolverPass
        for flags in _FLAGS:
            expected = _kind(fortran_rule_to_cpp_type(rule, flags))
            assert _kind(ImplicitResolverPass._fort_str_to_cpp(rule, flags)) \
                == expected
            assert _kind(_param_rule_type(rule, flags)) == expected


class TestCommonMemberKindedType:
    """``common_lowering._kind_suffixed_type`` delegates to the authorities."""

    @pytest.mark.parametrize("spelling,name,size", [
        ("INTEGER*1", "f2c_i1", 1),
        ("INTEGER*2", "f2c_i2", 2),
        ("INTEGER*4", "f2c_i4", 4),
        ("INTEGER*8", "f2c_i8", 8),
        ("INTEGER*16", "f2c_i16", 16),
        ("REAL*4", "f2c_r4", 4),
        ("REAL*8", "f2c_r8", 8),
        ("REAL*16", "f2c_r16", 16),
        ("LOGICAL*1", "f2c_l1", 1),
        ("LOGICAL*2", "f2c_l2", 2),
        ("LOGICAL*4", "f2c_l4", 4),
        ("LOGICAL*8", "f2c_l8", 8),
        ("LOGICAL*16", "f2c_l16", 16),
        ("COMPLEX*8", "f2c_c8", 8),
        ("COMPLEX*16", "f2c_c16", 16),
        ("COMPLEX*32", "f2c_c32", 32),
    ])
    def test_kinded_spelling_matches_the_authorities(self, spelling, name, size):
        from src.passes.common_lowering import CommonLoweringPass
        t = CommonLoweringPass._kind_suffixed_type(spelling)
        assert t is not None, spelling
        assert _kind(t) == (name, size)
        assert _kind(t) == (
            fortran_scalar_cpp_name(spelling), fortran_scalar_size(spelling))

    @pytest.mark.parametrize("spelling", [
        "INTEGER", "REAL", "DOUBLE PRECISION", "COMPLEX", "LOGICAL",
        "CHARACTER*8", "BYTE",
    ])
    def test_non_kinded_spelling_is_not_handled_here(self, spelling):
        """Only ``TYPE*N`` reaches this helper; everything else returns None."""
        from src.passes.common_lowering import CommonLoweringPass
        assert CommonLoweringPass._kind_suffixed_type(spelling) is None


class TestBlockDataMemberDefaultType:
    """``blockdata_pass._member_info`` uses the F77 default rule, not INTEGER."""

    def _vtype_for(self, vname):
        from src.hir.nodes import HirSymbol
        from src.passes.blockdata_pass import BlockDataPass
        from src.symbol_table import ScopedSymbolTable
        sym = HirSymbol(name=vname, cpp_name=vname, fortran_type="")
        ctx = SimpleNamespace(global_symbols=ScopedSymbolTable())
        return BlockDataPass()._member_info(sym, {}, ctx)[1]

    def test_first_letter_outside_i_n_defaults_to_real(self):
        assert self._vtype_for("alpha") == "REAL"
        assert self._vtype_for("zzz") == "REAL"

    def test_first_letter_inside_i_n_defaults_to_integer(self):
        assert self._vtype_for("kount") == "INTEGER"
        assert self._vtype_for("n") == "INTEGER"

    def test_declared_type_still_wins(self):
        from src.hir.nodes import HirSymbol
        from src.passes.blockdata_pass import BlockDataPass
        from src.symbol_table import ScopedSymbolTable
        sym = HirSymbol(name="alpha", cpp_name="alpha", fortran_type="INTEGER*2")
        ctx = SimpleNamespace(global_symbols=ScopedSymbolTable())
        assert BlockDataPass()._member_info(sym, {}, ctx)[1] == "INTEGER*2"
