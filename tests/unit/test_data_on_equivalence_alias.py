"""`DATA` 作用在 EQUIVALENCE 别名上时，必须写到别名指向的那块内存。

### 语料事实（edd 门禁 TEST 5：BLAS 的 `DROTM`/`SROTM` 各 278 处失败）

`benchmarks/lapack/BLAS/TESTING/dblat1.f:416-436`：

```fortran
DOUBLE PRECISION DPAR(5,4), DT19X(7,4,16), DT19XA(7,4,4), ...
EQUIVALENCE (DT19X(1,1,1),DT19XA(1,1,1)),(DT19X(1,1,5),DT19XB(1,1,1)),
     A      (DT19X(1,1,9),DT19XC(1,1,1)),(DT19X(1,1,13),DT19XD(1,1,1))
...
DATA DT19XA/ ... /
DATA DT19XB/ ... /
DATA DT19XC/ ... /
DATA DT19XD/ ... /
```

**DATA 只作用在别名上**，主名 `DT19X` 一句 DATA 都没有。生成的 C++ 里
四条别名视图都建好了：

```cpp
auto dt19xa = f2c::arr<f2c_r8, 3>(reinterpret_cast<f2c_r8*>(
        reinterpret_cast<char*>(dt19x.data()) + 0), std::array<int, 3>{7, 4, 4});
```

但**四条 `DATA DT19X*/…/` 一句都没生成** —— 数组全 0。

后果链条：

```
DT19XA/B/C/D 全 0 → DT19X 里 158 个非零值只剩 32 个
  → CHECK2 的期望值 STX 错（实测 54 处与参考不同）
  → STEST 拿 SX 与错的 STX 比 → 278/320 报 FAIL
```

注意：**`SX`（DROTM 的实算输出）与参考逐位一致，差 0 处** ——
`DROTM` 本身是对的，错的是喂给它的测试数据。所以按 DROTM 直接对拍写的
探针会全过（我自己第一版就是这样，白跑一轮）。

### 定位方法

给 `dblat1.f` 打一个打印补丁（在 `CALL DROTM` 与 `CALL STEST` 之间
打出 `SX`/`STX`/`SSIZE`），gfortran 与我们的转译各跑一次对拍：

```
SX 差异 0 处      ← DROTM 算对了
TX 差异 54 处     ← 期望值 STX 错了
SZ 差异 63 处     ← SSIZE 跟着错
```

再把源码四个 DATA 块的 448 个值与生成的初始化器逐元素对拍：
**138 处不一致，源码 158 个非零 → 生成 32 个非零**。

本文件钉住：
1. 真语料形状：别名上的 DATA（二维主名、二维别名、两个别名）；
2. 反向红线：DATA 直接作用于主名（本来就对）不许被带坏；
3. 一维别名（改类不改实例的基线）。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 真语料形状：主名 DT19X 没有 DATA，DATA 全在别名上
_PROBE_ALIAS_DATA = """\
      PROGRAM P
      DOUBLE PRECISION X(2,4), XA(2,2), XB(2,2)
      EQUIVALENCE (X(1,1),XA(1,1)),(X(1,3),XB(1,1))
      DATA XA/1.D0, 2.D0, 3.D0, 4.D0/
      DATA XB/5.D0, 6.D0, 7.D0, 8.D0/
      WRITE(*,'(4F8.1)') X(1,1), X(2,1), X(1,2), X(2,2)
      WRITE(*,'(4F8.1)') X(1,3), X(2,3), X(1,4), X(2,4)
      END
"""

# 三维主名、别名从不同偏移切入 —— 正是 dblat1 的形状
_PROBE_ALIAS_DATA_3D = """\
      PROGRAM P
      DOUBLE PRECISION T(2,2,4), TA(2,2,2), TB(2,2,2)
      EQUIVALENCE (T(1,1,1),TA(1,1,1)),(T(1,1,3),TB(1,1,1))
      DATA TA/1.D0, 2.D0, 3.D0, 4.D0, 5.D0, 6.D0, 7.D0, 8.D0/
      DATA TB/11.D0, 12.D0, 13.D0, 14.D0, 15.D0, 16.D0, 17.D0, 18.D0/
      WRITE(*,'(4F8.1)') T(1,1,1), T(2,1,1), T(1,2,1), T(2,2,1)
      WRITE(*,'(4F8.1)') T(1,1,3), T(2,1,3), T(1,2,3), T(2,2,3)
      END
