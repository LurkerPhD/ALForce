"""Per-file -finit-local-zero must reach the generated code.

**为什么整体留 unit(2026-10-02 重审)**: 被测机制是「flag 从**逐文件**的
`compile_commands.json` 传来」。而 e2e 门禁的参考侧 `FORT_BASE` **本来就带**
`-finit-local-zero`, 转换侧也带 `--finit-local-zero`(见 ninja 的真实命令行) ——
于是"故意弄脏栈再读局部量"在 e2e 里**两侧都是 0**, 用例会**假过**, 什么也没证。
只有 unit 能: 自己造一份不带该 flag 的 cc.json, 让"逐文件"这条路径成为唯一来源。


R30.  Judged by printing an un-initialized local after deliberately
dirtying the stack: a callee writes a large buffer, returns, and the next
call reads a same-sized local that reuses those stack slots.

    gfortran, no flag            read= 792.54   (the callee's garbage)
    gfortran -finit-local-zero   read=  0.00

So the printed value is a direct judge of whether the flag took effect,
and the test always compares against a reference built with the SAME
per-file flag.  A flag-boolean check would pass on a conversion that
parsed the flag and then never used it; this cannot.

The flag is a per-FILE property here, exactly as -fno-automatic is:
compile_commands.json carries it on the individual compile line (the e2e
fixture gap_compile_commands_per_file ships that shape).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.compile_commands import parse_compile_commands  # noqa: E402


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


# DIRTY fills the stack region a following call's local will reuse; SHOW
# then reads its own (un-initialized) local of the same size.  Both are
# built -O0 so the frames are not optimised into registers.
CASE = """\
      PROGRAM PDIRTY
      IMPLICIT NONE
      CALL DIRTY
      CALL SHOW
      END
      SUBROUTINE DIRTY
      IMPLICIT NONE
      REAL*8 BIG(2400)
      INTEGER K
      DO K = 1, 2400
        BIG(K) = 7.77D0 * K
      ENDDO
      IF (BIG(1) .GT. 1.0D30) WRITE(*,'(A)') 'x'
      END
      SUBROUTINE SHOW
      IMPLICIT NONE
      REAL*8 W(2400)
      REAL*8 X
      INTEGER N
      N = 0
      IF (W(100) .NE. 0.0D0) N = 1
      IF (X .NE. 0.0D0) N = N + 2
      WRITE(*,'(A,I1)') 'nonzero=', N
      END
"""


def _mkcase(tmp: Path) -> Path:
    src = tmp / "dirty.f"
    src.write_text(CASE)
    return src


def _tag(flags: list) -> str:
    return "_".join(f.lstrip("-") for f in flags) or "none"


def _reference(tmp: Path, src: Path, flags: list):
    exe = tmp / f"ref_{_tag(flags)}"
    r = _run(["gfortran", "-O0", *flags, "-o", str(exe), str(src)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:600]}"
    out = _run([str(exe)], cwd=tmp)
    assert out.returncode == 0, out.stderr[:400]
    return out.stdout


def _converted(tmp: Path, src: Path, flags: list):
    """Convert via compile_commands.json, then build and run."""
    cc = tmp / "compile_commands.json"
    cc.write_text(json.dumps([{
        "directory": str(tmp),
        "file": src.name,
        "arguments": ["gfortran", "-c", *flags, src.name, "-o", "u.o"],
    }]))
    out = tmp / f"gen_{_tag(flags)}"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out), "--compile-commands", str(cc)])
    assert r.returncode == 0, r.stderr[-1500:]
    cpps = list(out.rglob("*.cpp"))
    assert cpps, "no .cpp emitted"
    exe = tmp / f"cpp_{_tag(flags)}"
    r = _run(["g++", "-std=c++17", "-O0", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpps]
             + ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:800]}"
    got = _run([str(exe)], cwd=tmp)
    assert got.returncode == 0, got.stderr[:400]
    return got.stdout


def test_dirty_stack_read_is_zero_under_the_per_file_flag(tmp_path):
    """gfortran zeroes the local under the flag; so must the conversion.

    The reference prints nonzero=0.  If the per-file flag never reached the
    conversion, the generated C++ leaves the local uninitialized, the
    dirty-stack values survive, and it prints nonzero=3.
    """
    src = _mkcase(tmp_path)
    ref = _reference(tmp_path, src, ["-finit-local-zero"])
    assert "nonzero=0" in ref, (
        "the fixture's premise is wrong: gfortran with -finit-local-zero "
        f"did not zero the locals:\n{ref!r}")
    got = _converted(tmp_path, src, ["-finit-local-zero"])
    assert got == ref, (
        "the per-file -finit-local-zero did not reach the generated code: "
        "the dirty-stack values survived where the reference (same flag) "
        f"zeroed them\nreference: {ref!r}\ngenerated: {got!r}")


def test_dirty_stack_actually_pollutes_without_the_flag(tmp_path):
    """The stressor must really dirty the stack, or the test above proves
    nothing — gfortran without the flag has to read a nonzero local."""
    src = _mkcase(tmp_path)
    ref = _reference(tmp_path, src, [])
    assert ref.strip() != "nonzero=0", (
        "the fixture does not actually dirty the stack: gfortran without "
        f"-finit-local-zero still read zeros, so the test cannot "
        f"distinguish the two modes:\n{ref!r}")


def test_declaration_is_not_filled_without_the_flag(tmp_path):
    """No flag in argv ⇒ no fill (structural; the no-flag read is
    undefined on both sides, so it cannot be compared by output)."""
    src = _mkcase(tmp_path)
    cc = tmp_path / "cc_none.json"
    cc.write_text(json.dumps([{
        "directory": str(tmp_path), "file": src.name,
        "arguments": ["gfortran", "-c", src.name, "-o", "u.o"],
    }]))
    out = tmp_path / "gen_none"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out), "--compile-commands", str(cc)])
    assert r.returncode == 0, r.stderr[-1500:]
    code = "\n".join(p.read_text() for p in out.rglob("*.cpp"))
    assert "w({2400}, f2c_r8{})" not in code, (
        "a file with no -finit-local-zero in its compile line was "
        "converted as if it had one:\n"
        + "\n".join(ln for ln in code.splitlines() if " w(" in ln))


def test_parser_sets_the_per_file_flag(tmp_path):
    """The narrow unit behind the behaviour above."""
    (tmp_path / "u.f90").write_text("      PROGRAM P\n      END\n")
    cc = tmp_path / "cc.json"
    cc.write_text(json.dumps([{
        "directory": str(tmp_path), "file": "u.f90",
        "arguments": ["gfortran", "-c", "-finit-local-zero", "u.f90",
                      "-o", "u.o"],
    }]))
    assert parse_compile_commands(cc)[0].flags.finit_local_zero is True
