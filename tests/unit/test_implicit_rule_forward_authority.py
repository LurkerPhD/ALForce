"""Forward ``(type, kind) -> CppType`` convergence for implicit-typing rule values.

In Path A, ``type_mapping.fortran_rule_to_cpp_type`` and ``ImplicitEntityPass`` /
``SemanticSolvePass`` / ``StorageLifecyclePlanPass`` must agree on implicit
variable typing, untyped PARAMETER typing under IMPLICIT rules, COMMON-member
``TYPE*N`` sizing, and BLOCK DATA F77 default I-N typing.
"""

from __future__ import annotations

from pathlib import Path
import pytest

from src.cpp_ir.cpp_types import CppStringType
from src.hir.semantic_values import (
    DefaultKind,
    ExplicitCharacterLength,
    ExplicitKind,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
)
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.pipeline_utils import PipelineError
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker
from src.type_mapping import (
    TypeMappingFlags,
    fortran_rule_to_cpp_type,
    fortran_scalar_cpp_name,
    fortran_scalar_size,
)

_FLAGS = [
    TypeMappingFlags(int_width=4, real_width=4),
    TypeMappingFlags(int_width=8, real_width=8),
    TypeMappingFlags(int_width=4, real_width=8),
    TypeMappingFlags(int_width=8, real_width=4),
]

# Rules in (base, rule_kind, fortran_spelling, sample_value) form so Path A
# exercises the exact Fortran IMPLICIT syntax alongside fortran_rule_to_cpp_type.
_PATH_A_RULES = [
    (("INTEGER", 0), "INTEGER", "1"),
    (("INTEGER", 1), "INTEGER*1", "1"),
    (("INTEGER", 2), "INTEGER*2", "1"),
    (("INTEGER", 4), "INTEGER*4", "1"),
    (("INTEGER", 8), "INTEGER*8", "1"),
    (("REAL", 0), "REAL", "1.0"),
    (("REAL", 4), "REAL*4", "1.0"),
    (("REAL", 8), "REAL*8", "1.0"),
    (("REAL", 16), "REAL*16", "1.0"),
    (("LOGICAL", 0), "LOGICAL", ".true."),
    (("LOGICAL", 1), "LOGICAL*1", ".true."),
    (("LOGICAL", 2), "LOGICAL*2", ".true."),
    (("LOGICAL", 4), "LOGICAL*4", ".true."),
    (("LOGICAL", 8), "LOGICAL*8", ".true."),
    (("COMPLEX", 0), "COMPLEX", "(1.0, 2.0)"),
    (("COMPLEX", 4), "COMPLEX*8", "(1.0, 2.0)"),
    (("COMPLEX", 8), "COMPLEX*16", "(1.0, 2.0)"),
    (("CHARACTER", 0), "CHARACTER", "'a'"),
    (("CHARACTER", 1), "CHARACTER*1", "'a'"),
    (("CHARACTER", 10), "CHARACTER*10", "'0123456789'"),
    (("DOUBLE PRECISION", 0), "DOUBLE PRECISION", "1.0d0"),
    (("BYTE", 0), "BYTE", "1"),
]


def _run_fortran(tmp_path: Path, code: str, flags: TypeMappingFlags) -> PassContext:
    src = tmp_path / "t.f90"
    src.write_text(code, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": "t", "path": str(src), "flags": {"int_width": flags.int_width, "real_width": flags.real_width}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": flags.int_width,
        "real_width": flags.real_width,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    return ctx


def _cpp_type_to_signature(cpp_type) -> tuple[str, int]:
    if isinstance(cpp_type, CppStringType):
        return ("CHARACTER", cpp_type.length)
    return (cpp_type.name, cpp_type.size)


def _intrinsic_type_to_signature(texpr: IntrinsicTypeExpr, flags: TypeMappingFlags) -> tuple[str, int]:
    if texpr.category is IntrinsicCategory.CHARACTER:
        if isinstance(texpr.character_length, ExplicitCharacterLength) and isinstance(
            texpr.character_length.expression, IntegerLiteral
        ):
            return ("CHARACTER", texpr.character_length.expression.value)
        return ("CHARACTER", 1)
    if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral):
        w = texpr.kind.expression.value
    elif texpr.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
        w = flags.real_width
    else:
        w = flags.int_width
    prefix = {
        IntrinsicCategory.INTEGER: "f2c_i",
        IntrinsicCategory.REAL: "f2c_r",
        IntrinsicCategory.LOGICAL: "f2c_l",
        IntrinsicCategory.COMPLEX: "f2c_c",
    }[texpr.category]
    total = w * 2 if texpr.category is IntrinsicCategory.COMPLEX else w
    return (f"{prefix}{total}", total)


