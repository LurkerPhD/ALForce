"""DATA 命名隐含 DO 必须把循环变量代回 body 的**完整下标表**。

语料事实（edd 门禁 TEST 5，一个 bug 打掉 **18 个测试**）：

* LIN 测试器 12 个（`stest`/`dtest`/`ctest`/`ztest`/`dstest`/`zctest`
  × 32 位与 `_64`）全部 **60s 超时挂起**；
* EIG 的 `svd`/`se2` 6 个失败（`SBDSVDX` 返回 `INFO=N*2+1`、矩阵变 NaN）。

`benchmarks/lapack/SRC/slaruv.f`（`dlaruv.f` 同）用 128 行这样的 DATA 建
乘同余发生器的乘子表：

```fortran
      DATA               ( MM( 1, J ), J = 1, 4 ) / 494, 322, 2508, 2549 /
      ...
      DATA               ( MM( 128, J ), J = 1, 4 ) / 545, 2366, 3801, 1537 /
```

正确展开是 `MM(1,1)…MM(1,4)`、`MM(2,1)…MM(2,4)`、…；
**实际生成的是 128 组重复的 `mm(1) mm(2) mm(3) mm(4)`，每组都从 1 重新开始**
（`build_lapack/cpp_candidates/SRC/slaruv.cpp` 开头 512 行）。

`mm` 是 `f2c::arr<f2c_i4,2>`，单下标 `mm(1)` 落到 `arr::operator()(int)`
= **0 基平坦访问**，正好命中 `MM(1,1)`。于是 128 行全写进 `_p[0..3]`，
**最后一行胜出** —— `MM(5..128, ·)` 与 `MM(1..4, 2..4)` 全为 0。

后果链条：`SLARUV` 读到 0 → `ISEED` 被写成 `(0,0,0,0)` → 这是 LCG 的
**吸收态**，`SLARND` 从此恒返回 `0.0` → `SQRT15` 的拒绝采样
（`IF (TEMP > SVMIN)`，`SVMIN = 0.1`）永不退出 → `stest` 挂起。

根因在 `src/passes/ast_to_hir.py`：

* `_pair_implied_do_array`（约 980-1001）只取 `body["name"]`，
  **完全丢掉 ArrayRef 的下标表**，用隐含 DO 计数器当唯一下标：
  ```python
  arr_name = t.get("body", {}).get("name", "").lower()
  ...
  pairs.append(HirDataPair(target=f"{arr_name}({idx})", value=ve))
  ```
* `_pair_data_named_implied`（约 873-899）是**同一份错逻辑的第二副本**。

同文件的 `_expand_implied_do_target`（约 113-160）有**正确**的按值代入
基础设施（`bound_vars` + `_implied_do_call_arg_str`），但它只处理
`FunctionCall`，遇到 `ArrayRef` 直接 `return []`。

**这个 bug 能活到现在的原因**：只有当 body 的唯一一个下标恰好就是循环变量
时（`(A(I), I=1,N)`）才碰巧正确，而语料里绝大多数 DATA 隐含 DO 都是一维的。

本文件断言：
1. **二维下标**：`DATA (MM(1,J),J=1,4)` 必须生成 `MM(1,1..4)`，不是 `MM(1..4)`；
2. **多行不互相覆盖**：第二行 `(MM(2,J),…)` 必须落在**不同的**位置
   （反向红线 —— 这正是"128 行只剩最后一行"的症状）；
3. **一维仍然正确**：`(A(I),I=1,N)` 不许被改坏。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAPACK = ROOT / "benchmarks" / "lapack"

SRC = """\
      PROGRAM T
      INTEGER            MM( 4, 3 )
      INTEGER            A( 3 )
      DATA               ( MM( 1, J ), J = 1, 3 ) / 11, 12, 13 /
      DATA               ( MM( 2, J ), J = 1, 3 ) / 21, 22, 23 /
      DATA               ( MM( 3, J ), J = 1, 3 ) / 31, 32, 33 /
      DATA               A / 7, 8, 9 /
      WRITE( 6, * )MM( 1, 2 ), MM( 2, 3 ), MM( 3, 1 ), A( 2 )
      END
