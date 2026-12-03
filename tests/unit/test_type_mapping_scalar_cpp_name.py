"""Unit tests for ``src/type_mapping.fortran_scalar_cpp_name`` and Path A BLOCK DATA layout."""

from __future__ import annotations

from pathlib import Path
import pytest

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.pipeline_utils import PipelineError
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker
from src.type_mapping import TypeMappingFlags, fortran_scalar_cpp_name

_I4_R4 = {
    "INTEGER": "f2c_i4", "REAL": "f2c_r4",
    "DOUBLE PRECISION": "f2c_r8", "DOUBLE": "f2c_r8",
    "DOUBLEPRECISION": "f2c_r8", "COMPLEX": "f2c_c8",
    "LOGICAL": "f2c_l4", "BYTE": "f2c_i1",
    "CHARACTER": "char", "CHARACTER*1": "f2c::fstring<1>",
    "CHARACTER*10": "f2c::fstring<10>",
    "DOUBLE COMPLEX": "f2c_c16",
    "INTEGER*1": "f2c_i1", "INTEGER*2": "f2c_i2", "INTEGER*4": "f2c_i4",
    "INTEGER*8": "f2c_i8", "INTEGER*16": "f2c_i16",
    "REAL*4": "f2c_r4", "REAL*8": "f2c_r8", "REAL*16": "f2c_r16",
    "COMPLEX*8": "f2c_c8", "COMPLEX*16": "f2c_c16",
    "COMPLEX*32": "f2c_c32",
    "LOGICAL*1": "f2c_l1", "LOGICAL*2": "f2c_l2", "LOGICAL*4": "f2c_l4",
    "LOGICAL*8": "f2c_l8", "LOGICAL*16": "f2c_l16",
}


class TestFortranScalarCppName:
    def test_matches_base_map_names(self):
        for ftype, expected in _I4_R4.items():
            assert fortran_scalar_cpp_name(ftype) == expected, (
                f"{ftype}: got {fortran_scalar_cpp_name(ftype)}, want {expected}"
            )

    def test_bare_names_carry_the_flag_width(self):
        flags = TypeMappingFlags(int_width=8, real_width=8)
        assert fortran_scalar_cpp_name("INTEGER", flags) == "f2c_i8"
        assert fortran_scalar_cpp_name("REAL", flags) == "f2c_r8"
        assert fortran_scalar_cpp_name("LOGICAL", flags) == "f2c_l8"
        default = TypeMappingFlags(int_width=4, real_width=4)
        assert fortran_scalar_cpp_name("INTEGER", default) == "f2c_i4"
        assert fortran_scalar_cpp_name("REAL", default) == "f2c_r4"
        assert fortran_scalar_cpp_name("LOGICAL", default) == "f2c_l4"

    def test_bare_complex_r8_promotes_name(self):
        assert fortran_scalar_cpp_name("COMPLEX", TypeMappingFlags(real_width=8)) == "f2c_c16"
        assert fortran_scalar_cpp_name("COMPLEX", TypeMappingFlags(real_width=4)) == "f2c_c8"

    def test_double_complex_is_dcomplex(self):
        assert fortran_scalar_cpp_name("DOUBLE COMPLEX") == "f2c_c16"
        assert fortran_scalar_cpp_name("DOUBLE COMPLEX", TypeMappingFlags(int_width=8)) == "f2c_c16"
        assert fortran_scalar_cpp_name("double complex") == "f2c_c16"

    def test_kinded_complex_width_names(self):
        assert fortran_scalar_cpp_name("COMPLEX*8") == "f2c_c8"
        assert fortran_scalar_cpp_name("COMPLEX*16") == "f2c_c16"

    def test_character_lengths(self):
        assert fortran_scalar_cpp_name("CHARACTER*23") == "f2c::fstring<23>"
        assert fortran_scalar_cpp_name("character*10") == "f2c::fstring<10>"

    def test_unknown_type_raises(self):
        with pytest.raises(PipelineError):
            fortran_scalar_cpp_name("WIBBLE")

    def test_unknown_kinded_width_raises(self):
        for ftype in ("REAL*2", "COMPLEX*4", "INTEGER*3"):
            with pytest.raises(PipelineError):
                fortran_scalar_cpp_name(ftype)

    def test_unparsable_character_length_raises(self):
        with pytest.raises(PipelineError):
            fortran_scalar_cpp_name("CHARACTER*(*)")


class TestBlockDataLayoutDelegation:
    """Path A BLOCK DATA layout and init must size DOUBLE COMPLEX / INTEGER*8 / REAL*8 / COMPLEX*16 accurately."""

    def _run_mixed_block_data(self, tmp_path: Path) -> tuple[PassContext, str]:
        src = tmp_path / "bd_mixed.f90"
        src.write_text(
            "block data bd\n"
            "  double complex dc\n"
            "  integer*8 i8\n"
            "  real*8 r8\n"
            "  complex*16 c16\n"
            "  common /blk/ dc, i8, r8, c16\n"
            "  data dc /(1.0d0, 0.0d0)/, i8 /2/, r8 /3.0d0/, c16 /(4.0d0, 0.0d0)/\n"
            "end block data bd\n",
            encoding="utf-8",
        )
        pre = _build_preproc_file_record(
            {"id": "bd_mixed", "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config({
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
        return ctx, ctx._emitted[str(src)]["cpp"]

    def test_mixed_block_elem_sizes_and_offsets(self, tmp_path: Path) -> None:
        ctx, _cpp = self._run_mixed_block_data(tmp_path)
        bp = ctx.bound_program
        assert bp is not None
        got = {}
        for sp in bp.storage:
            for m in sp.members:
                name = bp.names_for(m.entity)[0].emitted_name
                got[name] = (
                    m.byte_size.cases[0].value.byte_count,
                    m.byte_offset.cases[0].value,
                )
        assert got == {
            "dc": (16, 0),
            "i8": (8, 16),
            "r8": (8, 24),
            "c16": (16, 32),
        }

    def test_mixed_block_emit_cast_targets(self, tmp_path: Path) -> None:
        _ctx, cpp = self._run_mixed_block_data(tmp_path)
        assert "_f2c_blockdata_init_" in cpp
        assert "F2C_COMMON(blk), dc, i8, r8, c16;" in cpp
        assert "f2c::common_ref<f2c_c16> dc;" in cpp
        assert "f2c::common_ref<f2c_i8> i8;" in cpp
        assert "f2c::common_ref<f2c_r8> r8;" in cpp
        assert "f2c::common_ref<f2c_c16> c16;" in cpp