class TestAuthority:
    """``fortran_rule_to_cpp_type`` output for the kinded rules."""

    @pytest.mark.parametrize("rule,name,size,alias_default", [
        (("INTEGER", 1), "f2c_i1", 1, False),
        (("INTEGER", 2), "f2c_i2", 2, False),
        (("INTEGER", 4), "f2c_i4", 4, True),
        (("INTEGER", 8), "f2c_i8", 8, True),
        (("INTEGER", 16), "f2c_i16", 16, False),
        (("REAL", 4), "f2c_r4", 4, True),
        (("REAL", 8), "f2c_r8", 8, True),
        (("REAL", 16), "f2c_r16", 16, False),
        (("LOGICAL", 1), "f2c_l1", 1, False),
        (("LOGICAL", 2), "f2c_l2", 2, False),
        (("LOGICAL", 8), "f2c_l8", 8, False),
        (("LOGICAL", 16), "f2c_l16", 16, False),
        (("COMPLEX", 4), "f2c_c8", 8, False),
        (("COMPLEX", 8), "f2c_c16", 16, False),
    ])
    def test_kinded_rules_keep_their_width(self, rule, name, size, alias_default):
        base, kind = rule
        for flags in _FLAGS:
            t = fortran_rule_to_cpp_type(rule, flags)
            assert t.size == size, (rule, flags)
            if alias_default:
                default = flags.int_width if base == "INTEGER" else flags.real_width
                if kind == default:
                    continue
            assert t.name == name, (rule, flags)

    @pytest.mark.parametrize("flags,bare_int,bare_real", [
        (TypeMappingFlags(int_width=4, real_width=4), "f2c_i4", "f2c_r4"),
        (TypeMappingFlags(int_width=8, real_width=8), "f2c_i8", "f2c_r8"),
    ])
    def test_bare_rules_follow_the_flags(self, flags, bare_int, bare_real):
        assert fortran_rule_to_cpp_type(("INTEGER", 0), flags).name == bare_int
        assert fortran_rule_to_cpp_type(("INTEGER", 0), flags).size == flags.int_width
        assert fortran_rule_to_cpp_type(("REAL", 0), flags).name == bare_real
        assert fortran_rule_to_cpp_type(("REAL", 0), flags).size == flags.real_width
        assert fortran_rule_to_cpp_type(("LOGICAL", 0), flags).size == flags.int_width

    def test_default_width_kind_names_its_own_width(self):
        f_i4 = TypeMappingFlags(int_width=4, real_width=4)
        assert fortran_rule_to_cpp_type(("INTEGER", 4), f_i4).name == "f2c_i4"
        assert fortran_rule_to_cpp_type(("REAL", 4), f_i4).name == "f2c_r4"
        f_r8 = TypeMappingFlags(int_width=4, real_width=8)
        assert fortran_rule_to_cpp_type(("REAL", 8), f_r8).name == "f2c_r8"
        assert fortran_rule_to_cpp_type(("REAL", 8), f_r8).size == 8
        f_r4 = TypeMappingFlags(int_width=4, real_width=4)
        assert fortran_rule_to_cpp_type(("REAL", 8), f_r4).name == "f2c_r8"

    def test_bare_string_and_list_rule_shapes(self):
        f = TypeMappingFlags(int_width=4, real_width=4)
        assert fortran_rule_to_cpp_type("INTEGER", f).name == "f2c_i4"
        assert fortran_rule_to_cpp_type("REAL", f).name == "f2c_r4"
        assert fortran_rule_to_cpp_type(["REAL", 8], f).name == "f2c_r8"
        assert fortran_rule_to_cpp_type(("DOUBLE PRECISION", 0), f).name == "f2c_r8"
        bare = fortran_rule_to_cpp_type(("CHARACTER", 0), f)
        assert isinstance(bare, CppStringType) and bare.length == 1
        kinded = fortran_rule_to_cpp_type(("CHARACTER", 10), f)
        assert isinstance(kinded, CppStringType) and kinded.length == 10

    def test_unknown_base_raises(self):
        with pytest.raises(PipelineError):
            fortran_rule_to_cpp_type(("NONSENSE", 0), _FLAGS[0])


