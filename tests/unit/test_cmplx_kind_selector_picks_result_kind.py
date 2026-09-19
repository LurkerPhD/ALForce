"""`CMPLX(x, y, KIND=wp)` 的结果**种类**必须由 KIND 选择子决定。

### 语料事实（`zdmd` / `zdmd_64` 各 3 处失败，门禁统计不到）

`benchmarks/lapack/SRC/zgedmd.f90:1005`：

```fortran
          DO i = 1, K
              RWORK(N+i) = ONE/RWORK(i)
          END DO
          DO j = 1, N
             DO i = 1, K
                 W(i,j) = CMPLX(RWORK(N+i),ZERO,KIND=WP)*W(i,j)
             END DO
          END DO
```

`WP = real64`，所以这是 `COMPLEX(KIND=8)` 的构造 —— 保留 8 字节精度。
`CMPLX` 在 `src/intrinsics.py` 里被**无条件**映射到 `f2c::cmplx_float`，
而它的实参是两个 `f2c_r8`，返回 `f2c_c8`：

```cpp
inline f2c_c8  cmplx_float(f2c_r4 r, f2c_r4 i = 0) { ... }
```

于是 `f2c::cmplx_float(rwork[n+i-1], zero)` 先把两个 double **降为单精度**，
再隐式升回 `f2c_c16` 存进 `W` —— 白丢一半尾数。

### 后果（决定性算术检验，同一侧自洽、不依赖两侧对拍）

`W(i,j) = (V_k/Σ_k)(i,j)`，所以对每个 `(i,j)` 应当有
`W(i,j) × RWORK(i) == 原始 W(i,j)`（同一个 `i` 用同一个 Σ）：

```
参考:  RAW_WR(1,1) = 3.16471016265190863e-01,  Σ1 = 2.04767119840145462e+00
       3.16471016265190863e-01 / 2.04767119840145462e+00 = 1.5455167632003064e-01
       参考 VK(1,1)  = 1.54551676320030640e-01     ← 逐位相同 ✓

我们:  同一个商         = 1.54551676320030664e-01
       我们 VK(1,1)    = 1.54551677874704613e-01   ← 差 1.6e-9 ✗
```

`V_k = RAW_WR / Σ` 是纯除法，两边同值 ⇒ 我们存进 `W` 的值**不是**那个商，
而是它的单精度舍入。1e-8 的相对误差随后被 `ZGEEV` 放大成 Rayleigh 商的
1e-8 偏差，最终 `RES(i)` 与驱动外部算的 `RES1(i)` 差 ~1e-9，
判据 `|RES-RES1|·Σ_K/(ANORM·Σ_1) <= 10·M·N·EPS = 1.11e-13` 变成
`7.33e-12` —— 失败。

`zchkdmd.f90` 的 ZGEDMDQ 残差分支下有 `STOP`，所以 L=1 第一次迭代就整个
停下；`zdmd.out` 里只剩 3 条 FAILED、没有汇总表，DMD 的失败行又不匹配
`lapack_testing.py` 的数值错误正则，于是那一行 `runs` 记 0，
合并汇总表少 6 个检查 —— **门禁的 `benchmark OK` 看不见这个 bug**。

### 判据

F2018 16.9.49：`CMPLX(X, Y, KIND)` 的结果种类由 `KIND` 给出；
省略时才是默认复数种类。KIND 选择子于是**不是**第二个运算数
（同 R42/R43 对 `INT(x, KIND)` 的处理），它决定结果的宽度。

本文件钉住两件**各自独立可失败**的事：
1. `KIND=wp`（关键字形式，语料形状）与位置形式 `CMPLX(x, y, wp)`
   都必须给出双精度复数；
2. 反向红线：省略 KIND 的 `CMPLX(x4, y4)` 仍必须是**单**精度复数 ——
   修成"一律双精度"是过度修正，会改掉大量本来正确的语料。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 语料形状：关键字 KIND 选择子，实参是 REAL(WP)（= 8）
_PROBE_KIND_KEYWORD = """\
      SUBROUTINE TCK(R, S, ZR, ZI)
      IMPLICIT NONE
      INTEGER, PARAMETER :: WP = 8
      REAL(WP) :: R, S, ZR, ZI
      COMPLEX(KIND=WP) :: C
      C = CMPLX(R, S, KIND=WP)
      ZR = DBLE(C)
      ZI = DIMAG(C)
      END
