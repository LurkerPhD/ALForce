"""Local-array initialization must follow the reference build's
-finit-local-zero flag, not deepf2c's own policy.

R28-7.  gfortran does NOT zero local arrays by default: -finit-local-zero
is an opt-in code-generation flag (gfortran manual, Code-Gen Options), and
with it off a local array is plain uninitialized memory.  deepf2c instead
zero-filled every owning arr constructor (setZero, which g++ lowers to
calloc), paying 1.23B instructions per deck where the Fortran reference
pays 0.18B for the identical 3,956,041 allocation calls.

The rule this implements (user directive, 2026-09-14): a flag that changes
gfortran's code generation (-fno-automatic, -finit-local-zero) must change
ours the same way — through the same code path, with the declaration
becoming the assignment.  deepf2c does not defend what the Fortran
compiler does not defend: reading an undefined local is UB in Fortran too
(F2018 8.5.16 — a local without an initializer is undefined on entry), and
the corpus (485 MYSTRAN decks, byte-compared) reads none.

Behavior:
* flag OFF (gfortran default) → owning arr constructors do not zero;
  reading before writing is UB exactly as in Fortran.
* flag ON (--finit-local-zero) → locals zero-init, mirroring gfortran's
  flag: INTEGER/REAL/COMPLEX to zero (the LOGICAL-false and
  CHARACTER-null-bytes halves of that flag are already the C++ defaults,
  see the scalar probe below).

The DATA-initializer constructor keeps zero-filling regardless: Fortran
DATA static-init semantics (unlisted elements stay zero) is DEFINED
behavior, not flag-dependent.

Known, accepted divergence (recorded, not defended): a SAVE'd local under
-fno-automatic lives in .bss in gfortran and reads as zero; our `static
arr` heap-allocates and reads as garbage.  Both are reads of an undefined
variable — UB in Fortran as much as in C++ — and the 485-deck corpus
shows no difference.

Pinned here:
  1. no owning arr constructor initializes storage without a fill source
     (derived from the runtime source, not a hand-written member list);
  2. default conversion does not zero-fill a local declaration;
  3. --finit-local-zero emits the fill form (declaration = assignment);
  4. DATA semantics survives in both modes.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

ARRAY_H = ROOT / "src" / "runtime" / "array_v2.h"


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


# ── 1. derived guard over the runtime source ────────────────────────

def _strip_comments(src: str) -> str:
    """Blank out comments, preserving offsets and line structure."""
    out = list(src)
    i, n = 0, len(src)
    while i < n:
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
        else:
            i += 1
    return "".join(out)


_PARAM_TAIL = re.compile(r"([A-Za-z_]\w*)\s*(?:=[^,]*)?$")


def _split_params(text: str) -> list:
    """Split a parameter list at top-level commas (template args nest)."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


