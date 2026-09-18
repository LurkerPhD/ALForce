"""LOGICAL 哑元的实参不能是 1 字节的 C++ ``bool``。

### 语料事实（edd 门禁 TEST 5：`stest`/`ctest` + `ssg`/`csg`/`zsg`/`dsg` 等）

`?latms`/`?latmt`（MATGEN）里有 **12 处**这样的调用 —— 注意同一行前两个
LOGICAL 实参都规规矩矩：

```fortran
! TESTING/MATGEN/slatms.f:797
CALL SLAROT( .TRUE., .FALSE., JR+JKU.LT.N, IL, C, S, ... )
```

```cpp
// 生成结果（build_lapack/curr/src_overlay/TESTING/MATGEN/slatms.cpp:404）
F2C_ABI_PROC(slarot)(f2c_arg(f2c_l4(true)), f2c_arg(f2c_l4(false)),
                     f2c_arg(f2c::iadd(jr, jku) < n), &il, ...);
                     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ 裸 C++ bool（1 字节）
```

前两个是 LOGICAL **字面量**，`CppF2CArg._is_logical_literal_expr` 认得，
加宽成了 `f2c_l4`；第三个是**关系表达式**，那个判定不认，于是走了兜底分支
`f2c_arg(expr)` —— 而 `f2c_arg` 对非数组类型返回 `&val`
（`src/runtime/common.h:1033`），把这个 1 字节 `bool` 的地址交了出去。

被调方按 4 字节读（`slarot.cpp:24`）：

```cpp
f2c_l4& lright = *static_cast<f2c_l4*>(_p_lright);
```

高 3 字节是**栈垃圾**，于是 `.FALSE.` 变成 `.TRUE.`。

### 为什么判定的注释是错的

`_is_logical_literal_expr` 的 docstring 写着"任何非字面量操作数都会产出
f2c_logical 结果（经由运行库运算符）或宽度匹配的 C++ bool，所以不需要加宽"。
后半句是错的：`f2c_l4` 只为 **LOGICAL-vs-LOGICAL** 定义了 `==`/`&&`/`||`
（`common.h:135-131`），而 INTEGER 之间的关系比较走 C++ **内建**运算符，
结果是 1 字节 `bool`。

### 后果

`SLAROT` 第 3 个实参 `LRIGHT` 被读成 `.TRUE.`：`NT` 从 2 变 1，只转第 0 对，
另把 `XRIGHT` 当第 1 对 → `A(12,50)` 根本没被旋转、`A(13,50)` 丢了 `-s*X` 项。
被污染的 padding 让 `?gbsvx` 的 `RCOND` 掉到 `SLAMCH('Epsilon')` 之下，
`sgbsvx.f:638` 报 `INFO = N+1`：

```
stest.out:  *** Error code from SGBSVX =   51   （= N+1 = 50+1）
            SGT drivers: 15 out of 2019
            9 out of 28938，全在 N=50 / KL=KU=12 / type 7
            test(5) = 1/EPS = 0.16777E+08
```

type 7 = `SLATB4` 的 "Scaled near underflow" —— 只有这一档才让被污染的
padding 在数值上显形，所以别处同样的破坏看不出来。

### 判据

F2018 15.5.2.4 / 19.4：`.TRUE.`/`.FALSE.` 与关系表达式**都是** LOGICAL；
按 LOGICAL 哑元传参时，实参的存储宽度必须与哑元一致。C++ 恰好用 1 字节
`bool` 表示前者，所以必须在 ABI 边界上物化成 `f2c_l4`。

本文件钉住：
1. 真语料形状：关系表达式作为 LOGICAL 哑元的实参（`?latms` 的 12 处）；
2. 执行语义：用**输出**验证被调方读到的确实是 `.FALSE.`，不是只看形态；
3. 反向红线：LOGICAL 字面量、以及真正的 4 字节 LOGICAL 变量不许被改坏。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 复刻 slatms.f:797 —— 第 3 个实参是关系表达式
_PROBE_RELATIONAL = """\
      SUBROUTINE TRYIT(N, JKU, M)
      IMPLICIT NONE
      INTEGER            N, JKU, M
      INTEGER            JR
      EXTERNAL           PROBE
      M = 0
      DO 10 JR = 0, N - 1
         CALL PROBE( JR + JKU .LT. N, M )
   10 CONTINUE
      END
"""

# 反向红线 A：LOGICAL 字面量（本来就对）
_PROBE_LITERALS = """\
      SUBROUTINE TRYIT2(M)
      IMPLICIT NONE
      INTEGER            M
      EXTERNAL           PROBE
      M = 0
      CALL PROBE( .TRUE., M )
      CALL PROBE( .FALSE., M )
      END
