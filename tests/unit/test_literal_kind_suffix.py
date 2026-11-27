"""Unit tests for the Fortran literal KIND-suffix authority and Path A consumers.

``type_mapping.split_literal_kind_suffix`` is the single authority;
``type_mapping.literal_to_cpp`` and ``lowering.bound_expr._lower_literal_node``
(plus full Path A lowering) must strip suffixes and preserve explicit widths.
"""

from __future__ import annotations

from pathlib import Path
import pytest

from src.lowering.bound_expr import _lower_literal_node
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker
from src.type_mapping import literal_to_cpp, split_literal_kind_suffix


# ── The authority ───────────────────────────────────────────────

@pytest.mark.parametrize("text,stripped,kind", [
    ("1.5_8", "1.5", 8),
    ("1.5_4", "1.5", 4),
    ("1.5_16", "1.5", 16),
    ("1.5E0_8", "1.5E0", 8),
    ("1.5d0_8", "1.5d0", 8),
    ("2_8", "2", 8),
    ("-1.5_8", "-1.5", 8),
    ("1.5_r8", "1.5", 0),
    ("1.5_dp", "1.5", 0),
    ("1.5D0", "1.5D0", 0),
    ("1.5e-10", "1.5e-10", 0),
    ("1.5", "1.5", 0),
    ("1", "1", 0),
    ("", "", 0),
])
def test_split_literal_kind_suffix(text, stripped, kind):
    assert split_literal_kind_suffix(text) == (stripped, kind)


def test_named_suffix_does_not_look_like_a_digit_suffix():
    assert split_literal_kind_suffix("1.5_r8")[1] == 0
    assert split_literal_kind_suffix("1.5_8")[1] == 8


# ── Consumer: the PARAMETER literal renderer ────────────────────

@pytest.mark.parametrize("value,expected", [
    ("2.5_8", "2.5"),
    ("1.5E0_8", "1.5E0"),
    ("1.5_4", "1.5"),
    ("2.5_r8", "2.5"),
    ("1.5D0", "1.5D0"),
])
def test_param_literal_renderer_strips_kind_suffix(value, expected):
    assert literal_to_cpp("REAL", value) == expected


# ── Consumer: Path A literal lowering ───────────────────────────

@pytest.mark.parametrize("raw_val,kw,expected", [
    ("1.5", 4, "1.5f"),
    ("1.5", 8, "1.5"),
    ("1.5E0", 8, "1.5E0"),
    ("1.5", 16, "1.5"),
    ("1.5", None, "1.5f"),
    ("1.5E0", None, "1.5E0f"),
])
def test_bound_literal_lowering_real_width_4(raw_val, kw, expected):
    lit = _lower_literal_node(raw_val, "REAL", kw=kw, real_width=4)
    assert lit.value == expected
    assert "_" not in lit.value


@pytest.mark.parametrize("raw_val,kw,expected", [
    ("1.5", 4, "1.5f"),
    ("1.5", 8, "1.5"),
    ("1.5", None, "1.5"),
])
def test_bound_literal_lowering_real_width_8(raw_val, kw, expected):
    lit = _lower_literal_node(raw_val, "REAL", kw=kw, real_width=8)
    assert lit.value == expected
    assert "_" not in lit.value


def test_double_literal_lit_type_is_preserved():
    lit = _lower_literal_node("1.5E0", "DOUBLE", kw=None, real_width=4)
    assert lit.value == "1.5E0"
    assert lit.lit_type == "DOUBLE"


def test_pipeline_strips_numeric_and_named_literal_suffixes(tmp_path: Path):
    src = tmp_path / "lits.f90"
    src.write_text(
        "program p\n"
        "  implicit none\n"
        "  integer, parameter :: r8 = 8\n"
        "  real(4) :: a\n"
        "  real(8) :: b, c, d\n"
        "  a = 1.5_4\n"
        "  b = 2.5_8\n"
        "  c = 1.5e0_8\n"
        "  d = 3.5_r8\n"
        "  print *, a, b, c, d\n"
        "end program p\n",
        encoding="utf-8",
    )
    pre = _build_preproc_file_record(
        {"id": "lits", "path": str(src), "flags": {}},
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
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "1.5f" in cpp
    assert "2.5" in cpp and "2.5f" not in cpp
    assert "1.5_4" not in cpp and "2.5_8" not in cpp and "1.5e0_8" not in cpp and "3.5_r8" not in cpp
