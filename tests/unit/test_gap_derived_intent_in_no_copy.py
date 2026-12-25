"""A derived-type INTENT(IN) actual is passed by reference, never copied.

Provenance:
  - Corpus: benchmark/028-tblite, ``build/_deps/toml-f-src/src/tomlf/de/lexer.f90``.
    ``elemental function match(lexer, pos, kind)`` calls
    ``peek(lexer, pos)`` with ``type(toml_lexer), intent(in) :: lexer`` once per
    scanned character.
  - Evidence: ``tblite-tester xtb-param`` (build_tblite/curr) peaked at 2.69 GiB
    before ``std::bad_alloc`` under a 4 GiB cap and 30.3 GiB uncapped until
    systemd-oomd killed the worker; the Fortran reference peaks at 17 MiB.
    gdb ``catch throw`` stack::

        f2c::arr<toml_token,1>::arr(dims)        array_v2.h:985
        fortran_array<toml_token,1>::to_arr()    fortran_descriptor.h:1612
        fortran_array<toml_token,1>::assign_component
        toml_context::operator=                  tomlf/de/context.h:44
        toml_lexer::toml_lexer(const toml_lexer&) tomlf/de/lexer.h:146
        __tomlf_de_lexer_MOD_match               tomlf/de/lexer.cpp:1167

``_materialize_non_definable_actual`` copies a non-polymorphic scalar
derived-type variable bound to a non-definable (INTENT(IN)) dummy into
``holder_t _f2c_arg_N_value = h;`` although F2018 15.5.2.4 associates the dummy
with the actual argument, and the elemental loop does the same through
``holder_t _f2c_el_sN = h;``.  The copy is O(size of the object) per call.
"""

from __future__ import annotations

import re
from pathlib import Path

from alforce.cpp_ir.emitter import CppEmitter
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

_SOURCE = """\
module holder_mod
  implicit none
  type :: holder_t
    integer, allocatable :: buf(:)
    character(:), allocatable :: text
  end type holder_t
contains
  elemental integer function peek_val(h, idx)
    type(holder_t), intent(in) :: h
    integer, intent(in) :: idx
    peek_val = h%buf(idx)
  end function peek_val

  elemental logical function match_val(h, idx, tgt)
    type(holder_t), intent(in) :: h
    integer, intent(in) :: idx, tgt
    match_val = peek_val(h, idx) == tgt
  end function match_val

  logical function match_any(h, idxs, tgts)
    type(holder_t), intent(in) :: h
    integer, intent(in) :: idxs(:), tgts(:)
    match_any = any(match_val(h, idxs, tgts))
  end function match_any
end module holder_mod
"""


def _functions(tmp_path: Path) -> dict[str, str]:
    src = tmp_path / "gap_derived_intent_in_no_copy.f90"
    src.write_text(_SOURCE, encoding="utf-8")
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, list(res.diagnostics.errors())
    emitter = CppEmitter()
    cpp = "\n".join(str(emitter.emit_translation_unit(tu)) for tu in ctx.cpp_program)
    # A definition starts in column 0 and ends with ``{``; a prototype ends
    # with ``;`` and a call is indented, so neither is mistaken for one.
    defs = re.finditer(
        r"^[^\s][^\n]*F2C_ABI_MODULE\(holder_mod, (\w+)\)\([^\n]*\) \{\n(.*?)^\}",
        cpp,
        re.MULTILINE | re.DOTALL,
    )
    return {m.group(1): m.group(2) for m in defs}


def test_intent_in_scalar_derived_actual_is_not_copied(tmp_path: Path) -> None:
    body = _functions(tmp_path)["match_val"]
    assert "holder_t _f2c_arg_0_value" not in body, body
    assert "_f2c_arg_0_value = h" not in body, body


def test_elemental_scalar_derived_actual_is_bound_by_reference(tmp_path: Path) -> None:
    body = _functions(tmp_path)["match_any"]
    assert not re.search(r"\bholder_t\s+_f2c_el_s0\b", body), body
    assert re.search(r"\bauto\s*&\s*_f2c_el_s0\b", body), body