class TestConsumersAgree:
    """Path A implicit variable and untyped PARAMETER consumers must match ``fortran_rule_to_cpp_type``."""

    @pytest.mark.parametrize("rule,spelling,lit_val", _PATH_A_RULES)
    def test_implicit_var_and_untyped_param_agree_with_authority(self, tmp_path, rule, spelling, lit_val):
        code = (
            "program p\n"
            f"  implicit {spelling} (k, p)\n"
            f"  parameter (pk = {lit_val})\n"
            f"  kx = pk\n"
            "end program p\n"
        )
        for flags in _FLAGS:
            expected = _cpp_type_to_signature(fortran_rule_to_cpp_type(rule, flags))
            ctx = _run_fortran(tmp_path, code, flags)
            bp = ctx.bound_program
            assert bp is not None
            types_by_name = {}
            for ent in bp.entities:
                for np in bp.names_for(ent.entity_id):
                    if np.emitted_name in ("kx", "pk") and ent.declarations:
                        types_by_name[np.emitted_name] = ent.declarations[0].type.cases[0].value
            assert "kx" in types_by_name and "pk" in types_by_name
            kx_sig = _intrinsic_type_to_signature(types_by_name["kx"], flags)
            pk_sig = _intrinsic_type_to_signature(types_by_name["pk"], flags)
            assert kx_sig == expected, (rule, flags, kx_sig, expected)
            assert pk_sig == expected, (rule, flags, pk_sig, expected)


class TestCommonMemberKindedType:
    """Kinded COMMON member sizes/names follow ``fortran_scalar_cpp_name`` / ``fortran_scalar_size``."""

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
        assert (fortran_scalar_cpp_name(spelling), fortran_scalar_size(spelling)) == (name, size)

    def test_common_storage_layout_sizes_kinded_members(self, tmp_path):
        code = (
            "program p\n"
            "  integer*1 i1\n"
            "  integer*8 i8\n"
            "  real*16 r16\n"
            "  logical*8 l8\n"
            "  complex*16 c16\n"
            "  common /blk/ i1, i8, r16, l8, c16\n"
            "  i1 = 1\n"
            "end program p\n"
        )
        ctx = _run_fortran(tmp_path, code, _FLAGS[0])
        bp = ctx.bound_program
        assert bp is not None
        sizes = {}
        for sp in bp.storage:
            for mem in sp.members:
                names = [np.emitted_name for np in bp.names_for(mem.entity)]
                if names:
                    sizes[names[0]] = mem.byte_size.cases[0].value.byte_count
        assert sizes == {"i1": 1, "i8": 8, "r16": 16, "l8": 8, "c16": 16}


class TestBlockDataMemberDefaultType:
    """BLOCK DATA untyped members follow the F77 default rule (I-N integer, else real)."""

    def test_block_data_default_and_explicit_member_types(self, tmp_path):
        code = (
            "block data bd\n"
            "  integer*2 :: explicit_v\n"
            "  common /blk/ alpha, zzz, kount, n, explicit_v\n"
            "  data alpha /1.0/, zzz /2.0/, kount /3/, n /4/, explicit_v /5/\n"
            "end block data bd\n"
        )
        ctx = _run_fortran(tmp_path, code, TypeMappingFlags(int_width=4, real_width=4))
        bp = ctx.bound_program
        assert bp is not None
        cats = {}
        for ent in bp.entities:
            for np in bp.names_for(ent.entity_id):
                if ent.declarations:
                    t = ent.declarations[0].type.cases[0].value
                    if isinstance(t, IntrinsicTypeExpr):
                        cats[np.emitted_name] = (
                            t.category,
                            isinstance(t.kind, DefaultKind),
                            t.kind.expression.value if isinstance(t.kind, ExplicitKind) else None,
                        )
        assert cats["alpha"][0] is IntrinsicCategory.REAL
        assert cats["zzz"][0] is IntrinsicCategory.REAL
        assert cats["kount"][0] is IntrinsicCategory.INTEGER
        assert cats["n"][0] is IntrinsicCategory.INTEGER
        assert cats["explicit_v"] == (IntrinsicCategory.INTEGER, False, 2)
