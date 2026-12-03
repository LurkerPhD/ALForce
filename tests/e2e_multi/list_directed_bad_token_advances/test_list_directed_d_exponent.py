"""反向红线：非法 token 必须被消费 —— 这是防挂起的真正性质。

语料事实：`TESTING/EIG/dbal.in` 里的矩阵是 Fortran 的 `D` 指数
（`0.1000D+01`），而 `dchkbl.f` 的驱动循环靠**读到 0** 退出。列表读取分支
若用 C 的 `%lf`，读到 `0.1000D+01` 会停在 `D`，且 `fscanf` 转换失败时
**一个字符都不消费** —— 流永久卡在同一个 `D` 上，循环死转（实测 `dgebal_`
被调 141495 次，而参考 0.00 秒跑完）。

修好 `D` 指数只解决了语料当下的输入。挂起的机制是"转换失败且不消费字符"：
任何 `READ` 直到哨兵 的循环都会因此空转。所以这里断言的是**流一定会前进**：
两个 `READ(5,*)` 分别对着一个坏 token 和一个 `0`，第二次必须读到 `0`。

**迁移(2026-10-11)**: 「读到 0 的循环必须终止」那条已迁
``tests/e2e_single/list_directed_d_exponent_loop.f``（把 `dbal.in` 的两个算例
写进临时文件再列表读回，与 gfortran 逐字对拍；认不出 `D` 时挂起即 TIMEOUT）。
**这一条留在这里，且只能是 unit**：它是 alforce **特有的宽容**行为 —— gfortran
对「把 `XYZ` 列表读进 INTEGER」是**运行时错误并中止**（实测 `Bad integer for
item 1 in list input` + `Error termination`），所以没有能被对拍的 golden，
e2e 的 stdout 比较必然 DIFF。判据只有"生成码不挂起且流前进"，那是 unit 的面。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

# 坏 token 必须被消费掉，否则任何"读直到哨兵"的循环都会空转。
ADVANCE_PROG = """\
      PROGRAM LDADV
      IMPLICIT NONE
      INTEGER N
      N = 99
      READ(5,*) N
      IF (N.EQ.0) PRINT '(A)', 'ZERO1'
      N = 99
      READ(5,*) N
      IF (N.EQ.0) PRINT '(A)', 'ZERO2'
      PRINT '(A,I0)', 'N=', N
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _build_generated(src_text: str, tmp: Path, tag: str):
    """Transpile *src_text* and build it; returns the executable path."""
    f = tmp / f"{tag}.f"
    f.write_text(src_text)
    out = tmp / f"out_{tag}"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, (f"no .cpp emitted for {tag}:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    exe = tmp / f"gen_{tag}"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, (
        f"generated C++ for {tag} did not compile:\n{r.stderr[:2000]}")
    return exe


def _run_with(exe: Path, stdin_text: str, tmp: Path, timeout=20):
    """Run *exe* on *stdin_text*; a hang fails loudly instead of hanging."""
    inp = tmp / f"{exe.name}.in"
    inp.write_text(stdin_text)
    try:
        with open(inp) as fh:
            return subprocess.run([str(exe)], stdin=fh, capture_output=True,
                                  text=True, timeout=timeout,
                                  cwd=str(exe.parent))
    except subprocess.TimeoutExpired:
        pytest.fail(
            f"`{exe.name}` 没有终止（{timeout}s 超时）—— 这正是挂起的形状：\n"
            "列表读取没认出 Fortran 的 `D` 指数，`fscanf` 转换失败又不消费字符，\n"
            "于是流永久卡在同一个 token 上。\n"
            f"输入：\n{stdin_text[:600]}")


def test_a_failed_conversion_still_advances_the_stream(tmp_path):
    """反向红线：**非法 token 必须被消费** —— 这是防挂起的真正性质。

    修好 D 指数只解决了语料当下的输入。挂起的机制是"转换失败且不消费
    字符"：任何 `READ` 直到哨兵 的循环都会因此空转。所以这里断言的是
    **流一定会前进**：两个 `READ(5,*)` 分别对着一个坏 token 和一个 `0`，
    第二次必须读到 `0`（说明第一个坏 token 被吃掉了），而不是永远卡在
    第一个 token 上、把 `0` 也读成非零。

    **注意这条用的是外部单元**（`fp != nullptr`）。内部文件走的是另一条
    路径（`fmemopen`），那里"坏 token 恰好是记录最后一个"时曾经被判成功
    —— 那个内部读的形态见 `tests/e2e_single/internal_read_bad_token_is_an_error.f`。
    """
    gen = _build_generated(ADVANCE_PROG, tmp_path, "ldadv")
    out = _run_with(gen, "XYZ\n0\n", tmp_path, timeout=20)
    assert out.returncode == 0, out.stderr[:600]
    assert "ZERO2" in out.stdout, (
        "坏 token 没被消费：第二次 READ 仍停在同一个 token 上，流没有前进\n"
        "（这正是 `fscanf` 失败时不消费字符导致挂起的机制）：\n" + out.stdout)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
