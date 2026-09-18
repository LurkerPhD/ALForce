"""区段赋值的右端区段必须**保留它自己的下界** —— 否则整条复制错位。

### 语料事实（edd 门禁 TEST 5：`ddmd` / `ddmd_64` 两个 ctest 失败）

`benchmarks/lapack/TESTING/EIG/dchkdmd.f90:301`：

```fortran
X0(1:M,1:N) = F(1:M,1:N)
Y0(1:M,1:N) = F(1:M,2:N+1)      ← 右端从第 2 列开始
```

生成的 C++ 把右端区段整体换成循环变量，**下界 2 被丢掉**：

```cpp
for (_lv0 = 1; _lv0 <= m; ++_lv0)
    for (_lv1 = 1; _lv1 <= n; ++_lv1)
        y0_(_lv0, _lv1) = f(_lv0, _lv1);   // ← 应为 f(_lv0, _lv1 + 1)
```

两边元素个数都是 N，形状对得上、编译不报错，只是 `Y0` 整体错位一列。
后果链条（实测）：

```
Y0 错位 → DGEDMDQ 的奇异值与 DGEDMD 的对不上
        （第 1 个：3.0804539027407309 vs 2.0379581875304336，差 51%）
        → TMP > M*N*EPS 成立 → 进失败分支
        → 该分支里那句调试用的 `read(*,*)`（源码 dchkdmd.f90:590）
          每次吃掉一行输入 → LLOOP=2 时 EOF
        → 进程以 `Fortran runtime error: End of file` 提前退出
        → ctest 失败
```

注意：这句无变量的 `read(*,*)` 是**源码里就有的**，转译是对的；
输入耗尽只是下游症状，真正的 bug 是这次错位。

### 受控实验

同一份**参考构建**的 `dchkdmd.f90.o`，逐个换库：

```
refLapack_refBlas   DGEDMDQ失败=0
ourLapack_ourBlas   DGEDMDQ失败=0     ← 库不是问题
refLapack_ourBlas   DGEDMDQ失败=0
ourLapack_refBlas   DGEDMDQ失败=0
```

四个组合全部 0 失败 —— 根因在生成的驱动代码，不在库里。

### 根因

`src/lowering/stmt_hir.py` 的 `_make_range_replacer`（1199 行）把区段
`[lo, hi, step]` 整体替换成循环变量：

```python
if isinstance(idx, (list, tuple)) and j == dim_pos:
    new_indices.append(HirVariable(name=lv))
```

循环变量从**左值区段**的下界起跑，右端区段自己的下界于是被吞掉。
已有的 `_rhs_offsets` 补偿只覆盖"右端是裸数组名"（`X(2:4,2:4) = A`）那一种
情形；右端**本身就是区段**（`Y0(1:M,1:N) = F(1:M,2:N+1)`）没有补偿。

本文件钉住三件**各自独立可失败**的事：
1. 真语料形状：右端区段有非 1 下界时必须整体平移（二维，两个方向都试）；
2. 一维最小形状（不含任何维度声明差异，改类不改实例的基线）；
3. 反向红线：下界为 1 的既有正确路径、以及左值有非 1 下界的情形
   不许被带坏。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

_PROBE_1D = """\
      PROGRAM P
      INTEGER I
      REAL G(5), Y(3)
      DO I = 1, 5
         G(I) = 10.0*I
      END DO
      Y = 0.0
      Y(1:3) = G(2:4)
      WRITE(*,'(3F7.1)') Y(1), Y(2), Y(3)
      END
"""

_PROBE_CROSSDIM = """\
      PROGRAM P
      INTEGER I
      REAL F(3,5), Y(3)
      DO J = 1, 5
         DO I = 1, 3
            F(I,J) = 10.0*J + I
         END DO
      END DO
      Y = 0.0
      Y(1:3) = F(1:3,2)
      WRITE(*,'(3F7.1)') Y(1), Y(2), Y(3)
      END
"""

_PROBE_2D = """\
      PROGRAM P
      INTEGER I, J
      REAL F(3,5), Y(3,3)
      DO J = 1, 5
         DO I = 1, 3
            F(I,J) = 10.0*J + I
         END DO
      END DO
      Y = 0.0
      Y(1:3,1:3) = F(1:3,2:4)
      WRITE(*,'(3F7.1)') Y(1,1), Y(1,2), Y(1,3)
      END
"""

_PROBE_ROWSHIFT = """\
      PROGRAM P
      INTEGER I, J
      REAL F(5,3), Y(3,3)
      DO J = 1, 3
         DO I = 1, 5
            F(I,J) = 10.0*J + I
         END DO
      END DO
      Y = 0.0
      Y(1:3,1:3) = F(2:4,1:3)
      WRITE(*,'(3F7.1)') Y(1,1), Y(1,2), Y(1,3)
      END
