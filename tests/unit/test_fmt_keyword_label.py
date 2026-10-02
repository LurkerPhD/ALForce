"""``FMT = <label>`` must resolve the FORMAT label exactly as the position form does.

Source: `benchmarks/lapack/BLAS/TESTING/sblat2.f` (and its 23 siblings).  The
keyword form is the one LAPACK actually uses::

    READ( NIN, FMT = 9984, END = 80 )SNAMET, LTESTT          ! line 276
    9984 FORMAT( A10, L2 )                                   ! line 431

The generated code kept the *label number* as if it were a format argument::

    sblat2.cpp:3267: error: no matching function for call to 'read(f2c_i8&, int)'
        auto _f2c_r = f2c::read(nin, 9984);
    io.h:2262: note: candidate: 'f2c::read(int, const char*)' (near match)
    sblat2.cpp:3267: error: invalid conversion from 'int' to 'const char*'

— 15 sites x 2 diagnostics each in the corpus.

Fortran defines the parenthesized keyword form and the position form as the
SAME thing: ``READ( NIN, 9984 )`` and ``READ( NIN, FMT = 9984 )`` differ only in
spelling, because the second position of the ``READ`` specifier list IS the
format.  So this file states the contract as an *equality between the two
spellings* rather than against a hard-coded string: the two fixtures below are
the same program transposed by a one-line substitution, so a test that
transcribes an expected format would be asserting my reading of the FORMAT
grammar, while comparing the two spellings asserts the language rule itself.

The third test pins the failure that actually stopped the build — an EXTERNAL
unit ``read`` — because the internal-unit form (``READ( LINE, ... )``) lands on
a different runtime call (``f2c::sscanf``) and, on the write side, on a
Hollerith-taking overload that silently swallows the integer: it compiles and
reads garbage, so compiling is not evidence there.  External unit has no such
overload, which is why the corpus fails loudly instead of quietly.


**留 unit（2026-10-02 重审）**: fixture 从 unit 5 **读输入**(`READ(NIN,...)`), 而 e2e 的判词用 `stdin=subprocess.DEVNULL` 跑, 喂不了输入。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The program, written once.  ``{FMT}`` is replaced by the two spellings.
READ_WRITE = """\
      PROGRAM RW{FMTKW}
      CHARACTER*10 SNAMET
      CHARACTER*20 LINE
      LOGICAL LTEST
      INTEGER NIN, N
      NIN = 5
      N = 42
      READ( NIN, {FMT}9984 )SNAMET
      READ( LINE, {FMT}9984 )SNAMET, LTEST
      WRITE( LINE, {FMT}9985 )N
 9984 FORMAT( A10, L2 )
 9985 FORMAT( 'N=', I4 )
      END
"""


def _program(keyword: bool) -> str:
    """The fixture, spelled with the keyword form or the position form."""
    return READ_WRITE.format(FMT="FMT = " if keyword else "",
                             FMTKW="KW" if keyword else "PS")


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _emit(tmp_path: Path, keyword: bool, name: str) -> str:
    src = tmp_path / f"{name}.f"
    src.write_text(_program(keyword))
    out = tmp_path / name
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, (f"no .cpp emitted for the {name} fixture:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    return cpp[0].read_text()


def _split_args(arglist: str) -> list:
    """Split a C++ argument list on commas that are NOT inside a string literal.

    The format string itself carries commas — ``"(A10,L2)"`` — so a plain
    ``split(",")`` truncates the very value under test.
    """
    args, cur, quote = [], "", None
    for ch in arglist:
        if quote:
            cur += ch
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            cur += ch
        elif ch == ",":
            args.append(cur)
            cur = ""
        else:
            cur += ch
    args.append(cur)
    return args


def _fmt_args(text: str) -> dict:
    """The second argument of every format-carrying I/O call, by call name.

    ``f2c::read(unit, FMT)`` / ``f2c::sscanf(buf, FMT)`` /
    ``f2c::write(unit, FMT)`` / ``f2c::sprintf(buf, FMT)`` — the format slot is
    argument 2 in each.  Argument 1 is a unit or a buffer, never the format.
    """
    found = {}
    for call, arg in re.findall(
            r"\bf2c::(read|write|sscanf|sprintf)\(([^;]*)\)", text):
        args = _split_args(arg)
        if len(args) >= 2:
            found.setdefault(call, []).append(args[1].strip())
    return found


@pytest.mark.skipif(shutil.which("gfortran") is None,
                    reason="gfortran pins that both spellings are the same program")
def test_the_keyword_form_and_the_position_form_agree_on_the_format(tmp_path):
    """``FMT = 9984`` and ``9984`` must resolve to one and the same format."""
    # The claim "these are the same program" is gfortran's, not mine: it must
    # accept both spellings (it does — the FORMAT statement sits before END,
    # as in sblat2.f, so this is a legal pair, unlike a trailing FORMAT after
    # END which gfortran rejects with "Two main PROGRAMs").
    for keyword in (False, True):
        f = tmp_path / f"legal_{keyword}.f"
        f.write_text(_program(keyword))
        r = _run(["gfortran", "-fsyntax-only", str(f)])
        assert r.returncode == 0, (
            f"gfortran rejected the {'keyword' if keyword else 'position'} "
            f"spelling, so it cannot be the reference:\n{r.stderr[:1200]}")

    kw = _fmt_args(_emit(tmp_path, True, "kw"))
    pos = _fmt_args(_emit(tmp_path, False, "pos"))

    assert pos, "the position form emitted no format argument at all"
    assert kw, "the keyword form emitted no format argument at all"
    assert kw == pos, (
        "the keyword spelling of the format specifier resolved differently "
        "from the position spelling — Fortran makes them the same program:\n"
        f"  FMT = 9984 → {kw}\n  9984       → {pos}")


def test_an_external_unit_format_label_compiles(tmp_path):
    """The corpus failure: ``READ( NIN, FMT = 9984 )`` must not pass a label as a format.

    ``f2c::read`` has no integer-format overload (unlike the internal-unit
    ``f2c::sscanf`` path), so a label left unresolved is a hard compile error —
    which is exactly how the corpus reported it.
    """
    if shutil.which("g++") is None:
        pytest.skip("g++ is required to compile the generated unit")

    src = tmp_path / "ext.f"
    src.write_text(_program(True))
    out = tmp_path / "ext"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    gen = list(out.glob("*.cpp"))
    assert gen, "no .cpp emitted for the external-unit fixture"

    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime"), "-fsyntax-only", str(gen[0])])
    assert r.returncode == 0, (
        "a FORMAT label in the keyword spelling reached the runtime as an "
        "integer, which no f2c::read overload accepts:\n" + r.stderr[:2500])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
