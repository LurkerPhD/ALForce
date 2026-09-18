"""`PROCEDURE(接口名) :: 名` 的哑元必须继承该接口的**返回类型**。

### 语料事实（edd 门禁 TEST 5：`sed` 414 处，`ded`/`zed`/`ced` 等同类）

LAPACK 的 `?gees` / `?gees3` / `?gges` / `?gges3` / `?geesx` / `?ggesx`
家族（20 个文件、20 处声明）用 F2003 写法声明排序回调：

```fortran
! SRC/sgees.f:225-232
      INTERFACE
        LOGICAL FUNCTION SELECT_PROC_TYPE(WR, WI)
          REAL WR, WI
        END FUNCTION SELECT_PROC_TYPE
      END INTERFACE
      PROCEDURE(SELECT_PROC_TYPE) :: SELECT
```

**`LOGICAL` 只写在接口那个函数头上**，`PROCEDURE(...) :: SELECT`
自己不带任何类型 —— 它继承接口的返回类型。

### 原来的两个 bug（叠在一起）

1. `PROCEDURE` 既不在 `_KEYWORD_DISPATCH` 也不在 `_ASSIGNMENT_KEYWORDS`
   → 落到 "Unknown statement, skip"，整条声明被丢掉；
2. `parse_interface` 认不出**带类型前缀**的函数头（它的分支只匹配裸
   `FUNCTION` / `SUBROUTINE`），于是 `InterfaceBlock` 是空的，
   `LOGICAL` 这个返回类型在 AST 里**根本不存在**。

结果 `SELECT` 没有任何类型，`_lower_func_ptr_call`
（`src/lowering/expr_hir.py`）回落到隐式 REAL：

```cpp
if ((*reinterpret_cast<f2c_r4(*)(void*, void*)>(_p_select_))(f2c_arg(wr), f2c_arg(wi)))
```

F77 的隐式规则里 `select` 首字母 `S` 正是 REAL，所以这个回落"看着合理"。

### 后果

LOGICAL 返回值走 **EAX**，按 `f2c_r4`（浮点）调用读的是 **XMM0** ——
读到的是一段残留垃圾，非零就恒为 `.TRUE.`：

```
sgees.f:412  BWORK(I) = SELECT(WR(I), WI(I))
  参考：T T F   →  SDIM=2
  实测：T T T   →  SDIM=3      （SSLECT 两边都返回 F）
  → sdrves 的 test(13)（"0 if sorting successful"）报 ULPINV=1/eps
  → sed 414 处失败（SES 210 + SSX 204）
```

### 判据

F2018 R1512 / 15.5.2.4：`PROCEDURE(接口名) :: 名` 声明的实体是过程，
其**结果类型**由接口中函数的类型前缀给出。没有别的地方写这个类型，
所以它必须被解析、被继承，而不是回落到隐式规则。

### 探针为什么要"有真有假"

探测函数返回 `.TRUE.` 当且仅当实参为负，而循环喂进去的特征值
**有正有负**。于是：

* 正确（LOGICAL 调用）：只有负数命中，M 是中间值；
* 错误（隐式 REAL 调用）：XMM0 垃圾恒定非零 → **恒真**，M 等于全部个数。

两种结果必然不同，不能靠"凑巧一样"蒙混过关。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 真语料形状：返回类型只在 INTERFACE 的函数头上
_PROBE_PROCEDURE_STYLE = """\
      SUBROUTINE TRYIT(N, SELECT, M)
      IMPLICIT NONE
      INTEGER            N, M
      INTERFACE
        LOGICAL FUNCTION PT(WR, WI)
          REAL WR, WI
        END FUNCTION PT
      END INTERFACE
      PROCEDURE(PT) :: SELECT
      REAL               WR, WI
      INTEGER            K
      M = 0
      DO 10 K = 1, N
         WR = REAL( K ) - REAL( N / 2 + 1 )
         WI = 0.0E0
         IF( SELECT( WR, WI ) )
     $      M = M + 1
   10 CONTINUE
      END
"""

# 反向红线：老写法（`LOGICAL` + `EXTERNAL`），本来就对
_PROBE_EXTERNAL_STYLE = """\
      SUBROUTINE TRYIT2(N, SELECT, M)
      IMPLICIT NONE
      INTEGER            N, M
      LOGICAL            SELECT
      EXTERNAL           SELECT
      REAL               WR, WI
      INTEGER            K
      M = 0
      DO 10 K = 1, N
         WR = REAL( K ) - REAL( N / 2 + 1 )
         WI = 0.0E0
         IF( SELECT( WR, WI ) )
     $      M = M + 1
   10 CONTINUE
      END
"""

# 类型前缀带 `*N` 种类后缀 —— 星号分支（曾经写成 TokenKind.NUMBER /
# TokenKind.INTEGER 这两个**不存在**的成员，对无星号的 LOGICAL 不触发，
# 一旦语料出现 LOGICAL*4 就会 AttributeError）
_PROBE_STAR_KIND = """\
      SUBROUTINE TRYIT4(N, SELECT, M)
      IMPLICIT NONE
      INTEGER            N, M
      INTERFACE
        LOGICAL*4 FUNCTION PT(WR, WI)
          REAL WR, WI
        END FUNCTION PT
      END INTERFACE
      PROCEDURE(PT) :: SELECT
      REAL               WR, WI
      INTEGER            K
      M = 0
      DO 10 K = 1, N
         WR = REAL( K ) - REAL( N / 2 + 1 )
         WI = 0.0E0
         IF( SELECT( WR, WI ) ) M = M + 1
   10 CONTINUE
      END
