"""列表读取必须认得 Fortran 的 `D` 指数 —— 否则输入流会被卡死。

语料事实（eddN 首次构建成功后的 benchmark，`dbal`/`dbak`/`dgbal`/`dgbak`
四个 `xeigtstd` 测试挂起，1800s 打包超时）：

`TESTING/EIG/dchkbl.f:104-154` 的读取循环是

```fortran
   10 CONTINUE
      READ( NIN, FMT = * )N
      IF( N.EQ.0 ) GO TO 70
      ...
      GO TO 10
   70 CONTINUE
```

靠**读到 0** 退出。实测（gdb 断在 `dgebal_`）：

```
DGEBAL called: N=5      ← 141,495 次，N 恒为 5
```

而同一份 `dbal.in`，参考（gfortran 纯 Fortran）构建 **0.00 秒**跑完 13 个算例。

**根因**：`dbal.in` 里是 Fortran 的 D 指数

```
  0.1000D+01  0.0000D+00  0.0000D+00 ...
```

而列表读取分支用的是 C 的

```cpp
n = fscanf(fp, "%lf", &val);
```

`%lf` **不认 `D`**：读到 `0.1000` 就停在 `D`，并把它留在流里。下一次读取从
`D+01` 开始，转换失败 —— 而 `fscanf` 转换失败时**一个字符都不消费**，于是流
永久卡在同一个 `D` 上：`N` 一直是上一次的 5，`IF (N.EQ.0)` 永不成立，死循环。

参考构建不会这样：Fortran 的 list-directed READ 本来就认 `D`。

仓库里**已有**正确的 Fortran 数值解析 —— 但只在**格式化**路径
（`io.h` 的 `has_exponent`/`D`→`E` 规范化 + `strtod`）；列表路径没有。

本文件断言（每条都与 gfortran 逐例对照）：
1. `D`/`d` 指数可解析，且值正确；
2. 无指数字母的 `2.5+1` 形式可解析（同一条 Fortran 规则）；
3. `E` 指数与普通小数**不受影响**（反向红线）；
4. 真实循环形状：`READ N; IF (N.EQ.0) GOTO 70; READ 矩阵; GOTO 10`
   必须**终止**（这正是挂起的形状）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 语料里的原始拼写（`dbal.in` 第一个算例）与其它 Fortran 合法形式。
# 期望值由一个**只做 I/O** 的 gfortran 程序给出，不写死常量。
FORMS = [
    "0.1000D+01",     # the exact corpus spelling
    "0.2000D+01",
    "-0.1000D+01",
    "1.5D-3",
    "2.5d+1",         # lowercase d
    "2.5+1",          # exponent letter omitted (F2018 13.7.2.3.2)
    "0.3000D+00",
    "1.0E+0",         # E must keep working
    "3.5",            # plain
    "-0.0D+00",
    "1.0000D-308",    # subnormal-ish magnitude
]

PROG = """\
      PROGRAM LDEXP
      IMPLICIT NONE
      INTEGER I
      DOUBLE PRECISION V(11), S
      DO 10 I = 1, 11
         READ(5,*) V(I)
   10 CONTINUE
      S = 0.0D0
      DO 20 I = 1, 11
         S = S + V(I)
   20 CONTINUE
      PRINT '(A,11(1X,I0))', 'X', (INT(V(I)*1000.0D0), I = 1, 11)
      PRINT '(A,3(1X,I0))', 'S', INT(S*1000.0D0),
     $      INT((V(1)+V(2)-V(3))*1000.0D0), INT((V(5)+V(6))*1000.0D0)
      END
"""

# 循环形状取自 dchkbl.f：读到 0 退出。挂起时这份输入永不终止。
# 单元用显式 5，与语料一致（dchkbl.f 用 NIN，dchkee.f 里 NIN = 5）。
LOOP_PROG = """\
      PROGRAM LDLOOP
      IMPLICIT NONE
      INTEGER N, I, J, K
      DOUBLE PRECISION A(8,8), T
      K = 0
   10 CONTINUE
      READ(5,*) N
      IF (N.EQ.0) GOTO 70
      DO 20 I = 1, N
         READ(5,*) (A(I,J), J = 1, N)
   20 CONTINUE
      K = K + 1
      T = A(1,1) + A(N,N)
      PRINT '(A,1X,I0,1X,I0,1X,I0)', 'EX', K, N, INT(A(1,1)*10.0D0)
      GOTO 10
   70 CONTINUE
      PRINT '(A,1X,I0)', 'DONE', K
      END
