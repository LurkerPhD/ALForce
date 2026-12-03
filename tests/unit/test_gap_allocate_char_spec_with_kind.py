"""An ALLOCATE type-spec carrying a KIND selector is not recognised, so the
statement parses as an allocation of the TYPE NAME ``character``.

F2018 R927: ``ALLOCATE ( [type-spec ::] allocation-list [, alloc-opt-list] )``
and the CHARACTER char-selector (R721) permits a KIND selector in any of::

    ( LEN = type-param-value , KIND = scalar-int-constant-expr )
    ( KIND = scalar-int-constant-expr [, LEN = type-param-value] )

The parser at ``src/parser/parser.py`` (``_try_parse_allocate_type_spec``)
recognises only ONE selector::

    if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "LEN":
        ... parse LEN ...
    if not self.match(TokenKind.DELIMITER, ")"):
        self.pos = save
        return None

so a spec whose selector list is not exactly ``LEN=`` (a leading ``KIND=``, or
``LEN=`` followed by a second selector) restores the token position and reports
"not a type-spec".  The fallback path then parses the statement as an ordinary
allocation item: ``CHARACTER`` becomes the OBJECT NAME and ``(KIND=ck, LEN=expr)``
is read as an allocate-SHAPE-SPEC-LIST — keyword bindings that are not shapes
at all — with ``::`` and the real target consumed as trailing junk.

Downstream that is a silent mis-translation, not a parse error:

* ``HirAllocation.name`` is ``"character"`` with the real target lost, so the
  deferred-length ALLOCATABLE keeps its default (empty) length and the emitted
  ``character.resize(ck, n);`` is a call on an undeclared identifier
  (``error: 'character' was not declared in this scope``); and
* the ``kind=`` / ``len=`` bindings resolve as VARIABLES named ``kind``/``len``,
  which are not declared in the unit, so ``ExprTypeResolutionPass`` leaves them
  untyped and the pre-lowering HIR gate rejects the whole unit::

      error[H008]: unit 'WRITE_IT' contains an untyped expression
      (HirVariable): ExprTypeResolutionPass left cpp_type=None

  which is exactly how the production cycle lost ``src/json_value_module.F90``.

Source: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90:6613
    allocate(character(kind=CK, len=max(len(str)*2_IK, iloc+n))::buf)
Prod cycle: json_value_module   Failure: F2C_FAIL (H008 at the HIR gate)
  Producer sibling, already converted: ``json_string_utilities.F90:138``
  carries ``allocate(character(kind=CDK,len=ndigits_digits) :: digits)`` and
  its generated C++ emits the same undeclared-``character`` call — so the
  shape is a real sibling in the corpus, not an isolated instance.

Fortran: PASS (gfortran -std=f2018; the target is allocated with the given
                 length and the LEN inquiry reports it)
alforce: FAIL (H008: untyped expression; and on the variants that clear the
                gate, the ALLOCATE lowers to a resize on an undeclared
                ``character``)
"""

import sys

import pytest

sys.path.insert(0, ".")

from src.lexer.lexer import tokenize
from src.parser.parser import FortranParser
from src.steps.step3_parse import ast_to_dict