"""

# 同一个选择子的位置形式 —— 与 zgedmd 的写法等价，各自独立可失败
_PROBE_KIND_POSITIONAL = """\
      SUBROUTINE TCP(R, S, ZR, ZI)
      IMPLICIT NONE
      INTEGER, PARAMETER :: WP = 8
      REAL(WP) :: R, S, ZR, ZI
      COMPLEX(KIND=WP) :: C
      C = CMPLX(R, S, WP)
      ZR = DBLE(C)
      ZI = DIMAG(C)
      END
"""

# 单操作数 + KIND —— 同样的规则，但实参表只有 2 个，选择子不在位置 3。
# 语料里没有，但 F2018 16.9.49 允许，且它与语料那条是同一类，不是同类里的
# 另一个实例（"类" = 结果种类由 KIND 决定）。
_PROBE_KIND_KEYWORD_ONE_OPERAND = """\
      SUBROUTINE TCO(R, S, ZR, ZI)
      IMPLICIT NONE
      INTEGER, PARAMETER :: WP = 8
      REAL(WP) :: R, S, ZR, ZI
      COMPLEX(KIND=WP) :: C
      S = R
      C = CMPLX(R, KIND=WP)
      ZR = DBLE(C)
      ZI = DIMAG(C)
      END
"""

# 反向红线 1：DCMPLX 本来就对，不许被带坏
_PROBE_DCMPLX = """\
      SUBROUTINE TCD(R, S, ZR, ZI)
      IMPLICIT NONE
      REAL(8) :: R, S, ZR, ZI
      COMPLEX(8) :: C
      C = DCMPLX(R, S)
      ZR = DBLE(C)
      ZI = DIMAG(C)
      END
"""

# 反向红线 2：**省略** KIND 的 CMPLX 仍是单精度复数。
# 若把 CMPLX 一律改成双精度构造，这里会看到 0.33333333333333331
# 而不是 0.33333334326744080 —— 那是过度修正。
_PROBE_NO_KIND_IS_SINGLE = """\
      SUBROUTINE TCN(R, S, ZR, ZI)
      IMPLICIT NONE
      REAL(4) :: R, S
      REAL(8) :: ZR, ZI
      COMPLEX :: C
      C = CMPLX(R, S)
      ZR = DBLE(REAL(C))
      ZI = DBLE(AIMAG(C))
      END
"""


def _driver(call: str) -> str:
    return """\
      PROGRAM P
      IMPLICIT NONE
      REAL(8) :: R, S, ZR, ZI
      EXTERNAL %s
      R = 1.0D0 / 3.0D0
      S = 2.0D0 / 7.0D0
      CALL %s(R, S, ZR, ZI)
      WRITE(*,'(2ES26.17)') ZR, ZI
      END