"""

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

# 一条记录一个值：写三条记录，再逐条读回（list-directed WRITE 每条记录
# 会 padding 到固定宽度，所以第一条读完时流停在该记录的空白处）。
RECORD_PROG = """\
      PROGRAM LDREC
      IMPLICIT NONE
      INTEGER R1, R2, R3
      OPEN(UNIT=10, STATUS='replace', FILE='ldrec_tmp.txt')
      WRITE(10,*) 304
      WRITE(10,*) 305
      WRITE(10,*) 306
      CLOSE(10)
      OPEN(UNIT=10, STATUS='old', FILE='ldrec_tmp.txt')
      READ(10,*) R1
      READ(10,*) R2
      READ(10,*) R3
      CLOSE(10)
      PRINT '(A,3(1X,I0))', 'R', R1, R2, R3
      END
"""

# 内部文件的 list-directed 读 + err=：记录末尾放一个坏 token（见测试说明）。
INTERNAL_ERR_PROG = """\
      PROGRAM LDINERR
      IMPLICIT NONE
      CHARACTER*5 STR
      REAL V1, V2
      STR = '20. *'
      V1 = -1.0
      V2 = -2.0
      READ(STR, *, ERR=10) V1, V2
      PRINT '(A)', 'OK'
      GOTO 20
   10 PRINT '(A)', 'ERR'
   20 CONTINUE
      END
"""

# dbal.in 的头两行 + 第一个算例（D 指数原文）+ 终止的 0。
LOOP_INPUT = """\
  5
  0.1000D+01  0.0000D+00  0.0000D+00  0.0000D+00  0.0000D+00
  0.0000D+00  0.2000D+01  0.0000D+00  0.0000D+00  0.0000D+00
  0.0000D+00  0.0000D+00  0.3000D+01  0.0000D+00  0.0000D+00
  0.0000D+00  0.0000D+00  0.0000D+00  0.4000D+01  0.0000D+00
  0.0000D+00  0.0000D+00  0.0000D+00  0.0000D+00  0.5000D+01
  4
  0.0000D+00  0.2000D+01  0.1000D+00  0.0000D+00
  0.2000D+01  0.0000D+00  0.0000D+00  0.1000D+00
  0.1000D+03  0.0000D+00  0.0000D+00  0.2000D+01
  0.0000D+00  0.1000D+03  0.2000D+01  0.0000D+00
  0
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
    """Run *exe* on *stdin_text*; a hang fails loudly instead of hanging.

    Runs in *exe*'s own directory: the generated programs open scratch files
    by relative name (`ldrec_tmp.txt`), which must not land in the repo.
    """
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
            "于是流永久卡在同一个 `D` 上，读 N 的循环再也等不到 0。\n"
            f"输入：\n{stdin_text[:600]}")


@pytest.mark.skipif(subprocess.run(["which", "gfortran"],
                                   capture_output=True).returncode != 0,
                    reason="needs gfortran")
def test_list_directed_d_exponent_matches_gfortran(tmp_path):
    """`D`/`d` 指数、省略指数字母的形式都要与 gfortran 逐例一致。"""
    f = tmp_path / "ldexp.f"
    f.write_text(PROG)
    ref = tmp_path / "ref_ldexp"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1500]}"

    gen = _build_generated(PROG, tmp_path, "ldexp")
    stdin_text = "\n".join(FORMS) + "\n"

    want = _run_with(ref, stdin_text, tmp_path)
    got = _run_with(gen, stdin_text, tmp_path)
    assert want.returncode == 0, want.stderr[:600]
    assert got.returncode == 0, got.stderr[:600]
    assert got.stdout == want.stdout, (
        "列表读取的 D 指数与 gfortran 不一致：\n"
        f"  forms    {FORMS}\n"
        f"  gfortran {want.stdout!r}\n"
        f"  generated {got.stdout!r}")


@pytest.mark.skipif(subprocess.run(["which", "gfortran"],
                                   capture_output=True).returncode != 0,
                    reason="needs gfortran")
def test_a_read_until_zero_loop_terminates(tmp_path):
    """`READ N; IF (N.EQ.0) GOTO 70` 必须终止 —— 挂起就是这个形状。

    `dchkbl.f`/`dchkba.f`/`dchkee.f` 的驱动循环都靠读到 0 退出；`dbal.in`
    里的矩阵是 D 指数，认不出就永远读不到 0。
    """
    f = tmp_path / "ldloop.f"
    f.write_text(LOOP_PROG)
    ref = tmp_path / "ref_ldloop"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1500]}"

    gen = _build_generated(LOOP_PROG, tmp_path, "ldloop")

    want = _run_with(ref, LOOP_INPUT, tmp_path)
    got = _run_with(gen, LOOP_INPUT, tmp_path)
    assert want.returncode == 0, want.stderr[:600]
    assert got.returncode == 0, got.stderr[:600]
    assert "DONE 2" in want.stdout, (
        f"夹具自身不对（gfortran 应说 DONE 2）：\n{want.stdout!r}")
    assert got.stdout == want.stdout, (
        "读到 0 的循环结果与 gfortran 不一致：\n"
        f"  gfortran {want.stdout!r}\n"
        f"  generated {got.stdout!r}")


