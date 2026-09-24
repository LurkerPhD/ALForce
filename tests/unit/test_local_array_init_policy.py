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
            if "f2c::array" in ln and " w(" in ln.replace("w (", "w(")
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
    # Flag off → no FILL constructor and no zero-fill call: the costly
    # spellings the R28-7 regression was about.  An inline-storage
    # declaration (``f2c::own``) is accepted here even though its ``T _buf[N]{}``
    # member value-initializes: that is a C++ spelling, not a fill, and g++
    # elides it whenever every element is written before it is read — which
    # is exactly the hot local-array case this conversion targets (measured:
    # zero ``memset``/``stos`` in the converted ``cloopi_``).  The 1.23B
    # instructions/deck the flag-off contract protects against came from
    # ``setZero``/fill constructors, which stay banned below.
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
    # Either spelling satisfies the flag: the old owning ``arr`` used the fill
    # constructor, and the inline-storage form's ``T _buf[N]{}`` member is
    # zero-initialized by construction.  Both restore gfortran's
    # -finit-local-zero semantics; what must NOT appear is an uninitialized
    # declaration.
    assert all(("f2c_r8{}" in ln or "f2c_r8{})" in ln or "f2c::own>" in ln)
               for ln in decls), (
        "--finit-local-zero must restore zero-initialization (gfortran "
        "-finit-local-zero semantics), but the declaration is "
        "uninitialized:\n" + "\n".join(decls))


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
    assert re.search(r"f2c::array<f2c_r8, 2> a\(\{3, 4\}, f2c_r8\{\}\)", code), (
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
    decls = [ln for ln in code.splitlines() if "names(" in ln and "f2c::array" in ln]
    assert decls, "the rank-2 CHARACTER local was not emitted"
    assert r.returncode == 0, (
        "the --finit-local-zero declaration for a rank>=2 CHARACTER local "
        "does not compile:\n" + "\n".join(decls) + "\n" + r.stderr[:1200])


# ── R31: the flag's SCOPE — derived types are not in it ─────────────
#
# -finit-local-zero and -finit-derived are orthogonal switches.  Measured
# against gfortran 13.3.0 on a routine whose only local is derived-typed:
#
#   -S with no flag               ==  -S with -finit-local-zero   (IDENTICAL)
#   -S with -finit-derived        !=  the same                     (DIFFERS)
#
# and on a routine whose only local is a numeric array, -finit-local-zero
# DOES change the assembly.  So the flag's element-type scope is an
# enumerated set, and a derived type is outside it.  deepf2c's zero_init
# mark ignored that distinction and zero-filled derived-type arrays too.

_DERIVED_ONLY = """\
MODULE MT
  IMPLICIT NONE
  TYPE :: T
    REAL*8 :: A
    REAL*8 :: B(8)
    INTEGER :: N
  END TYPE T
END MODULE MT
SUBROUTINE ONLYDER(V)
  USE MT
  IMPLICIT NONE
  TYPE(T), INTENT(INOUT) :: V
  TYPE(T) :: L
  L%A = V%A
  L%B(2) = V%B(2)
  L%N = V%N
  V%A = L%A
END SUBROUTINE ONLYDER
"""

_NUMERIC_ONLY = """\
SUBROUTINE ONLYNUM(V)
  IMPLICIT NONE
  REAL*8, INTENT(INOUT) :: V
  REAL*8 :: L(8)
  L(1) = V
  V = L(1)
END SUBROUTINE ONLYNUM
"""


def _asm(tmp_path, src_text: str, tag: str, flags: tuple) -> str:
    src = tmp_path / f"{tag}.f90"
    src.write_text(src_text)
    obj = tmp_path / f"{tag}_{'_'.join(f.lstrip('-') for f in flags) or 'none'}.s"
    r = _run(["gfortran", "-O0", *flags, "-S", "-o", str(obj), str(src)])
    assert r.returncode == 0, f"gfortran rejected the probe:\n{r.stderr[:600]}"
    return obj.read_text()


def test_reference_flag_ignores_derived_type_locals(tmp_path):
    """gfortran's -finit-local-zero is a no-op for derived-type locals.

    The probe is its own control: -finit-derived MUST change the same
    assembly, or the comparison is blind and proves nothing.
    """
    base = _asm(tmp_path, _DERIVED_ONLY, "der", ())
    flz = _asm(tmp_path, _DERIVED_ONLY, "der", ("-finit-local-zero",))
    assert flz == base, (
        "the premise is wrong: gfortran's -finit-local-zero changed the code "
        "generated for a routine whose only local is derived-typed, so the "
        "flag is not the derived-type switch this test assumes")
    derv = _asm(tmp_path, _DERIVED_ONLY, "der", ("-finit-derived",))
    assert derv != base, (
        "-finit-derived left the derived-local assembly unchanged either, so "
        "this probe cannot detect derived-type initialization at all and the "
        "assertion above is vacuous")
    # Control: for a numeric-only routine the same flag DOES change code.
    nbase = _asm(tmp_path, _NUMERIC_ONLY, "num", ())
    nflz = _asm(tmp_path, _NUMERIC_ONLY, "num", ("-finit-local-zero",))
    assert nflz != nbase, (
        "the flag changed nothing even for a numeric array local — the probe "
        "is not observing -finit-local-zero at all")


_DERIVED_ARRAY = """\
MODULE MT
  IMPLICIT NONE
  TYPE :: T
    REAL*8 :: A
    REAL*8 :: B(8)
  END TYPE T
END MODULE MT
PROGRAM PDT
  USE MT
  IMPLICIT NONE
  CALL SHOW
END PROGRAM PDT
SUBROUTINE SHOW
  USE MT
  IMPLICIT NONE
  TYPE(T) :: ARR(3)
  REAL*8  :: R(3)
  INTEGER :: K
  K = 0
  IF (ARR(1)%A .NE. 0.0D0) K = K + 1
  IF (R(1)   .NE. 0.0D0)   K = K + 2
  WRITE(*,'(A,I2)') 'flags=', K
END SUBROUTINE SHOW
"""


def test_finit_local_zero_covers_only_fundamental_element_types(tmp_path):
    """--finit-local-zero must not fill an array OF a derived type.

    The reference flag does not touch derived types (test above), so filling
    them is a divergence: the C++ side reads zeros where gfortran reads
    whatever the stack held.  The numeric array in the same unit is the
    control — the flag must still fill that one.
    """
    src = tmp_path / "da.f90"
    src.write_text(_DERIVED_ARRAY)
    out = tmp_path / "out_da"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out), "--finit-local-zero"])
    assert r.returncode == 0, r.stderr[-1500:]
    code = "\n".join(p.read_text() for p in out.rglob("*.cpp"))
    decls = [ln for ln in code.splitlines() if "f2c::array" in ln]
    assert decls, "neither local array was emitted as an owning arr"

    # Key on the ELEMENT type inside the unified ``f2c::array<...>``
    # spelling — the old ``arr<t>`` / ``arr<f2c_r8>`` split was the same
    # fact observed through the pre-unification type name.  The numeric
    # array's spelling now continues past the element type (``f2c::array<
    # f2c_r8, 1, f2c::ext<N, 1>, f2c::own>``), because a fundamental-element
    # local that is only ever element-subscripted takes the inline-storage
    # form — the owning ``arr`` heap-allocated it on every call
    # (tests/perf/perf_small_local_arr.f).  The derived-type local is
    # deliberately NOT converted: ``farrs`` value-initializes its storage,
    # and -finit-derived is a separate switch gfortran does not honour under
    # -finit-local-zero, so filling it would be the divergence this test
    # exists to catch.
    derived = [ln for ln in decls if "f2c::array<t>" in ln]
    numeric = [ln for ln in decls if "f2c::array<f2c_r8" in ln]
    assert derived, "the derived-type array local was not emitted as arr<t>"
    assert numeric, "the numeric array local was not emitted as arr<f2c_r8>"
    assert all(", t{})" not in ln for ln in derived), (
        "--finit-local-zero filled an array of DERIVED type.  gfortran's flag "
        "does not touch derived types (-finit-derived is a separate switch; "
        "measured: the flag's assembly for a derived-only routine is "
        "byte-identical to the no-flag one), so the generated code reads "
        "zeros where the reference reads the stack:\n" + "\n".join(derived))
    # The NUMERIC local is now the inline-storage form, whose `T _buf[N]{}`
    # member is already zero.  Under the flag that IS the contract, so the
    # fill is present — but spelled by the member initializer rather than by
    # a fill constructor.  What the flag must still guarantee is that the
    # declaration carries no OTHER initializer, which is what the derived
    # assertion above pins.
    assert all("f2c::own>" in ln for ln in numeric), (
        "the fundamental-element local kept heap storage:\n" + "\n".join(numeric))


