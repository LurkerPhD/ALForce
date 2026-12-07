"""Per-file -finit-local-zero must reach the generated code (unit residue).

R30.  Judged by printing an un-initialized local after deliberately dirtying
the stack: a callee writes a large buffer, returns, and the next call reads a
same-sized local that reuses those stack slots.

    gfortran, no flag            read= 792.54   (the callee's garbage)
    gfortran -finit-local-zero   read=  0.00

**迁移(2026-10-11)**: 「逐文件 flag 真的传到了生成码」那两条（dirty-stack 读
回 0 的那条 + "没有 flag 时真的读到脏栈" 的对照）已由
``tests/e2e_multi/gap_compile_commands_per_file/`` 承载 —— 那是自带的
``protocol_fortran.json``（逐文件 compile line）+ 参考与转换两侧 stdout 对拍,
即「converted+built+run, stdout vs gfortran」，比 unit 里单文件跑得更整。

**留在这里的是 unit 的面**（e2e / codegen_check 表达不了），且**不能**变成 e2e：

  * 被测机制是「flag 从**逐文件**的 compile_commands.json 传来」。e2e 门禁的
    参考侧 FORT_BASE **本来就带** -finit-local-zero, 转换侧也带
    --finit-local-zero —— 于是"故意弄脏栈再读局部量"在 e2e 里**两侧都是 0**,
    用例会**假过**。只有 unit 能自己造一份不带该 flag 的 cc.json。
  * e2e 用的是**全局** flag 形态, 拿不到一份"这一条编译行没说"的逐文件输入。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from alforce.compile_commands import FileCompileFlags, parse_compile_commands  # noqa: E402
from alforce.passes.infrastructure import PassContext, flags_for_file  # noqa: E402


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


# ── an entry that says nothing must not shadow the corpus-wide flag ──
#
# ``flags_for_file`` documents its contract as "filling any unspecified
# value from the global fallback".  For ``fno_automatic`` the global is a
# REAL corpus declaration: MYSTRAN's config carries ``--fno-automatic`` in
# ``pipeline_args``, while its protocol mentions the flag on 0 of its 3347
# entries — so the per-file entry is the one that says nothing, and reading
# it verbatim drops the corpus's own declaration and emits stack storage
# where the accepted tree emits ``static``.  "The command never mentioned
# the flag" and "the command explicitly turned it off" must therefore be
# two different values (``fixed_format`` is already ``bool | None``).


def _entry(**over) -> FileCompileFlags:
    """A parsed per-file entry whose command mentioned neither boolean."""
    base = {'compiler': 'gfortran', 'int_width': 4, 'real_width': 4}
    base.update(over)
    return FileCompileFlags.from_dict(base)


def test_an_entry_that_says_nothing_falls_back_to_the_global_fno_automatic():
    """The minimal reproduction: entry silent, global on ⇒ resolved on."""
    ctx = PassContext.from_config({'saveall': True})
    ctx.file_flags['f001'] = _entry()
    got = flags_for_file(ctx, 'f001')
    assert got.fno_automatic is True, (
        "an entry whose compile line says nothing about -fno-automatic "
        "shadowed the corpus-wide --fno-automatic and dropped it — the "
        f"documented 'fill unspecified from the global fallback' contract "
        f"was not honoured (ctx says {ctx.fno_automatic}, resolved "
        f"{got.fno_automatic})")


def test_an_entry_that_says_nothing_falls_back_to_the_global_finit_local_zero():
    """Same contract, same code path, for -finit-local-zero."""
    ctx = PassContext.from_config({'finit_local_zero': True})
    ctx.file_flags['f001'] = _entry()
    got = flags_for_file(ctx, 'f001')
    assert got.finit_local_zero is True, (
        "an entry whose compile line says nothing about -finit-local-zero "
        f"shadowed the corpus-wide setting (ctx says "
        f"{ctx.finit_local_zero}, resolved {got.finit_local_zero})")


def test_an_unmentioned_flag_is_not_recorded_as_an_explicit_off():
    """``as_dict`` → JSON → ``from_dict`` is the discover→step6 channel, so
    "unspecified" has to survive it.  If it comes back as ``False`` the
    merge downstream cannot tell it from a real ``-fautomatic``."""
    written = json.loads(json.dumps(_entry().as_dict()))
    back = FileCompileFlags.from_dict(written)
    assert back.fno_automatic is None, (
        "the manifest channel turned 'never mentioned' into an explicit "
        f"off ({back.fno_automatic!r}); the fallback can no longer see it")
    assert back.finit_local_zero is None


def test_an_explicit_off_is_honoured_over_the_global(tmp_path):
    """``-fautomatic`` means OFF, and must stay off when the corpus-wide
    declaration is on — the fix must not turn every entry into "unstated"."""
    (tmp_path / 'u.f90').write_text("      PROGRAM P\n      END\n")
    cc = tmp_path / 'cc.json'
    cc.write_text(json.dumps([{
        "directory": str(tmp_path), "file": "u.f90",
        "arguments": ["gfortran", "-c", "-fautomatic", "u.f90", "-o", "u.o"],
    }]))
    entry = parse_compile_commands(cc)[0].flags
    assert entry.fno_automatic is False, (
        "-fautomatic did not record an explicit off; it is indistinguishably "
        "the same as an entry that never mentioned the pair")
    ctx = PassContext.from_config({'saveall': True})
    ctx.file_flags['f001'] = entry
    assert flags_for_file(ctx, 'f001').fno_automatic is False, (
        "an explicit -fautomatic was overridden by the global --fno-automatic")