@pytest.mark.skipif(subprocess.run(["which", "gfortran"],
                                   capture_output=True).returncode != 0,
                    reason="needs gfortran")
def test_a_failed_conversion_still_advances_the_stream(tmp_path):
    """反向红线：**非法 token 必须被消费** —— 这是防挂起的真正性质。

    修好 D 指数只解决了语料当下的输入。挂起的机制是"转换失败且不消费
    字符"：任何 `READ` 直到哨兵 的循环都会因此空转。所以这里断言的是
    **流一定会前进**：两个 `READ(5,*)` 分别对着一个坏 token 和一个 `0`，
    第二次必须读到 `0`（说明第一个坏 token 被吃掉了），而不是永远卡在
    第一个 token 上、把 `0` 也读成非零。

    **注意这条用的是外部单元**（`fp != nullptr`）。内部文件走的是另一条
    路径（`fmemopen`），那里"坏 token 恰好是记录最后一个"时曾经被判成功
    —— 见下条。
    """
    gen = _build_generated(ADVANCE_PROG, tmp_path, "ldadv")
    out = _run_with(gen, "XYZ\n0\n", tmp_path, timeout=20)
    assert out.returncode == 0, out.stderr[:600]
    assert "ZERO2" in out.stdout, (
        "坏 token 没被消费：第二次 READ 仍停在同一个 token 上，流没有前进\n"
        "（这正是 `fscanf` 失败时不消费字符导致挂起的机制）：\n" + out.stdout)


def test_successive_reads_cross_record_boundaries(tmp_path):
    """反向红线：**一条记录一个值**的读法必须依次得到各记录的值。

    `READ(10,*) r1` / `READ(10,*) r2` / `READ(10,*) r3` 是 LAPACK 测试与
    用户代码里最常见的读法：每个 READ 是一条记录。第一条读完时流停在
    **该记录末尾的空白**（写出侧每条记录都 padding 到固定宽度），所以
    下一条 READ 必须**跨过换行**去下一条记录取值 —— 停在新行上会把 `"\\n"`
    当成下一个 token、解析失败。

    语料事实：`tests/e2e_single/open_replace.f`（门禁 TEST 1 的另一个 DIFF）。
    旧实现用 `fscanf("%lf")`，它本来就会跳过换行；换成"先取 token 再解析"
    之后必须显式保留这个行为。
    """
    gen = _build_generated(RECORD_PROG, tmp_path, "ldrec")
    out = _run_with(gen, "", tmp_path, timeout=20)
    assert out.returncode == 0, out.stderr[:600]
    got = out.stdout.split()
    # `PRINT '(A,3(1X,I0))', 'R', r1, r2, r3` → "R 304 305 306"
    assert got[1:] == ["304", "305", "306"], (
        "逐条记录的 READ 没有跨过换行：\n"
        "  期望 304 305 306（写出去的就是这三个）\n"
        f"  实得 {out.stdout!r}")


def test_a_bad_token_at_the_end_of_the_record_is_still_an_error(tmp_path):
    """`err=` 分支：**记录末尾**的坏 token 也必须算错误。

    这是上面那条**够不到**的一条代码路径（外部单元 vs 内部文件），也是
    我第一版修复漏掉、被门禁抓出来的：

    `read(str, *, err=10) val1, val2`，`str = '20. *'`。第二个字段是 `*`，
    不是数字 —— 期望走 `err=`。第一版把"取一个 token 再解析"接上去之后，
    读 `*` 会**一路消费到缓冲区末尾**，于是 `feof()` 为真；而列表分支的
    守卫是

    ```cpp
    else if (n == 0 && !feof(fp)) read_error = true;
    ```

    `!feof` 把它挡掉了 → 判定成功 → 打了 FAILURE 分支。旧的 `fscanf` 失败
    时**不消费**字符，所以从来到不了 EOF，这个前提被我的改动破坏了。

    语料事实：`tests/e2e_single/read_err.f`（门禁 TEST 1 的 3 个 DIFF 之一）。
    """
    gen = _build_generated(INTERNAL_ERR_PROG, tmp_path, "ldinterr")
    out = _run_with(gen, "20. *\n", tmp_path, timeout=20)
    assert out.returncode == 0, out.stderr[:600]
    assert "ERR" in out.stdout, (
        "记录末尾的坏 token 必须走 `err=` 分支（旧的 `!feof` 守卫会把它\n"
        "误判为成功，因为 token 读取把流带到了 EOF）：\n" + out.stdout)
    assert "OK" not in out.stdout, out.stdout


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
