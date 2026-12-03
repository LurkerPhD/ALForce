"""Unit tests for the reverse C++-name -> Fortran-type authority and Path A sizing."""

from __future__ import annotations

from pathlib import Path
import pytest

from src.cpp_ir.cpp_types import CppFundamentalType, is_integer_cpp_type
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker
from src.type_mapping import (
    _BASE_MAP,
    TypeMappingFlags,
    cpp_name_to_fortran_base,
    fortran_scalar_cpp_name,
    fortran_scalar_size,
)

_FLAGS_I4 = TypeMappingFlags(int_width=4, real_width=4)
_FLAGS_I8 = TypeMappingFlags(int_width=8, real_width=8)

_VOCAB = [
    ("f2c_i1", 1, 1),
    ("f2c_i2", 2, 2),
    ("f2c_i4", 4, 4),
    ("f2c_i8", 8, 8),
    ("f2c_i16", 16, 16),
    ("f2c_r4", 4, 4),
    ("f2c_r8", 8, 8),
    ("f2c_r16", 16, 16),
    ("f2c_c8", 8, 8),
    ("f2c_c16", 16, 16),
    ("f2c_c32", 32, 32),
    ("f2c_l4", 4, 4),
    ("f2c_l1", 1, 1),
    ("f2c_l2", 2, 2),
    ("f2c_l8", 8, 8),
    ("f2c_l16", 16, 16),
    ("char", 1, 1),
]


def _run_code(tmp_path: Path, code: str, int_width: int = 4, real_width: int = 4) -> PassContext:
    src = tmp_path / "rev.f90"
    src.write_text(code, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": "rev", "path": str(src), "flags": {"int_width": int_width, "real_width": real_width}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": int_width,
        "real_width": real_width,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    return ctx


class TestReverseAuthorityCoversTheVocabulary:
    """The authority must be total over the names type_mapping produces."""

    def test_every_resolved_base_map_value_has_a_reverse_entry(self):
        produced = {"f2c_c8", "f2c_c16"}
        for raw in _BASE_MAP.values():
            if raw == "f2c_c{w}":
                continue
            if "{w}" in raw:
                produced.update(raw.replace("{w}", str(w)) for w in (4, 8))
            else:
                produced.add(raw)
        missing = sorted(n for n in produced if not cpp_name_to_fortran_base(n))
        assert not missing, f"C++ names without a reverse Fortran base: {missing}"

    @pytest.mark.parametrize("name,i4_size,i8_size", _VOCAB)
    def test_round_trips_to_the_same_cpp_name(self, name, i4_size, i8_size):
        base = cpp_name_to_fortran_base(name)
        assert base, f"no reverse Fortran base for {name!r}"
        assert fortran_scalar_cpp_name(base, _FLAGS_I4) == name

    @pytest.mark.parametrize("name,i4_size,i8_size", _VOCAB)
    def test_round_trips_to_the_same_byte_size(self, name, i4_size, i8_size):
        base = cpp_name_to_fortran_base(name)
        assert fortran_scalar_size(base, _FLAGS_I4) == i4_size
        assert fortran_scalar_size(base, _FLAGS_I8) == i8_size

    def test_unknown_name_is_not_a_fundamental(self):
        for bogus in ("f2c_nope", "", "int", "long", "float", "double", "f2c_l", "f2c_len"):
            assert cpp_name_to_fortran_base(bogus) is None, bogus


class TestCommonLayoutSizesAndImplicitFallback:
    """Path A StorageLifecyclePlanPass sizes every kinded/implicit COMMON member without mislabelling."""

    def test_kinded_common_members_keep_true_byte_sizes(self, tmp_path: Path) -> None:
        ctx = _run_code(
            tmp_path,
            "program p\n"
            "  integer*1 i1\n"
            "  integer*2 i2\n"
            "  integer*4 i4\n"
            "  integer*8 i8\n"
            "  real*4 r4\n"
            "  real*8 r8\n"
            "  real*16 r16\n"
            "  logical*1 l1\n"
            "  complex*16 c16\n"
            "  character ch\n"
            "  common /blk/ i1, i2, i4, i8, r4, r8, r16, l1, c16, ch\n"
            "  i1 = 1\n"
            "end program p\n",
        )
        bp = ctx.bound_program
        assert bp is not None
        sizes = {}
        for sp in bp.storage:
            for m in sp.members:
                sizes[bp.names_for(m.entity)[0].emitted_name] = m.byte_size.cases[0].value.byte_count
        assert sizes == {
            "i1": 1, "i2": 2, "i4": 4, "i8": 8,
            "r4": 4, "r8": 8, "r16": 16,
            "l1": 1, "c16": 16, "ch": 1,
        }

    def test_untyped_common_members_follow_implicit_rule_and_flags(self, tmp_path: Path) -> None:
        code = (
            "program p\n"
            "  common /blk/ jval, xval\n"
            "  jval = 1\n"
            "  xval = 2.0\n"
            "end program p\n"
        )
        ctx4 = _run_code(tmp_path, code, int_width=4, real_width=4)
        ctx8 = _run_code(tmp_path, code, int_width=8, real_width=8)
        for ctx, exp_w in ((ctx4, 4), (ctx8, 8)):
            bp = ctx.bound_program
            assert bp is not None
            sizes = {
                bp.names_for(m.entity)[0].emitted_name: m.byte_size.cases[0].value.byte_count
                for sp in bp.storage
                for m in sp.members
            }
            assert sizes == {"jval": exp_w, "xval": exp_w}


class TestCrayPointerIntegerKinds:
    """A Cray pointer declared with any INTEGER kind is recognized and accepted."""

    @pytest.mark.parametrize("name,size", [
        ("f2c_i1", 1), ("f2c_i2", 2), ("f2c_i4", 4),
        ("f2c_i8", 8), ("f2c_i16", 16),
    ])
    def test_integer_kinds_are_recognized(self, name, size):
        assert is_integer_cpp_type(CppFundamentalType(name, size))

    def test_cray_pointer_integer_kind_accepted_in_pipeline(self, tmp_path: Path) -> None:
        ctx = _run_code(
            tmp_path,
            "subroutine sub()\n"
            "  implicit none\n"
            "  integer(8) :: ptr\n"
            "  real(8) :: target_arr(4)\n"
            "  pointer (ptr, target_arr)\n"
            "  target_arr(1) = 1.0_8\n"
            "end subroutine sub\n",
        )
        assert ctx.bound_program is not None
