"""带标号的嵌套 DO 必须在 `140 END DO` 处真正闭合。

### 语料事实（edd 门禁 TEST 5：8 个 `svd` driver 各 1260 处失败 = 全部失败的 70%）

`benchmarks/lapack/TESTING/EIG/ddrvbd.f` 里有两个**结构完全相同、
只差标号**的嵌套循环。无标号那处转译正确：

```fortran
! 878-882（DGESVJ 之后）—— 正确
DO J=1,N
   DO I=1,N
      VTSAV(J,I) = A(I,J)
   END DO
END DO
IF( IINFO.NE.0 ) THEN ...        ← 在循环外
```

带标号那处转译错误：

```fortran
! 937-941（DGEJSV 之后）—— 错误
DO 140 J=1,N
   DO 130 I=1,N
      VTSAV(J,I) = A(I,J)
130   END DO
140 END DO
IF( IINFO.NE.0 ) THEN ...        ← 被吞进 DO 130 的循环体
```

生成的 C++ 里，正确版有两层闭合花括号：

```cpp
for (j = 1; j <= n; ++j) {
    for (i = 1; i <= n; ++i) {
        vtsav[...] = a[...];
    }        // ← 内层闭合
}            // ← 外层闭合
if (iinfo != 0) { ... }
```

错误版**只有一层**，后续语句缩进加了一级：

```cpp
for (j = 1; j <= n; ++j) {
    for (i = 1; i <= n; ++i) {
        vtsav[...] = a[...];
        if (iinfo != 0) { ... }        // ← 每次迭代都执行
        CALL DBDT01(... result(19));   // ← 每次迭代都覆盖 result
        ...
    }        // ← 只闭了内层，外层被更后面的花括号勉强配平
}
```

后果：`RESULT(19)`/`RESULT(21)` 被反复覆盖，最终只反映**最后一次**迭代
（`i=n`）。`DORT01('Rows', ...)` 在 `VTSAV` 只被填了一行时就退出，于是
`test(21) = Infinity`；`DBDT01` 的残差 `0.1501E+15`。四种精度同形，所以
`ssvd/dsvd/csvd/zsvd` × `_64` 八个 driver 全中招。

### 定位方法

驱动级受控实验（同一份**参考构建**的 `ddrvbd.f.o` + `dchkee.F.o`，逐个换库）：

```
refLapack_refBlas   失败合计=0
ourLapack_ourBlas   失败合计=0
refLapack_ourBlas   失败合计=0
ourLapack_refBlas   失败合计=0
```

四个组合全过 → 根因在**生成的 `ddrvbd.cpp`**，不在库里。
再用两个完整二进制跑同一份 `svd.in` 对拍：参考 0 个失败汇总、
我们 5 个，差异正是上面这段。

本文件钉住：
1. 真语料形状：标号嵌套 DO 之后的语句必须在循环外（两种写法都测）；
2. 反向红线：无标号的既有正确路径不许被带坏；
3. 执行语义：用输出验证，不只是看花括号 —— 「语句在循环里」和
   「语句在循环外」对 `b(j,i)` 之外的效果完全不同。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 每次迭代都覆盖 ACC，所以只有循环外执行才会得到正确结果
_PROBE_LABELED = """\
      PROGRAM P
      REAL A(3,3), B(3,3)
      INTEGER I, J
      REAL ACC
      A = 1.0
      B = 0.0
      ACC = 0.0
      DO 140 J=1,3
         DO 130 I=1,3
            B(J,I) = A(I,J)
  130    END DO
  140 END DO
      ACC = ACC + 1.0
      WRITE(*,'(A,F6.1,3F6.1)') 'AFTER ', ACC, B(1,1), B(2,2), B(3,3)
      END
"""

_PROBE_UNLABELED = """\
      PROGRAM P
      REAL A(3,3), B(3,3)
      INTEGER I, J
      REAL ACC
      A = 1.0
      B = 0.0
      ACC = 0.0
      DO J=1,3
         DO I=1,3
            B(J,I) = A(I,J)
         END DO
      END DO
      ACC = ACC + 1.0
      WRITE(*,'(A,F6.1,3F6.1)') 'AFTER ', ACC, B(1,1), B(2,2), B(3,3)
      END
"""

# 两层标号之外还有一层标号：三层的闭合也必须逐层对上
_PROBE_THREE_DEEP = """\
      PROGRAM P
      REAL A(3,3,2), B(3,3,2)
      INTEGER I, J, K
      REAL ACC
      A = 1.0
      B = 0.0
      ACC = 0.0
      DO 200 K=1,2
         DO 190 J=1,3
            DO 180 I=1,3
               B(I,J,K) = A(I,J,K)
  180       END DO
  190    END DO
  200 END DO
      ACC = ACC + 1.0
      WRITE(*,9100) ACC, B(1,1,1), B(2,2,2), B(3,3,2)
 9100 FORMAT(' AFTER ',F6.1,3F6.1)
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
    cpp = hits[0]

    cc = shutil.which("g++")
    if cc is None or shutil.which("gfortran") is None:
        pytest.skip("needs g++ and gfortran")
    exe = tmp_path / "a.out"
    b = subprocess.run(
        [cc, "-std=c++17", "-O1", "-I", str(ROOT / "src"), "-I", str(out),
         str(cpp), "-o", str(exe), "-lgfortran", "-lstdc++"],
        capture_output=True, text=True, timeout=900)
    assert b.returncode == 0, "生成代码没编过：\n" + b.stderr[:2000]
    got = subprocess.run([str(exe)], capture_output=True, text=True,
                         timeout=60).stdout
    want = _golden(tmp_path, src_text)
    assert got == want, (
        f"{why}\n  期望（gfortran）：\n{want}\n  实测（deepf2c）：\n{got}\n"
        "  常见原因：带标号的嵌套 DO 少闭合了一层，后续语句被吞进内层循环体。\n"
        "  看生成代码：`140 END DO` 处应当有**两个**连续的闭合花括号。")


def test_labeled_nested_do_closes_both_levels(tmp_path):
    """红线：`DO 140` / `DO 130` / `130 END DO` / `140 END DO` 之后必须出循环。

    `ACC` 只在循环外自增一次；若 `ACC = ACC + 1.0` 被吞进循环体，
    跑出来是 9.0 而不是 1.0。这正是 `ddrvbd.f` 的 DGEJSV 段。
    """
    _cmp(tmp_path, _PROBE_LABELED, "带标号的嵌套 DO 没有闭合外层")


def test_unlabeled_nested_do_still_closes(tmp_path):
    """反向红线：无标号的写法**本来就对**，不许被带坏。

    `ddrvbd.f:878-882`（DGESVJ 段）用的就是这种写法。
    """
    _cmp(tmp_path, _PROBE_UNLABELED, "无标号的嵌套 DO 被改坏了")


def test_three_deep_labeled_do_closes(tmp_path):
    """三层标号嵌套：闭合必须逐层对上，不能只修两层。

    `130 END DO` / `140 END DO` 那种两级闭合若写成"跳过一层"，
    三层就会少闭一层 —— 这一条独立可失败。
    """
    _cmp(tmp_path, _PROBE_THREE_DEEP, "带标号的三层嵌套 DO 没有逐层闭合")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