"""

# 反向红线：DATA 直接作用于主名（dblat1 里 DT10X 就是这种，本来就对）
_PROBE_MAIN_DATA = """\
      PROGRAM P
      DOUBLE PRECISION X(2,4), XA(2,2), XB(2,2)
      EQUIVALENCE (X(1,1),XA(1,1)),(X(1,3),XB(1,1))
      DATA X/1.D0, 2.D0, 3.D0, 4.D0, 5.D0, 6.D0, 7.D0, 8.D0/
      WRITE(*,'(4F8.1)') X(1,1), X(2,1), X(1,2), X(2,2)
      WRITE(*,'(4F8.1)') X(1,3), X(2,3), X(1,4), X(2,4)
      END
"""

# 一维别名
_PROBE_ALIAS_DATA_1D = """\
      PROGRAM P
      DOUBLE PRECISION V(6), VA(3), VB(3)
      EQUIVALENCE (V(1),VA(1)),(V(4),VB(1))
      DATA VA/1.D0, 2.D0, 3.D0/
      DATA VB/4.D0, 5.D0, 6.D0/
      WRITE(*,'(6F8.1)') V
      END
"""


def _golden(tmp_path: Path, src_text: str) -> str:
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

    cc = shutil.which("g++")
    if cc is None or shutil.which("gfortran") is None:
        pytest.skip("needs g++ and gfortran")
    exe = tmp_path / "a.out"
    b = subprocess.run(
        [cc, "-std=c++17", "-O1", "-I", str(ROOT / "src"), "-I", str(out),
         str(hits[0]), "-o", str(exe), "-lgfortran", "-lstdc++"],
        capture_output=True, text=True, timeout=900)
    assert b.returncode == 0, "生成代码没编过：\n" + b.stderr[:2000]
    got = subprocess.run([str(exe)], capture_output=True, text=True,
                         timeout=60).stdout
    want = _golden(tmp_path, src_text)
    assert got == want, (
        f"{why}\n  期望（gfortran）：\n{want}\n  实测（deepf2c）：\n{got}\n"
        "  常见原因：DATA 只作用在 EQUIVALENCE 别名上时整条被丢弃，\n"
        "  别名视图建好了但没有人往里写数据，数组全是 0。")


def test_data_on_equivalence_alias_is_lowered(tmp_path):
    """红线：`DATA XA/…/`（XA 是 EQUIVALENCE 别名）必须真的写进内存。

    这正是 `dblat1.f:433-436` 的 `DT19XA/B/C/D`。
    """
    _cmp(tmp_path, _PROBE_ALIAS_DATA, "别名上的 DATA 被丢弃，数组全是 0")


def test_data_on_equivalence_alias_3d(tmp_path):
    """三维主名、两个别名从不同偏移切入（dblat1 的 DT19X 形状）。

    独立可失败：二维修好了不代表三维的偏移算对。
    """
    _cmp(tmp_path, _PROBE_ALIAS_DATA_3D, "三维 EQUIVALENCE 别名上的 DATA 被丢弃")


def test_data_on_equivalence_alias_1d(tmp_path):
    """一维别名 —— 改类不改实例的基线。"""
    _cmp(tmp_path, _PROBE_ALIAS_DATA_1D, "一维 EQUIVALENCE 别名上的 DATA 被丢弃")


def test_data_on_main_name_still_works(tmp_path):
    """反向红线：DATA 直接作用于主名（`dblat1` 的 `DT10X` 就是这种）不许被带坏。"""
    _cmp(tmp_path, _PROBE_MAIN_DATA, "作用于主名的 DATA 被改坏了")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