"""

# 无返回类型的接口（SUBROUTINE）——不许因为这条新分支而崩
_PROBE_SUBROUTINE_IFACE = """\
      SUBROUTINE TRYIT3(N, CB)
      IMPLICIT NONE
      INTEGER            N
      INTERFACE
        SUBROUTINE CBPT( X )
          REAL X
        END SUBROUTINE CBPT
      END INTERFACE
      PROCEDURE(CBPT) :: CB
      REAL               X
      X = REAL( N )
      CALL CB( X )
      END
"""

# 为负才 .TRUE. —— 与语料里 SSLECT(SELOPT=0) 同形
_PROBE_SEL = """\
      LOGICAL FUNCTION SEL( WR, WI )
      REAL               WR, WI
      SEL = WR .LT. 0.0E0
      END
"""

# N=5 时 WR = -2,-1,0,1,2 → 只有 2 个负数
_SUB_FILES = {"sel.f": _PROBE_SEL}


def _driver(name: str, want: str) -> str:
    return """\
      PROGRAM P
      INTEGER            N, M
      PARAMETER          ( N = 5 )
      EXTERNAL           %s, SEL
      M = -1
      CALL %s( N, SEL, M )
      IF( M .NE. %s ) THEN
         WRITE(*,'(A,I0)') 'BAD M=', M
      ELSE
         WRITE(*,'(A,I0)') 'OK M=', M
      END IF
      END
""" % (name, name, want)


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
    # A probe that CRASHES prints nothing on BOTH sides, and two empty
    # strings compare equal — a segfault would then read as agreement.
    # This harness has already been fooled that way once (a missing
    # ``EXTERNAL SEL`` in the driver made both binaries die before main).
    assert want.strip(), (
        f"{why}\n  gfortran 参考自己就没有输出（探针坏了，不是被测代码的问题）")
    assert got.strip(), (
        f"{why}\n  实测（deepf2c）没有输出 —— 多半是段错误/异常退出，"
        "不是数值不符。")
    assert got == want, (
        f"{why}\n  期望（gfortran）：\n{want}\n  实测（deepf2c）：\n{got}\n"
        "  常见原因：`PROCEDURE(<接口>) :: SELECT` 的结果类型来自接口里\n"
        "  `LOGICAL FUNCTION <接口>(...)` 的类型前缀。丢了它，SELECT 就没有\n"
        "  任何类型，调用回落到隐式 REAL —— LOGICAL 返回值在 EAX，按浮点读\n"
        "  的是 XMM0，于是拿到垃圾当 .TRUE./.FALSE.。")
    return got


def test_procedure_decl_dummy_keeps_the_interface_result_type(tmp_path):
    """红线：`PROCEDURE(接口) :: SELECT`，类型只在接口函数头上。

    这正是 `sgees.f:232`（以及语料里另外 19 处）。
    """
    files = {"tryit.f": _PROBE_PROCEDURE_STYLE,
             "p.f": _driver("TRYIT", "2"),
             **_SUB_FILES}
    _cmp(tmp_path, files, "`PROCEDURE(PT) :: SELECT` 丢了接口的返回类型")


def test_external_style_dummy_still_works(tmp_path):
    """反向红线：`LOGICAL` + `EXTERNAL`（老写法）不许被带坏。"""
    files = {"tryit.f": _PROBE_EXTERNAL_STYLE,
             "p.f": _driver("TRYIT2", "2"),
             **_SUB_FILES}
    _cmp(tmp_path, files, "带 EXTERNAL 的过程哑元被改坏了")


def test_type_prefix_with_star_kind(tmp_path):
    """类型前缀带 `*N`：`LOGICAL*4 FUNCTION` 也要取出 `LOGICAL`。"""
    files = {"tryit.f": _PROBE_STAR_KIND,
             "p.f": _driver("TRYIT4", "2"),
             **_SUB_FILES}
    _cmp(tmp_path, files, "`LOGICAL*4` 接口前缀没被识别")


def test_subroutine_interface_has_no_result_type(tmp_path):
    """`SUBROUTINE` 接口没有返回类型 —— 新分支不许把它弄崩。"""
    files = {"tryit.f": _PROBE_SUBROUTINE_IFACE,
             "cb.f": """\
      SUBROUTINE CB( X )
      REAL               X
      X = X + 1.0E0
      END
""",
             "p.f": """\
      PROGRAM P
      EXTERNAL           TRYIT3, CB
      CALL TRYIT3( 1, CB )
      WRITE(*,'(A)') 'OK'
      END
"""}
    assert _cmp(tmp_path, files, "`PROCEDURE` 指向 SUBROUTINE 接口时崩了") == "OK\n"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