def _ctor_specs(src: str) -> list:
    """Every ``arr(...)`` constructor DEFINITION as (params, body).

    Derived from the source text: a definition is an ``arr(`` whose
    balanced parameter list is followed by ``{`` (a declaration ends in
    ``;``).  Constructors with a member-initializer list are included --
    the body is the whole braced region, which is what the fill check
    needs.
    """
    src = _strip_comments(src)
    specs = []
    for m in re.finditer(r"(?<![\w:])arr\s*\(", src):
        i = m.end() - 1
        depth, j = 0, i
        while j < len(src):
            if src[j] == "(":
                depth += 1
            elif src[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        params = src[i + 1:j]
        k = j + 1
        while k < len(src) and src[k] in " \t\r\n":
            k += 1
        # skip a member-initializer list (`: _dims(dims), ...`) to the body
        if k < len(src) and src[k] == ":":
            d = 0
            while k < len(src):
                if src[k] in "([":
                    d += 1
                elif src[k] in ")]":
                    d -= 1
                elif src[k] == "{" and d == 0:
                    break
                k += 1
        if k >= len(src) or src[k] != "{":
            continue  # declaration-only, not a definition
        d, e = 0, k
        while e < len(src):
            if src[e] == "{":
                d += 1
            elif src[e] == "}":
                d -= 1
                if d == 0:
                    break
            e += 1
        specs.append((params, src[k:e + 1]))
    return specs


_ZERO_FILL = re.compile(
    r"_data\s*\.\s*setZero\s*\(\s*\)"
    r"|std::fill\s*\(\s*_data\.begin\(\)\s*,\s*_data\.end\(\)\s*,\s*([^)]*)\)")
_EXTERNAL_COPY = re.compile(
    r"std::copy\s*\(\s*([A-Za-z_]\w*)\s*\.begin\(\)")


def test_no_owning_constructor_zeroes_without_a_fill_source():
    """A whole-storage initialization needs an external fill source.

    Derived, not listed: the constructor set comes from parsing
    ``array_v2.h``, and the "fill source" test reads the constructor's own
    parameter names.  Re-adding ``setZero()`` to the dims constructor --
    the exact regression this round removes -- leaves a zero-fill whose
    only argument is ``T{}`` and no ``std::copy`` of a parameter, so the
    guard fires.
    """
    src = ARRAY_H.read_text(encoding="utf-8")
    specs = _ctor_specs(src)
    assert len(specs) >= 10, (
        f"parsed only {len(specs)} arr constructors from {ARRAY_H.name} -- "
        "the extractor (not the code) is broken")
    offenders = []
    for params, body in specs:
        pnames = {(_PARAM_TAIL.search(p.strip()).group(1)
                   if _PARAM_TAIL.search(p.strip()) else "")
                  for p in _split_params(params)}
        pnames.discard("")
        copies = {m.group(1) for m in _EXTERNAL_COPY.finditer(body)}
        for m in _ZERO_FILL.finditer(body):
            arg = (m.group(1) or "").strip()
            # A fill whose argument is a parameter, or any storage
            # initialized alongside a copy FROM a parameter, is a real
            # fill (the fill ctors and the DATA ctor).  Anything else is
            # an unconditional zero-fill.
            if arg in pnames or (copies & pnames):
                continue
            offenders.append(
                f"arr({params.strip()}) initializes storage to "
                f"{arg or 'zero'} with no fill source")
    assert not offenders, (
        "owning arr constructors zero-fill storage the reference build "
        "leaves uninitialized (gfortran's default; -finit-local-zero is "
        "opt-in, and deepf2c's --finit-local-zero emits the fill "
        "constructor on the CONVERSION side instead):\n"
        + "\n".join(offenders))


def test_default_scalars_are_already_the_gfortran_default():
    """The flag's non-arithmetic halves are the C++ default already.

    gfortran's -finit-local-zero also sets LOGICAL to false and CHARACTER
    to null bytes; C++ value-initialization already does both, so the
    conversion needs no separate rule for them (the zero_init mark covers
    the arrays, whose constructors would otherwise allocate garbage).
    """
    code = _generate_scalars()
    assert "f2c_l4 l = {0};" in code, (
        "LOGICAL local is not false-initialized:\n"
        + "\n".join(ln for ln in code.splitlines() if " l = " in ln))
    assert "f2c_i4 i = {0};" in code, "INTEGER local is not zero-initialized"
    assert "f2c_r8 x = {0};" in code, "REAL local is not zero-initialized"


def _generate(tmp: Path, tag: str, extra_args: tuple = ()) -> str:
    f = tmp / f"{tag}.f"
    f.write_text(CASE)
    out = tmp / f"out_{tag}"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out), *extra_args])
    assert r.returncode == 0, r.stderr[-2000:]
    cpps = list(out.rglob("*.cpp"))
    assert cpps, f"no .cpp emitted for {tag}"
    return "\n".join(p.read_text() for p in cpps)


def _generate_scalars() -> str:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        f = tmp / "sc.f90"
        f.write_text(
            "program ps\n"
            "  implicit none\n"
            "  integer :: i\n"
            "  real*8 :: x\n"
            "  logical :: l\n"
            "  character*4 :: c\n"
            "  write(*,'(I8)') i\n"
            "  write(*,'(F8.2)') x\n"
            "  write(*,'(L2)') l\n"
            "  write(*,'(A)') c\n"
            "end program ps\n")
        out = tmp / "o"
        r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
                  str(f), "-o", str(out), "--finit-local-zero"])
        assert r.returncode == 0, r.stderr[-1500:]
        return "\n".join(p.read_text() for p in out.rglob("*.cpp"))


# A local array passed to an INTENT(OUT) dummy then read — legal Fortran
# (the callee defines it, and Fortran's INTENT(OUT) makes the actual
# undefined on entry, F2018 15.5.2.5).  Its declaration must not
# zero-fill when the reference build runs without -finit-local-zero.
CASE = """\
      PROGRAM P
      REAL*8 X, Y
      X = 0.0
      Y = 0.0
      CALL OUTER(X, Y)
      WRITE(*, '(F8.2)') Y
      END
      SUBROUTINE OUTER(X, Y)
      IMPLICIT NONE
      REAL*8 X, Y
      REAL*8 W(4)
      CALL FILL(W)
      Y = W(1) + W(2) + W(3) + W(4)
      X = Y
      END
      SUBROUTINE FILL(W)
      IMPLICIT NONE
      REAL*8, INTENT(OUT) :: W(4)
      INTEGER I
      DO I = 1, 4
        W(I) = REAL(I)
      ENDDO
      END
"""


def _w_decls(code: str) -> list:
    """The OWNING local W declaration lines (the dummy view has _p_w)."""
    return [ln for ln in code.splitlines()
            if "f2c::arr" in ln and " w(" in ln.replace("w (", "w(")
            and "_p_w" not in ln]


