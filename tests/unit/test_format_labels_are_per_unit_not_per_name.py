"""同名程序单元里的 FORMAT 标签必须各归各的单元，不能跨文件串。

### 构造（内联最小复现，不是语料摘抄）

本文件自带一个最小复现：两个文件各定义一个**同名** `SCHK1`，各用**同一个**
语句标签 `9999`，但 A 描述符宽度不同（`A10` / `A11`）。它与真实语料
（BLAS TESTING 的 `sblat2.f` / `sblat3.f`）是**同一个构造**，生成物逐字符
同形 —— 语料里 `sblat2.f` 与 `sblat3.f` **各有** `SCHK1` / `SCHK2` /
`SCHK3`，都用标签 `9999` 打同一句话，宽度一个是 `A10`（`SNAME` 是
`CHARACTER*10`）一个是 `A11`：

```fortran
! sblat2.f:463    （A10 —— SNAME 是 CHARACTER*10）
      SUBROUTINE SCHK1( SNAME, ... )
      CHARACTER*10       SNAME
! sblat3.f:434    （A11 —— SNAME 是 CHARACTER*11）
      SUBROUTINE SCHK1( SNAME, ... )
      CHARACTER*11       SNAME
! 两边的 9999：
 9999 FORMAT( ' ', A10, ' PASSED THE COMPUTATIONAL TESTS (', I6, ' CAL',
     $      'LS)' )
```

### 根因

`FormatCollectorPass` 把表存成 `{unit_name: {label: fmt}}`，而 lowering
的 `_current_format_labels` 只用**单元名**查表。两个文件都有 `SCHK1`，
于是后收集的那个**覆盖**前一个：`sblat2.f` 的 `9999` 拿到了
`sblat3.f` 的 `A11`。

修复提交 `bce9ca3e` 记录的语料实测（转译 `sblat2.f` + `sblat3.f`）：

```
sblat2.cpp:  3 处 A10（原本 45 处）  +  42 处 A11   ← 串了
sblat3.cpp: 45 处 A11                                ← 自己是对的
单独转译 sblat2.f:  45 处 A10, 0 处 A11              ← 无碰撞时正确
```

`A10` 被写成 `A11` 后，`%11s` 右对齐使 10 字符的名字**右移一列** ——
正是 edd 门禁 `sblat2.out` 第 14 行比参考多 1 字节的原因。

这与 R59（表达式界在共享单元名下塌成 0）是同一类缺陷：**用名字键而不是
用单元本身键**。`ScopedSymbolTable` 早已改成 `(file_id, unit)` 键，
`module_rename_map` 也一样（`rkey = (hu.file_id, unit_name)`）；
这张表漏改了。

### 判据

F2018 6.2.5 / 19.4：语句标签在**可执行程序单元**作用域内有效。两个文件
（两个独立的可执行程序单元）同名的 `SCHK1` 是**两个不同的**作用域，
各自的标签 9999 互不可见。

本文件钉两件各自独立可失败的事：
1. 同目录两个文件各有同名单元、同名标签但**不同** FORMAT 时，
   各自必须拿到**自己**的那份；
2. 反向红线：只有一个文件时（无碰撞）不许被改坏。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 内联最小复现：一个文件一个单元，两个文件**同名** `SCHK1`，同一个标签
# `9999`，唯一差别是 A 描述符宽度（也就是语料里 `CHARACTER*10` 与
# `CHARACTER*11` 的 `SNAME`）。FORMAT 跨两行续行，与语料同形。
_DUP_UNIT_SRC = """\
      SUBROUTINE SCHK1( SNAME )
      CHARACTER*{w}       SNAME
      WRITE( *, 9999 )SNAME
 9999 FORMAT( ' ', A{w}, ' PASSED THE COMPUTATIONAL TESTS (', I6, ' CAL',
     $      'LS)' )
      RETURN
      END
"""


def _translate(out: Path, files: list) -> Path:
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         *[str(f) for f in files], "--to-step", "transpile",
         "-o", str(out), "--quiet"],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (
        "转译失败：\n" + (r.stdout or "")[-2000:] + (r.stderr or "")[-2000:])
    return out


def _a_widths(cpp: Path) -> dict:
    """Count A-descriptor widths in one generated file."""
    import re
    from collections import Counter
    text = cpp.read_text()
    return dict(Counter(re.findall(r"\bA(\d+)\b", text)))


def test_same_named_units_keep_their_own_format_labels(tmp_path):
    """红线：两个文件的同名 SCHK1 各有自己的 A10 / A11。"""
    a = tmp_path / "a.f"
    b = tmp_path / "b.f"
    a.write_text(_DUP_UNIT_SRC.format(w=10))
    b.write_text(_DUP_UNIT_SRC.format(w=11))

    # 单文件基线：a.f 自己只有 A10（源里 A11 零处）
    out1 = _translate(tmp_path / "one" / "out", [a])
    w1 = _a_widths(out1 / "a.cpp")
    assert "11" not in w1, (
        f"单独转译 a.f 就已经出现 A11 —— 探针前提不成立：{w1}")
    assert w1.get("10", 0) > 0, f"a.f 单转译没有 A10？{w1}"

    # 两文件同转：a.cpp 不许拿到 b.f 的 A11
    out2 = _translate(tmp_path / "two" / "out", [a, b])
    w2 = _a_widths(out2 / "a.cpp")
    w3 = _a_widths(out2 / "b.cpp")
    assert w3.get("11", 0) > 0, (
        f"b.cpp 应有 A11（它源里就是 A11）—— 探针前提：{w3}")
    assert "11" not in w2, (
        "a.cpp 里出现了 A11 —— 它自己的 9999 是 A10。\n"
        "  它拿到了同目录 b.f 里**同名**子程序 SCHK1 的\n"
        f"  FORMAT 表（后收集的覆盖了前一个）。实测宽度分布：{w2}\n"
        f"  单独转译时是：{w1}")
    assert w2 == w1, (
        f"两文件同转改变了 a.cpp 的 A 宽度分布 —— 单文件 {w1}，"
        f"双文件 {w2}")


def test_a_lone_file_is_unchanged(tmp_path):
    """反向红线：没有同名单元时（单文件）不许被改坏。"""
    b = tmp_path / "b.f"
    b.write_text(_DUP_UNIT_SRC.format(w=11))
    out = _translate(tmp_path / "out", [b])
    w = _a_widths(out / "b.cpp")
    assert w.get("11", 0) > 0, f"b.f 源里就是 A11，丢了？{w}"