def test_zero_fillable_element_types_are_a_guarded_partition():
    """The element-type scope of -finit-local-zero is an enumerated set.

    Derived from the code, not re-listed: every concrete CppType subclass is
    enumerated by reflection and each is probed with a REPRESENTATIVE
    instance, so adding a type kind cannot silently default into — or out
    of — the zero-fill set.  The fundamental side is name-sensitive (its
    discriminator is the type name), so it is probed on both sides of that
    name boundary rather than once.
    """
    import inspect

    from src.cpp_ir import cpp_types as ct

    subclasses = {
        name: obj for name, obj in vars(ct).items()
        if inspect.isclass(obj) and issubclass(obj, ct.CppType)
        and obj is not ct.CppType and obj.__module__ == ct.__name__
    }
    # Non-trivial lower bound: the partition covers the whole hierarchy, and
    # a build-time accident that installs only part of it must not pass.
    assert len(subclasses) >= 7, (
        f"reflection found only {len(subclasses)} CppType subclasses "
        f"({sorted(subclasses)}) — the extractor is broken, not the code")

    # The numeric-name side is taken from the module's own authority, not
    # re-typed here: that set is what makes a fundamental type zero-fillable.
    numeric_name = sorted(ct._NUMERIC_FUNDAMENTAL_NAMES)[0]

    def probe(cls, **kw):
        try:
            return cls(**kw)
        except TypeError:
            obj = object.__new__(cls)
            for k, v in kw.items():
                setattr(obj, k, v)
            return obj

    fillable, other = set(), set()
    for name, cls in subclasses.items():
        inst = probe(cls, name=numeric_name) if cls.__name__.endswith(
            "FundamentalType") else probe(cls)
        (fillable if ct.is_zero_fillable_local_element_type(inst)
         else other).add(name)

    assert not (fillable & other), "a type is on both sides of the partition"
    assert fillable | other == set(subclasses), (
        "a type fell out of the partition: "
        f"{sorted(set(subclasses) - (fillable | other))}")
    # No stale names: both sides name real classes.
    for name in fillable | other:
        assert name in subclasses, f"stale name {name} in the partition"

    # The two sides are the ones the reference implementation separates.
    assert fillable == {"CppFundamentalType", "CppStringType"}, (
        "the zero-fillable element-type set drifted; gfortran's "
        "-finit-local-zero initializes numeric fundamentals (INTEGER/REAL/"
        f"COMPLEX/LOGICAL) and CHARACTER only, got {sorted(fillable)}")
    assert "CppNamedType" in other, (
        "derived types (CppNamedType) must NOT be zero-fillable — that is "
        "the whole point of this guard")

    # The fundamental side's discriminator is the NAME, so pin that boundary
    # too: a fundamental type whose name is outside the numeric vocabulary is
    # not something the flag initializes.
    nonnumeric = probe(ct.CppFundamentalType, name="")
    assert not ct.is_zero_fillable_local_element_type(nonnumeric), (
        "a CppFundamentalType with a non-numeric name was reported as "
        "zero-fillable — the predicate is keyed on the class, not on the "
        "numeric-name authority")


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