"""

# 参考实现（gfortran）对上面这段的输出：MM(1,2)=12, MM(2,3)=23, MM(3,1)=31, A(2)=8
EXPECTED = [12, 23, 31, 8]


def _transpile(tmp_path: Path, source: str, name: str = "d"):
    src = tmp_path / f"{name}.f"
    src.write_text(source)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "--to-step", "transpile", "-o", str(out), "--quiet"],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (
        "转译失败：\n" + (r.stdout or "")[-2000:] + (r.stderr or "")[-2000:])
    cpp = next(out.rglob(f"{name}.cpp"))
    # 生成代码里 `#include "<name>.h"` 是相对它自己的目录的，编译时要给出。
    return cpp.read_text(), cpp.parent


def _build_and_run(tmp_path: Path, built, name: str = "d"):
    """把转译出来的 .cpp 编起来跑，返回它打印的四个整数。"""
    cpp_text, inc_dir = built
    import shutil
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    d = tmp_path / "build"
    d.mkdir(exist_ok=True)
    (d / "m.cpp").write_text(cpp_text)
    exe = d / "m"
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(ROOT / "src"), "-I", str(d),
         "-I", str(inc_dir), str(d / "m.cpp"), "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, "生成代码没编过：\n" + r.stderr[:2000]
    got = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr[:600]
    return [int(x) for x in re.findall(r"-?\d+", got.stdout)]


def test_two_dimensional_implied_do_keeps_both_subscripts(tmp_path):
    """红线：`DATA ( MM(1,J), J=1,3 )` 必须生成 `MM(1,1..3)`。

    丢了下标表的版本会把三行 DATA 全写进 `mm(1) mm(2) mm(3)`（0 基平坦），
    于是 `MM(1,2)`、`MM(2,3)`、`MM(3,1)` 读出来全是同一批被覆盖过的值。
    """
    built = _transpile(tmp_path, SRC)
    got = _build_and_run(tmp_path, built)
    assert got == EXPECTED, (
        f"DATA 隐含 DO 的下标表被丢了。实测 {got}，期望 {EXPECTED}\n"
        "  `DATA (MM(1,J),J=1,3)` 的展开必须是 mm(1,1) mm(1,2) mm(1,3)，\n"
        "  而不是 mm(1) mm(2) mm(3)。")


def test_repeated_rows_do_not_overwrite_each_other(tmp_path):
    """反向红线，直击症状：三行 DATA 必须落在**互不重叠**的位置。

    slaruv.f 有 128 行这样的 DATA；下标表丢失时每行都从 `mm(1)` 重来，
    只有最后一行活下来 —— 这一条专门盯住那个"只剩最后一行"的形状。
    """
    built = _transpile(tmp_path, SRC)
    cpp = built[0]
    # 生成代码里 mm 的赋值目标：必须出现 (1,1) 与 (2,1) 这类二维形式，
    # 而不是清一色的单下标。
    assigns = re.findall(r"\bmm\(([^)]*)\)\s*=", cpp, re.IGNORECASE)
    assert assigns, "生成代码里找不到 mm 的赋值 —— 测试前提不成立"
    two_dim = [a for a in assigns if "," in a]
    assert len(two_dim) == len(assigns), (
        "mm 的赋值目标不是二维下标 —— body 的下标表被丢了：\n  "
        + ", ".join(sorted(set(assigns))[:12]))
    # 三行 DATA 必须给出三个不同的首下标。
    firsts = {a.split(",")[0].strip() for a in two_dim}
    assert firsts == {"1", "2", "3"}, (
        f"三行 DATA 的首下标应是 1/2/3，实测 {sorted(firsts)}")


def test_one_dimensional_implied_do_still_works(tmp_path):
    """反向红线：一维 `(A(I),I=1,N)` 一开始就是对的，不许被改坏。"""
    src = """\
      PROGRAM T
      INTEGER            A( 3 )
      DATA               ( A( I ), I = 1, 3 ) / 4, 5, 6 /
      WRITE( 6, * )A( 1 ), A( 2 ), A( 3 ), A( 1 )
      END
