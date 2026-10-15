"""A STOP statement's stop-code is the VALUE of its character literal.

The semantic authority is the character literal itself (F2018 7.4.4 / R724):
a literal is delimited by ONE quote character, its interior is the value, and
a DOUBLED delimiter inside the interior means one delimiter character.  So the
stop-code of ``stop '"'`` is the one-character string ``"``, and that of
``stop 'don''t'`` is ``don't``.

``src/parser/parser.py::parse_stop`` converted the raw source token to that
value with ``.strip("'\\"")`` — a character-class strip that removes EVERY
leading/trailing quote CHARACTER instead of one delimiter pair.  Measured on
the fixture below:

    Fortran source      value (gfortran)   emitted C++ (before the fix)
    stop '"'            "                  f2c::stop();            <- LOST
    stop 'don''t'       don't              f2c::stop("don''t");    <- unfolded
    stop "don""t"       don"t              f2c::stop("don""t");    <- unfolded
    stop 'plain'        plain              f2c::stop("plain");    <- control

WHERE THE ASSERTION LIVES.  STOP writes its stop-code to STDERR, which the
diff harness does not record (scripts_v2/util/f2c_diff.py: "stderr is NOT part
of the record"), so no e2e diff can observe the message: the fixture
``tests/e2e_single/gap_stop_message_quote.f90`` is the gfortran-verified
reference (it compiles, runs and exits 0), and the message is pinned here —
where the C++ compiler sees it — by driving that same fixture through the real
parser and the real pass pipeline.

The control is ``stop 'plain'``: an ordinary quoted stop-code token.  It
converts correctly today, so "the token is quoted" alone cannot make these
tests red.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, ".")

from src.compile_commands import FileCompileFlags
from src.lexer.lexer import tokenize
from src.parser.parser import FortranParser
from src.passes.infrastructure import PassContext, PassPipeline
from src.passes.pipeline_def import _PIPELINE_PASSES
from src.steps.step3_parse import ast_to_dict

FIXTURE = Path(__file__).resolve().parents[1] / "e2e_single" / \
    "gap_stop_message_quote.f90"

#: ``(stop-code as written in Fortran source, the value it denotes, the C++
#: call the emitter must produce)`` for the three quote-valued spellings the
#: fixture carries.
STOP_CODES = [
    ("stop '\"'", '"', 'f2c::stop("\\"");'),
    ("stop 'don''t'", "don't", 'f2c::stop("don\'t");'),
    ("stop \"don\"\"t\"", 'don"t', 'f2c::stop("don\\"t");'),
]

#: The control: an ordinary quoted stop-code token, correct today.
CONTROL = ("stop 'plain'", "plain", 'f2c::stop("plain");')


def _parse(source: str):
    """Parse *source*; return the parser (for its errors) and the units."""
    p = FortranParser(tokenize(source, source_file="t.f90", free_format=True),
                      "t.f90")
    return p, p.parse()


def _stop_messages(units) -> list:
    """Every Stop node's message, in source order, from parsed *units*."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("__type__") == "Stop":
                found.append(node.get("message"))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    for u in units:
        walk(ast_to_dict(u))
    return found


def _emit(source_path: Path) -> str:
    """Run *source_path* through the canonical pass pipeline; the emitted C++."""
    ast = FortranParser(
        tokenize(source_path.read_text(), source_file="t.f90", free_format=True),
        "t.f90").parse()
    units = [ast_to_dict(u) for u in ast]
    pr = {"files": [{"status": "ok", "units": units,
                     "source_path": "t.f90", "id": "f001", "flags": {}}]}
    ctx = PassContext.from_config(
        {"int_width": 4, "real_width": 4, "name_suffix": "_",
         "fortran_compiler": "gfortran", "saveall": False})
    ctx.file_flags = {"f001": FileCompileFlags()}
    res = PassPipeline(_PIPELINE_PASSES).run(ctx, pr)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return ctx._emitted["t.f90"]["cpp"]


class TestStopMessageIsTheLiteralValue:
    """``parse_stop`` turns the token into the literal's VALUE."""

    @pytest.mark.parametrize("stop_code,value,_cpp", STOP_CODES + [CONTROL])
    def test_the_message_is_the_literals_value(self, stop_code, value, _cpp):
        """Each spelling's stop-code is the value the delimiter rule defines.

        The control (``stop 'plain'``) is the last case: it holds today, so
        "the token is quoted" alone cannot make this test red.
        """
        p, units = _parse(f"program p\n  {stop_code}\nend program p\n")
        assert not p.errors, p.errors
        assert _stop_messages(units) == [value]


class TestEmittedStopCallCarriesTheMessage:
    """What the C++ compiler sees for the whole fixture.

    The fixture holds all three stop-code spellings plus the statements around
    them, so one pipeline run pins the emitted calls together.
    """

    def test_the_three_stop_codes_reach_the_emitted_cpp(self):
        cpp = _emit(FIXTURE)
        missing = [call for _, _, call in STOP_CODES if call not in cpp]
        assert not missing, (
            "the emitted C++ does not carry these stop-codes:\n  "
            + "\n  ".join(missing)
            + "\n--- emitted ---\n" + cpp)