"""

# 反向红线 B：真正的 4 字节 LOGICAL 变量（本来就对）
_PROBE_VARIABLE = """\
      SUBROUTINE TRYIT3(M)
      IMPLICIT NONE
      INTEGER            M
      LOGICAL            LV
      EXTERNAL           PROBE
      M = 0
      LV = .FALSE.
      CALL PROBE( LV, M )
      LV = .TRUE.
      CALL PROBE( LV, M )
      END
"""

# 被调方：按 LOGICAL 哑元读，并把读到的值报出来
_PROBE_CALLEE = """\
      SUBROUTINE PROBE( FLAG, M )
      IMPLICIT NONE
      LOGICAL            FLAG
      INTEGER            M
      IF( FLAG ) THEN
         M = M + 1
      ELSE
         M = M + 10
      END IF
      END
"""

_PROBE_DRIVER = """\
      PROGRAM P
      INTEGER            M
      EXTERNAL           PROBE, TRYIT, TRYIT2, TRYIT3
      M = -1
      CALL TRYIT( 5, 2, M )
      WRITE(*,'(A,I0)') 'RELATIONAL M=', M
      M = -1
      CALL TRYIT2( M )
      WRITE(*,'(A,I0)') 'LITERALS   M=', M
      M = -1
      CALL TRYIT3( M )
      WRITE(*,'(A,I0)') 'VARIABLE   M=', M
      END
"""

# N=5, JKU=2 时 JR+JKU<N 只对 JR=0,1,2 成立 → 3 次 .TRUE. + 2 次 .FALSE.
# M = 3*1 + 2*10 = 23
_WANT_RELATIONAL = 23
# .TRUE. 一次 (+1) .FALSE. 一次 (+10)
_WANT_LITERALS = 11
# LV 先 .FALSE.(+10) 再 .TRUE.(+1)
_WANT_VARIABLE = 11

_FILES = {"tryit.f": _PROBE_RELATIONAL + _PROBE_LITERALS + _PROBE_VARIABLE,
          "probe.f": _PROBE_CALLEE,
          "p.f": _PROBE_DRIVER}


def _golden(tmp_path: Path) -> str:
    if shutil.which("gfortran") is None:
        pytest.skip("needs gfortran")
    for name, text in _FILES.items():
        (tmp_path / name).write_text(text)
    exe = tmp_path / "g"
    r = subprocess.run(
        ["gfortran", *[str(tmp_path / n) for n in _FILES], "-o", str(exe)],
        capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[:2000]
    return subprocess.run([str(exe)], capture_output=True, text=True,
                          timeout=60).stdout


def _run(tmp_path: Path) -> str:
    for name, text in _FILES.items():
        (tmp_path / name).write_text(text)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         *[str(tmp_path / n) for n in _FILES], "--to-step", "transpile",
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
    return subprocess.run([str(exe)], capture_output=True, text=True,
                          timeout=60).stdout


def _check(tmp_path: Path) -> None:
    got = _run(tmp_path)
    want = _golden(tmp_path)
    assert want.strip(), "gfortran 参考自己没有输出（探针坏了）"
    assert got.strip(), "实测没有输出 —— 多半是段错误/异常退出，不是数值不符"
    assert got == want, (
        "LOGICAL 哑元的实参宽度不对：\n"
        f"  期望（gfortran）：\n{want}\n  实测（deepf2c）：\n{got}\n"
        "  常见原因：关系表达式（如 `JR+JKU .LT. N`）在 C++ 里是 1 字节的\n"
        "  `bool`，直接 `&expr` 传给按 4 字节（f2c_l4）读的被调方，高 3 字节\n"
        "  是栈垃圾 → .FALSE. 被读成 .TRUE.。必须先在 ABI 边界加宽成 f2c_l4。")


def test_relational_actual_keeps_its_logical_width(tmp_path):
    """红线：关系表达式作为 LOGICAL 哑元的实参。

    这正是 `slatms.f:797`（以及 MATGEN 里另外 11 处）。
    """
    _check(tmp_path)
    got = _run(tmp_path)
    assert f"RELATIONAL M={_WANT_RELATIONAL}\n" in got, (
        "关系表达式那一项读错了：\n" + got)


def test_logical_literals_and_variables_unchanged(tmp_path):
    """反向红线：LOGICAL 字面量与 LOGICAL 变量本来就对，不许被改坏。"""
    got = _run(tmp_path)
    assert f"LITERALS   M={_WANT_LITERALS}\n" in got, got
    assert f"VARIABLE   M={_WANT_VARIABLE}\n" in got, got


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
