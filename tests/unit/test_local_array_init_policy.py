"""Local-array initialization must follow the reference build's
-finit-local-zero flag, not alforce's own policy.

R28-7.  gfortran does NOT zero local arrays by default: -finit-local-zero
is an opt-in code-generation flag (gfortran manual, Code-Gen Options), and
with it off a local array is plain uninitialized memory.  alforce instead
zero-filled every owning arr constructor (setZero, which g++ lowers to
calloc), paying 1.23B instructions per deck where the Fortran reference
pays 0.18B for the identical 3,956,041 allocation calls.

The rule this implements (user directive, 2026-09-14): a flag that changes
gfortran's code generation (-fno-automatic, -finit-local-zero) must change
ours the same way — through the same code path, with the declaration
becoming the assignment.  alforce does not defend what the Fortran
compiler does not defend: reading an undefined local is UB in Fortran too
(F2018 8.5.16 — a local without an initializer is undefined on entry), and
the corpus (485 MYSTRAN decks, byte-compared) reads none.

**迁移(2026-10-11)**: 判据面按**断言本身**分两半 ——

* **发射形态**那半边("flag 关: 声明不带填充" / "flag 开: declaration IS the
  assignment" / 标量已是 gfortran 默认 / rank>=2 数值与字符 / 派生类型**不**填充)
  已迁 ``tests/codegen_check/finit_local_zero_init_form.f90``:
  ``alforce_pipeline_cmd`` 对 GFORTRAN 配置传 ``--finit-local-zero``, 故这些
  形态用 ``CHECK[GFORTRAN]`` / ``CHECK[IFORT]`` 钉住; DATA 语义(定义行为, 与
  flag 无关)由 ``tests/e2e_single/data_initializer_zeroes_unmentioned.f90``
  运行对拍。
* **Python 源码内部 / 参考编译器 / 编译**那几条留在这里: 一条解析
  ``src/runtime/array_v2.h`` 的全部 arr 构造函数(不许有无源零填), 一条用
  gfortran ``-S`` 证明 ``-finit-local-zero`` 对派生类型局部量是 no-op(参考
  编译器的行为是权威), 一条按反射枚举 ``src/cpp_ir`` 的类型层级(零填集合是
  一个受保护的划分); 另有两条把 flag 形态**编译**一遍 ——
  ``f2c::fstring<N>`` 的填充构造子在 rank>=2 上能不能编过, 是 codegen_check
  表达不了的(它只比对文本, 不建 C++)。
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
        "opt-in, and alforce's --finit-local-zero emits the fill "
        "constructor on the CONVERSION side instead):\n"
        + "\n".join(offenders))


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
# enumerated set, and a derived type is outside it.  alforce's zero_init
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


# ── the flag's emitted form must actually COMPILE ───────────────────
#
# The emitted spelling of the fill is asserted textually in
# tests/codegen_check/finit_local_zero_init_form.f90.  What a codegen-check
# cannot do is COMPILE it: a fill constructor that exists for the numeric
# element type but not for CHARACTER is a form that looks right and fails the
# build (exactly what a NASTRAN bulk-data declaration ran into).  These two
# assert the compile, which only a test with a compiler can.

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
    """The rank>=2 fill constructor is reachable and compiles."""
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
    which is exactly what a NASTRAN bulk-data declaration runs into.  The
    emitted spelling is pinned in the codegen-check; this pins the compile.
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