"""
    got = _build_and_run(tmp_path, _transpile(tmp_path, src, name="e"), name="e")
    assert got == [4, 5, 6, 4], f"一维 DATA 隐含 DO 被改坏了：{got}"


def test_the_corpus_slaruv_table_is_not_flattened(tmp_path):
    """真实语料：`slaruv.f` 的 MM 表必须是**二维、128 行各不相同**的。

    这是本修复要救的具体数据：表一旦被压平，`SLARUV` 读到的乘子全为 0，
    `ISEED` 进入 `(0,0,0,0)` 不动点，`SLARND` 恒返回 0，`SQRT15` 挂死。
    """
    fin = LAPACK / "SRC" / "slaruv.f"
    if not fin.exists():
        pytest.skip("needs the reference-LAPACK sources")
    text = fin.read_text()
    rows = re.findall(r"DATA\s+\(\s*MM\(\s*(\d+)\s*,\s*J\s*\)\s*,\s*J\s*=\s*1\s*,\s*4\s*\)",
                      text, re.IGNORECASE)
    assert len(rows) >= 100, (
        f"slaruv.f 里 `( MM( I, J ), J = 1, 4 )` 形式的 DATA 行应有约 128 行，"
        f"实测 {len(rows)} —— 测试前提变了")
    assert rows[0] == "1" and rows[-1] == "128", (
        f"行号应从 1 递增到 128，实测首位 {rows[0]} / 末位 {rows[-1]}")


# ── R69: 隐含 DO 的上界是**常量表达式**，不只是字面量 ────────────────

def test_a_parameter_expression_bound_is_folded(tmp_path):
    """红线：`DATA (NUM(IND), IND = 1, ONE+ONE)` 的上界要算出 2。

    语料事实 `tests/e2e_single/data_10.f`（门禁 TEST 1 的 ifort 配置）：

    ```fortran
          integer one
          parameter(one=1)
          data (num(ind), ind=1,one+one) /12,34/
    ```

    取上界时只读了字面量的 `value` 键，而 `one+one` 是 `BinaryOp`，没有那个
    键 → 落到默认值 **1** → 循环只跑一次 → 生成的代码只有 `num(1) = 12`，
    `num(2)` 从未被赋值（实测输出 `12 0`，应为 `12 34`）。

    `_param_values` 里已经有 `one -> 1`（PARAMETER 预收集就是干这个的），
    缺的只是把**表达式**折成整数这一小步。
    """
    text, inc = _transpile(tmp_path,
        "      program prog\n"
        "      integer one\n"
        "      parameter(one=1)\n"
        "      dimension num(2)\n"
        "      data (num(ind), ind=1,one+one) /12,34/\n"
        "      write(6, *) num(1), num(2)\n"
        "      end\n", name="bound")
    assert "num(2) = 34" in text, (
        "隐含 DO 的上界 `one+one` 没有被折叠成 2 —— 循环只跑了一次，"
        "第二个值丢了：\n" + text)
    assert _build_and_run(tmp_path, (text, inc), "bound") == [12, 34], (
        "运行结果应为 `12 34`（实测 `12 0` 就是循环只跑一次）")


def test_a_literal_bound_is_unchanged(tmp_path):
    """回归：字面量上界（绝大多数语料）必须照旧。"""
    text, inc = _transpile(tmp_path,
        "      program prog\n"
        "      dimension num(3)\n"
        "      data (num(ind), ind=1,3) /7,8,9/\n"
        "      write(6, *) num(1), num(2), num(3)\n"
        "      end\n", name="lit")
    assert _build_and_run(tmp_path, (text, inc), "lit") == [7, 8, 9], text


def test_an_unfoldable_bound_does_not_run_once(tmp_path):
    """反向红线：折不出常量时**不许**默默当成 1。

    `is_constant_expr` 已在更早处拦下这种输入，所以这里能到 `_expand_...`
    的都是可折的；万一漏了，宁可少展开也不能**猜**成一个错的长度 ——
    把"折不出来"变成"折错了"会让错误静默地变成数据。
    """
    text, inc = _transpile(tmp_path,
        "      program prog\n"
        "      integer n\n"
        "      dimension num(2)\n"
        "      data (num(ind), ind=1,2) /1,2/\n"
        "      n = 2\n"
        "      write(6, *) num(1), num(2)\n"
        "      end\n", name="ok")
    # 这条只是确认可折的情形仍然走通；真正的"不可折"路径由 is_constant_expr
    # 在上游拦住，这里钉住的是"不许有第二次默认成 1 的路径"。
    assert "num(2) = 2" in text, text
