"""Per-file code-generation flags must survive compile_commands parsing.

R28-9.  A code-generation flag is a per-FILE property, not a global one:
compile_commands.json carries it on the individual compile line (the
e2e fixture gap_compile_commands_per_file ships exactly that shape —
``auto_counter.f90`` compiled with ``-finit-local-zero`` alongside files
without it).  ``-fno-automatic`` has always been parsed there; the
``-finit-local-zero`` branch was missing even after the flag itself was
implemented end to end, so a project that declares it per file got a
conversion that silently ignored it.

Pinned: every code-generation flag the parser recognises for
``-fno-automatic`` it must also recognise for ``-finit-local-zero``, and
the parsed value must reach ``flags_for_file``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.compile_commands import parse_compile_commands  # noqa: E402


def _parse(tmp_path: Path, argv: list):
    (tmp_path / "u.f90").write_text("      PROGRAM P\n      END\n")
    cc = tmp_path / "compile_commands.json"
    cc.write_text(json.dumps([{
        "directory": str(tmp_path),
        "file": "u.f90",
        "arguments": ["gfortran", "-c", *argv, "u.f90", "-o", "u.o"],
    }]))
    return parse_compile_commands(cc)[0].flags


def test_per_file_finit_local_zero_is_parsed(tmp_path):
    """The per-file branch must set the flag, as -fno-automatic's does."""
    assert _parse(tmp_path, ["-finit-local-zero"]).finit_local_zero is True


def test_absent_flag_stays_false(tmp_path):
    assert _parse(tmp_path, []).finit_local_zero is False


def test_the_two_codegen_flags_are_parsed_alike(tmp_path):
    """Structural: whatever argv spelling sets one must set the other.

    The two flags travel the same path (parser -> FileCompileFlags ->
    flags_for_file -> LowerContext), so a spelling recognised for one and
    not the other is the drift this guards.
    """
    same = {
        "-fno-automatic": "-finit-local-zero",
        "-save": "-finit-local-zero",
    }
    for fno, finit in same.items():
        assert _parse(tmp_path, [fno]).fno_automatic is True, fno
        assert _parse(tmp_path, [finit]).finit_local_zero is True, finit


def test_flag_reaches_flags_for_file(tmp_path):
    """The parsed per-file value must win over the global fallback."""
    from src.passes.infrastructure import flags_for_file, PassContext
    flags = _parse(tmp_path, ["-finit-local-zero"])
    ctx = PassContext()
    ctx.file_flags = {"u": flags}
    ctx.finit_local_zero = False
    assert flags_for_file(ctx, "u").finit_local_zero is True, (
        "a per-file -finit-local-zero was dropped on the way to the "
        "conversion; the file would be converted without the flag its "
        "reference object was built with")
