"""Unit tests for intrinsic-module entity tables and Path A constant folding."""

from __future__ import annotations

from pathlib import Path
import pytest

from alforce.hir.associations import build_intrinsic_module_specs
from alforce.intrinsics import (
    STANDARD_INTRINSIC_MODULES,
    intrinsic_module_constant_value,
    intrinsic_module_entity,
    intrinsic_module_kind,
    intrinsic_module_kind_array,
    intrinsic_module_known_entities,
)
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry
def _run_code(tmp_path: Path, code: str) -> tuple[PassContext, object]:
    src = tmp_path / "intr_mod.f90"
    src.write_text(code, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": "intr_mod", "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    return ctx, res


def _param_values(ctx: PassContext) -> dict[str, object]:
    bp = ctx.bound_program
    assert bp is not None
    out: dict[str, object] = {}
    for ent in bp.entities:
        cv = bp.constant_value(ent.entity_id)
        if cv is None or not cv.cases:
            continue
        for np in bp.names_for(ent.entity_id):
            out[np.emitted_name] = cv.cases[0].value
    return out


class TestKindArrays:
    """ISO_FORTRAN_ENV kind arrays (F2018 16.10.2) in intrinsics, associations, and Path A."""

    def test_the_name_is_an_intrinsic_module_entity(self) -> None:
        assert intrinsic_module_entity("logical_kinds")
        specs = build_intrinsic_module_specs()
        assert specs["ISO_FORTRAN_ENV"]["logical_kinds"].kind_category == "kind_array"

    def test_the_length_is_the_processors_kind_count(self) -> None:
        kinds = intrinsic_module_kind_array("logical_kinds")
        assert kinds == [1, 2, 4, 8]
        assert len(kinds) == 4

    def test_size_element_and_json_kinds_expr_fold_in_bound_program(self, tmp_path: Path) -> None:
        ctx, res = _run_code(
            tmp_path,
            "program p\n"
            "  use iso_fortran_env, only: logical_kinds\n"
            "  implicit none\n"
            "  integer, parameter :: n_kinds = size(logical_kinds)\n"
            "  integer, parameter :: lk3 = logical_kinds(3)\n"
            "  integer, parameter :: jk = logical_kinds(min(3, size(logical_kinds)))\n"
            "  logical(kind=jk) :: flag\n"
            "  flag = .true.\n"
            "  if (n_kinds /= 4 .or. lk3 /= 4) stop 1\n"
            "end program p\n",
        )
        assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
        pvals = _param_values(ctx)
        assert pvals["n_kinds"] == 4
        assert pvals["lk3"] == 4
        assert pvals["jk"] == 4

    def test_an_out_of_range_element_does_not_fold(self, tmp_path: Path) -> None:
        _ctx, res = _run_code(
            tmp_path,
            "program p\n"
            "  use iso_fortran_env, only: logical_kinds\n"
            "  implicit none\n"
            "  integer, parameter :: bad = logical_kinds(99)\n"
            "end program p\n",
        )
        assert not res.ok
        assert res.diagnostics.errors()

    def test_a_non_kind_array_is_untouched(self) -> None:
        assert intrinsic_module_kind_array("not_a_kind_array") is None


class TestNamedConstantValues:
    """Constants whose C++ form is the VALUE the standard fixes."""

    def test_iostat_end_is_the_runtime_eof_code(self) -> None:
        assert intrinsic_module_constant_value("iostat_end") == ("INTEGER", "-1")

    def test_c_null_char_is_the_null_character(self) -> None:
        ftype, literal = intrinsic_module_constant_value("c_null_char")
        assert ftype == "CHARACTER"
        assert literal == "'\\0'"

    def test_unknown_names_have_no_value(self) -> None:
        assert intrinsic_module_constant_value("no_such_entity") is None


class TestKindSelectors:
    def test_c_long_double_is_the_x86_64_long_double_storage(self) -> None:
        assert intrinsic_module_kind("c_long_double") == 16

    @pytest.mark.parametrize("name,expected", [
        ("int32", 4), ("real64", 8), ("c_int", 4), ("c_char", 1),
    ])
    def test_the_existing_selectors_still_answer(self, name, expected) -> None:
        assert intrinsic_module_kind(name) == expected


class TestUnifiedRegistryParity:
    """Single authority between ``intrinsics`` and ``hir.associations`` (#26)."""

    def test_known_entities_match_hir_specs_one_to_one(self) -> None:
        known = intrinsic_module_known_entities()
        hir_specs = build_intrinsic_module_specs()
        hir_by_lower = {
            mod.lower(): frozenset(ents.keys()) for mod, ents in hir_specs.items()
        }
        assert known == hir_by_lower
        assert set(known.keys()) <= STANDARD_INTRINSIC_MODULES

    def test_typed_pointer_constants_keep_derived_types(self) -> None:
        from alforce.hir.semantic_values import DerivedTypeExpr

        specs = build_intrinsic_module_specs()["ISO_C_BINDING"]
        assert isinstance(specs["c_null_ptr"].fortran_type, DerivedTypeExpr)
        assert specs["c_null_ptr"].fortran_type.type_id.defining_entity == specs["c_ptr"].entity_id
        assert isinstance(specs["c_null_funptr"].fortran_type, DerivedTypeExpr)
        assert specs["c_null_funptr"].fortran_type.type_id.defining_entity == specs["c_funptr"].entity_id