""" % (call, call)


_SUB_FILES = {
    "tck.f": _PROBE_KIND_KEYWORD,
    "tcp.f": _PROBE_KIND_POSITIONAL,
    "tco.f": _PROBE_KIND_KEYWORD_ONE_OPERAND,
    "tcd.f": _PROBE_DCMPLX,
    "tcn.f": _PROBE_NO_KIND_IS_SINGLE,
}


def _golden(tmp_path: Path, files: dict) -> str:
    if shutil.which("gfortran") is None:
        pytest.skip("needs gfortran")
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    exe = tmp_path / "g"
    r = subprocess.run(
        ["gfortran", *[str(tmp_path / n) for n in files], "-o", str(exe)],
        capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[:2000]
    return subprocess.run([str(exe)], capture_output=True, text=True,
                          timeout=60).stdout


def _cmp(tmp_path: Path, files: dict, why: str) -> str:
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         *[str(tmp_path / n) for n in files], "--to-step", "transpile",
         "-o", str(out), "--quiet"],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (
        "转译失败：\n" + (r.stdout or "")[-3000:] + (r.stderr or "")[-3000:])

    cc = shutil.which("g++")
    if cc is None or shutil.which("gfortran") is None:
        pytest.skip("needs g++ and gfortran")
    cpps = sorted(out.rglob("*.cpp"))
    exe = tmp_path / "a.out"
    b = subprocess.run(
        [cc, "-std=c++17", "-O1", "-I", str(ROOT / "src"), "-I", str(out),
         *[str(c) for c in cpps], "-o", str(exe), "-lgfortran", "-lstdc++"],
        capture_output=True, text=True, timeout=900)
    assert b.returncode == 0, "生成代码没编过：\n" + b.stderr[:2000]
    got = subprocess.run([str(exe)], capture_output=True, text=True,
                         timeout=60).stdout
    want = _golden(tmp_path, files)
    # 探针崩溃时两边都无输出，空串相等 → 假通过。先断言非空。
    assert want.strip(), (
        f"{why}\n  gfortran 参考自己就没有输出（探针坏了，不是被测代码的问题）")
    assert got.strip(), (
        f"{why}\n  实测（deepf2c）没有输出 —— 多半是段错误/异常退出，"
        "不是数值不符。")
    assert got == want, (
        f"{why}\n  期望（gfortran）：\n{want}\n  实测（deepf2c）：\n{got}\n"
        "  常见原因：`CMPLX(x, y, KIND=wp)` 的结果种类由 KIND 决定。\n"
        "  KIND 被丢弃时回落到 f2c::cmplx_float（返回 f2c_c8 单精度），\n"
        "  两个 double 实参先被降为单精度再升回去 —— 白丢一半尾数。")
    return got


def test_cmplx_keyword_kind_selector_gives_a_double_complex(tmp_path):
    """红线：语料形状 `CMPLX(RWORK(N+i),ZERO,KIND=WP)`，WP=real64。"""
    _cmp(tmp_path, {"tck.f": _PROBE_KIND_KEYWORD,
                    "p.f": _driver("TCK")},
         "`CMPLX(x, y, KIND=wp)` 丢了 KIND，结果是单精度复数")


def test_cmplx_positional_kind_selector_gives_a_double_complex(tmp_path):
    """红线：位置形式 `CMPLX(x, y, wp)` —— 同一条规则，独立可失败。"""
    _cmp(tmp_path, {"tcp.f": _PROBE_KIND_POSITIONAL,
                    "p.f": _driver("TCP")},
         "`CMPLX(x, y, wp)`（位置形式）丢了 KIND，结果是单精度复数")


def test_cmplx_single_operand_with_kind_gives_a_double_complex(tmp_path):
    """同一规则的单操作数形态：`CMPLX(x, KIND=wp)`。

    实参表只有 2 个，选择子不在位置 3 —— 与语料那条各自独立可失败。
    """
    _cmp(tmp_path, {"tco.f": _PROBE_KIND_KEYWORD_ONE_OPERAND,
                    "p.f": _driver("TCO")},
         "`CMPLX(x, KIND=wp)` 丢了 KIND，结果是单精度复数")


def test_dcmplx_still_gives_a_double_complex(tmp_path):
    """反向红线：`DCMPLX` 本来就对，不许被带坏。"""
    _cmp(tmp_path, {"tcd.f": _PROBE_DCMPLX,
                    "p.f": _driver("TCD")},
         "`DCMPLX(x, y)` 被带坏了")


def test_cmplx_without_kind_stays_single_precision(tmp_path):
    """反向红线：**省略** KIND 的 `CMPLX(x4, y4)` 仍是单精度复数。

    把 CMPLX 一律改成双精度构造是过度修正：默认复数种类是 COMPLEX(4)，
    语料里大量 `CMPLX(r4, r4)` 依赖这个宽度。
    """
    _cmp(tmp_path, {"tcn.f": _PROBE_NO_KIND_IS_SINGLE,
                    "p.f": _driver("TCN")},
         "省略 KIND 的 `CMPLX(x4, y4)` 不再是单精度复数了（过度修正）")