def test_default_conversion_does_not_zero_locals(tmp_path):
    """Flag off (gfortran default): owning arr declarations must not zero.

    gfortran passes uninitialized memory; matching it is the only
    behavior-faithful choice, and the corpus (485 decks byte-compared)
    contains no read of an undefined local.
    """
    code = _generate(tmp_path, "dflt")
    decls = _w_decls(code)
    assert decls, "the local W was not emitted as an owning arr declaration"
    # Flag off → plain dims constructor (uninitialized, gfortran default):
    # NOT the fill form `({dims}, T{})` and NOT any zero-init spelling.
    bad = [ln for ln in decls
           if ", f2c_r8{})" in ln or ", f2c_r8{}" in ln
           or ".fill(0" in ln or "setZero" in ln]
    assert not bad, (
        "default conversion zero-fills local arrays, but the reference "
        "build runs gfortran WITHOUT -finit-local-zero — locals are "
        "uninitialized there.  The zero-fill is 1.23B instructions/deck "
        "the reference never spends:\n" + "\n".join(bad))


def test_finit_local_zero_zeroes_locals(tmp_path):
    """--finit-local-zero: the declaration IS the assignment."""
    code = _generate(tmp_path, "flz", ("--finit-local-zero",))
    decls = _w_decls(code)
    assert decls, "the local W was not emitted as an owning arr declaration"
    assert all("f2c_r8{}" in ln or "f2c_r8{})" in ln for ln in decls), (
        "--finit-local-zero must restore zero-initialization (gfortran "
        "-finit-local-zero semantics) by emitting the fill constructor, "
        "but the declaration is uninitialized:\n" + "\n".join(decls))


def _emit_and_build(tmp_path, tag: str, source: str):
    """Generate *source* under --finit-local-zero and compile the result.

    Returns (code, compile_result) so each case can assert on both the
    emitted declaration and whether it actually builds.
    """
    src = tmp_path / f"{tag}.f90"
    src.write_text(source)
    out = tmp_path / f"o_{tag}"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out), "--finit-local-zero"])
    assert r.returncode == 0, r.stderr[-1500:]
    cpps = list(out.rglob("*.cpp"))
    assert cpps, f"no .cpp emitted for {tag}"
    code = "\n".join(p.read_text() for p in cpps)
    exe = tmp_path / f"{tag}_exe"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpps]
             + ["-o", str(exe), "-lpthread"])
    return code, r


def test_finit_local_zero_covers_multidim(tmp_path):
    """The rank>=2 fill constructor is reachable from real lowering."""
    code, r = _emit_and_build(
        tmp_path, "md",
        "program pm\n"
        "  implicit none\n"
        "  real*8 :: a(3, 4)\n"
        "  write(*,'(F8.2)') sum(a)\n"
        "end program pm\n")
    assert re.search(r"f2c::arr<f2c_r8, 2> a\(\{3, 4\}, f2c_r8\{\}\)", code), (
        "rank-2 local was not emitted with the multi-dim fill "
        "constructor:\n" + "\n".join(
            ln for ln in code.splitlines() if " a(" in ln))
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1200]}"


def test_finit_local_zero_covers_multidim_character(tmp_path):
    """The flag's zero-fill must not be limited to arithmetic element types.

    gfortran's -finit-local-zero sets CHARACTER to null bytes, so a rank>=2
    CHARACTER local needs the same treatment as a numeric one.  Emitting
    the numeric-only fill constructor here would not compile at all --
    which is exactly what a NASTRAN bulk-data declaration runs into.
    """
    code, r = _emit_and_build(
        tmp_path, "charmd",
        "program pc\n"
        "  implicit none\n"
        "  character*4 :: names(3,2)\n"
        "  names(1,1) = 'ab'\n"
        "  write(*,'(A)') names(1,1)\n"
        "end program pc\n")
    decls = [ln for ln in code.splitlines() if "names(" in ln and "f2c::arr" in ln]
    assert decls, "the rank-2 CHARACTER local was not emitted"
    assert r.returncode == 0, (
        "the --finit-local-zero declaration for a rank>=2 CHARACTER local "
        "does not compile:\n" + "\n".join(decls) + "\n" + r.stderr[:1200])


def test_data_initializer_still_zeroes(tmp_path):
    """DATA semantics is defined Fortran behavior, never flag-dependent.

    A DATA value list fills in column-major order and unmentioned
    elements stay zero.  The generated program's OUTPUT must reflect
    that (V = 7 8 0 0) in the default (no -finit-local-zero) mode.
    """
    src = tmp_path / "data.f90"
    src.write_text("""\
program pd
  integer :: v(6)
  data v / 7, 8, 4*0 /
  write(*, '(6I3)') v
end program pd
""")
    out = tmp_path / "out_data"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    assert r.returncode == 0, r.stderr[-1500:]
    cpps = list(out.rglob("*.cpp"))
    assert cpps, "no .cpp emitted"
    gfortran_ref = tmp_path / "ref_data"
    r = _run(["gfortran", "-o", str(gfortran_ref), str(src)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:800]}"
    ref = _run([str(gfortran_ref)], cwd=tmp_path).stdout.strip()
    exe = tmp_path / "gen_data"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpps] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:800]}"
    got = _run([str(exe)], cwd=tmp_path).stdout.strip()
    assert got == ref, (
        "DATA unlisted-elements-stay-zero semantics changed: "
        f"gfortran {ref!r} vs generated {got!r}")