"""

_PROBE_REDLINE = """\
      PROGRAM P
      INTEGER I
      REAL F(3,5), Y(3,3), Z(3)
      DO J = 1, 5
         DO I = 1, 3
            F(I,J) = 10.0*J + I
         END DO
      END DO
      Y = 0.0
      Y(1:3,1:3) = F(1:3,1:3)
      Z = 0.0
      Z(1:3) = F(1:3,2)
      WRITE(*,'(3F7.1)') Y(1,1), Y(1,2), Y(1,3)
      WRITE(*,'(3F7.1)') Z(1), Z(2), Z(3)
      END
"""


def _run(tmp_path: Path, src_text: str) -> str:
    src = tmp_path / "probe.f"
    src.write_text(src_text)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "--to-step", "transpile", "-o", str(out), "--quiet"],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (
        "转译失败：\n" + (r.stdout or "")[-3000:] + (r.stderr or "")[-3000:])
    hits = list(out.rglob("probe.cpp"))
    assert len(hits) == 1, f"期望恰好一个 probe.cpp，实测 {hits}"
    return hits[0].read_text()


def _golden(tmp_path: Path, src_text: str) -> str:
    """gfortran 直接跑同一份源码，作为唯一权威的期望输出。"""
    if shutil.which("gfortran") is None:
        pytest.skip("needs gfortran")
    src = tmp_path / "g.f"
    src.write_text(src_text)
    exe = tmp_path / "g"
    r = subprocess.run(["gfortran", str(src), "-o", str(exe)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[:2000]
    return subprocess.run([str(exe)], capture_output=True, text=True,
                          timeout=60).stdout


def _cmp(tmp_path: Path, src_text: str, why: str) -> None:
    """把生成代码与 gfortran 的输出都取出来比对。"""
    _run(tmp_path, src_text)          # 转译；顺带断言转译本身不报错
    exe = tmp_path / "a.out"
    cc = shutil.which("g++")
    if cc is None or shutil.which("gfortran") is None:
        pytest.skip("needs g++ and gfortran")
    r = subprocess.run(
        [cc, "-std=c++17", "-O1",
         "-I", str(ROOT / "src"),
         "-I", str(tmp_path / "out"),
         str(tmp_path / "out" / "probe.cpp"), "-o", str(exe),
         "-lgfortran", "-lstdc++"],
        capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, "生成代码没编过：\n" + r.stderr[:2000]
    got = subprocess.run([str(exe)], capture_output=True, text=True,
                         timeout=60).stdout
    want = _golden(tmp_path, src_text)
    assert got == want, (
        f"{why}\n  期望（gfortran）：\n{want}\n  实测（deepf2c）：\n{got}\n"
        "  常见原因：右端区段的下界被丢掉，整条复制错位。\n"
        "  看生成的循环体：应当是 f(_lv0, _lv1 + 1)，不是 f(_lv0, _lv1)。")


def test_2d_section_rhs_keeps_its_column_offset(tmp_path):
    """真语料形状：`Y(1:3,1:3) = F(1:3,2:4)`，右端列偏移 1。

    这正是 `dchkdmd.f90:301` 的 `Y0(1:M,1:N) = F(1:M,2:N+1)`。
    """
    _cmp(tmp_path, _PROBE_2D, "二维区段赋值丢掉了右端的列偏移")


def test_1d_same_dim_section_rhs_keeps_its_offset(tmp_path):
    """一维、同一个维度：`Y(1:3) = G(2:4)`，右端下界 2。

    **这条本来就是绿的** —— 一维区段赋值走的是 slice 代理（R79 修过，那套
    代理自带边界），不经过本 bug 所在的 rank>=2 循环发射器。留作回归哨兵：
    修 rank>=2 时若把一维路径也改坏，这里会红。
    """
    _cmp(tmp_path, _PROBE_1D, "一维同维区段赋值丢掉了右端的下界偏移")


def test_cross_dim_section_rhs_is_untouched(tmp_path):
    """反向红线：维度对不上的情形（`Y(1:3) = F(1:3,2)`）本来就对，不许被带坏。

    左值只对第 1 维取区段，右值是"第 1 维全取、第 2 维固定下标"，走的是
    `_make_cross_dim_replacer`。
    """
    _cmp(tmp_path, _PROBE_CROSSDIM, "cross-dim 的区段复制被改坏了")


def test_2d_section_rhs_keeps_its_row_offset(tmp_path):
    """行方向独立可失败：`Y(1:3,1:3) = F(2:4,1:3)`，右端行偏移 1。

    只修列方向会漏掉这一条 —— 两个维度必须各自独立正确。
    """
    _cmp(tmp_path, _PROBE_ROWSHIFT, "二维区段赋值丢掉了右端的行偏移")


def test_zero_offset_sections_are_untouched(tmp_path):
    """反向红线：下界为 1 的区段（`F(1:3,1:3)`、`F(1:3,2)`）不许被带坏。

    修法很容易把"偏移 0"也写成 `_lv + 0` 或算错符号。
    """
    _cmp(tmp_path, _PROBE_REDLINE, "零偏移的区段复制被改坏了")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