def _allocate_allocations(body_stmt: str, decl: str) -> list:
    """Parse one ALLOCATE statement in a minimal program and return the raw
    AST ``allocations`` list of its ``Allocate`` node."""
    src = (
        "program p\n"
        "  implicit none\n"
        "  integer, parameter :: ck = 1\n"
        "  integer :: n\n"
        "  integer :: iloc\n"
        "  " + decl + "\n"
        "  n = 8\n"
        "  iloc = 3\n"
        "  " + body_stmt + "\n"
        "  print *, len(buf)\n"
        "end program p\n"
    )
    units = FortranParser(
        tokenize(src, source_file="t.f90", free_format=True), "t.f90").parse()
    raw = ast_to_dict(units[0])

    found = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("__type__") == "Allocate":
                found.append(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(raw)
    assert found, "no ALLOCATE parsed from: " + body_stmt
    return found[0]["allocations"]


DECL_DEFERRED = "character(kind=ck,len=:),allocatable :: buf"

# The two legal char-selectors that carry KIND (F2018 R721).  Production
# writes the KIND-first spelling; the LEN-first spelling is the same defect
# through the other grammar alternative, so it must be fixed by the same
# reading of the selector LIST rather than of one selector.
KIND_SPECS = [
    "character(kind=ck, len=n)",
    "character(len=n, kind=ck)",
    "character(kind=ck, len=max(len(buf)*2, iloc+n))",
]


class TestAllocateCharacterSpecWithKind:
    """The ALLOCATE type-spec is recognised by its FORM, not by whether its
    selector list happens to be the single ``LEN=``."""

    @pytest.mark.parametrize("spec", KIND_SPECS)
    def test_target_is_the_object_not_the_type_name(self, spec):
        """``allocate(<spec> :: buf)`` allocates ``buf``.

        A type-spec is a type-spec whatever selectors it carries, so the
        allocation target must be ``buf`` — never the type name
        ``character``, which is not an object at all.
        """
        allocs = _allocate_allocations(
            f"allocate({spec}::buf)", DECL_DEFERRED)
        assert [a["name"] for a in allocs] == ["buf"], (
            "ALLOCATE(CHARACTER(..., KIND=ck) :: buf) was parsed as an "
            f"allocation item named after the TYPE: {allocs!r}"
        )

    @pytest.mark.parametrize("spec", KIND_SPECS)
    def test_selectors_are_not_read_as_shape_specs(self, spec):
        """The ``kind=``/``len=`` selectors belong to the type-spec.

        Read as allocate-shape-specs they become expressions whose operands
        (``kind``, ``len``) resolve to no symbol in the unit — the untyped
        expressions the HIR gate reports as H008.  A correct parse leaves NO
        shape specs on the object.
        """
        allocs = _allocate_allocations(
            f"allocate({spec}::buf)", DECL_DEFERRED)
        assert allocs[0]["shape"] == [], (
            "the type-spec selectors were read as allocate-shape-specs: "
            f"{allocs[0]['shape']!r}"
        )

    @pytest.mark.parametrize("spec", KIND_SPECS)
    def test_len_selector_becomes_the_allocated_char_length(self, spec):
        """The type-spec's LEN is the ALLOCATED length (HirAllocation.char_len).

        The LEN= selector is the string analogue of the array shape: it is
        what lowering feeds to ``resize``.  Losing it (char_len stays None)
        is what leaves the deferred-length target unallocated.
        """
        allocs = _allocate_allocations(
            f"allocate({spec}::buf)", DECL_DEFERRED)
        assert allocs[0]["char_len"] is not None, (
            f"ALLOCATE({spec} :: buf) lost its LEN: "
            f"char_len={allocs[0]['char_len']!r}"
        )


class TestAllocateCharacterSpecGate:
    """End to end through the pass pipeline: the statement must clear the
    pre-lowering HIR gate (H008) the production cycle died on."""

    @staticmethod
    def _run(stmt: str):
        from pathlib import Path
        import tempfile
        from src.passes.infrastructure import PassContext
        from src.passes.pipeline_def import create_full_pipeline
        from src.steps.step2_preproc import _build_preproc_file_record
        from src.steps.step3_parse import _parse_file_worker

        src = (
            "program p\n"
            "  implicit none\n"
            "  integer, parameter :: ck = 1\n"
            "  character(kind=ck,len=:),allocatable :: buf, s\n"
            "  integer :: iloc, n\n"
            "  s = 'abcdef'\n"
            "  iloc = 3\n"
            "  n = 2\n"
            "  " + stmt + "\n"
            "  buf(1:iloc) = s(1:iloc)\n"
            "  print *, len(buf)\n"
            "end program p\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t.f90"
            p.write_text(src, encoding="utf-8")
            preproc = _build_preproc_file_record(
                {"id": "f001", "path": str(p), "flags": {}},
                [str(p.parent)],
                "gfortran",
            )
            parsed = _parse_file_worker(preproc)
            assert parsed["status"] == "ok", parsed.get("errors")
            ctx = PassContext.from_config(
                {"int_width": 4, "real_width": 4, "name_suffix": "_",
                 "fortran_compiler": "gfortran", "saveall": False})
            pipe = create_full_pipeline()
            return pipe.run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)

    def test_kind_first_selector_clears_the_hir_gate(self):
        """The production spelling must pass the gate.

        ``json_value_module.F90:6613`` writes KIND first.
        """
        res = self._run(
            "allocate(character(kind=ck, len=max(len(s)*2, iloc+n))::buf)")
        assert res.ok, [d.message for d in res.diagnostics.errors()]

    def test_len_first_with_kind_clears_the_hir_gate(self):
        """The other legal KIND spelling (R721 form 2) fails identically.

        Pins the defect to the selector LIST, so a fix that special-cases
        "KIND is the first token" does not satisfy this case.
        """
        res = self._run(
            "allocate(character(len=max(len(s)*2, iloc+n), kind=ck)::buf)")
        assert res.ok, [d.message for d in res.diagnostics.errors()]

    def test_len_only_is_the_control(self):
        """Control: the same statement WITHOUT KIND converts today.

        Keeps the case honest — the defect is the presence of the KIND
        selector in the type-spec, not the ``type-spec ::`` form itself nor
        the LEN= expression.
        """
        res = self._run(
            "allocate(character(len=max(len(s)*2, iloc+n))::buf)")
        assert res.ok, [d.message for d in res.diagnostics.errors()]
