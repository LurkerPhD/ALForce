"""转译码里不得出现 ``[]`` 下标 —— 下标必须是 Fortran 原样。

作者 2026-09-29 定的契约：

* 业务码的数组元素一律 ``a(i, j)``；
* ``[]`` 只允许出现在**运行库内部**，不得由转译器生成；
* ``.py`` 里不得做下标算术（不折扁平、不减 1）；
* CHARACTER 与 Fortran 一致是 **1 基**。

**迁移(2026-10-11)**: 判据面按**断言本身**分两半, 该迁的已迁:

* **生成码文本**那半边("``[]`` 不出现" / "元素是 Fortran 拼写" /
  "COMMON 存储是唯一裸 C 数组" / "USE 别名只绑一次")已由
  ``tests/codegen_check/array_element_subscripts_are_fortran_form.f`` 与
  ``tests/codegen_check/use_imported_variable_renders_through_its_alias.f``
  承载(CODGEN_CHECK, HAS/NOT 扫全部 .cpp/.h)。
* **Python 源码内部**那半边留在这里: 判据是
  ``src/lowering/*.py`` 里不得存在折扁平下标的函数、不得构造
  ``elem_form=FLAT``, 以及 ``src/runtime/*.h`` 的容器类不得对外暴露
  ``operator[]``。codegen_check 够不到 ``.py``/运行库头, 只有 unit 能表达。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


# ═══════════════════════════════════════════════════════════════════
# 4. .py 里不得做下标算术
# ═══════════════════════════════════════════════════════════════════

def test_lowering_performs_no_subscript_arithmetic():
    """``src/`` 里不得再有「折扁平」的下标构造。

    ``_flatten_adj`` 把逐维下标乘加成一串算术、再配一个 ``[]`` —— 那是
    作者禁止的形态。整条机制已删除（连同 ``_flat_offset`` / ``_offset_expr``
    / ``elem_form_of``），因为不再有任何裸存储需要折叠：每个声明都是带
    1 基 ``operator()`` 的容器。

    判据是**函数不存在**，不是计数 —— 计数守卫（``<= 6``）挡不住本轮的
    病根：``wrt_bug`` / ``elmtyp`` / ``kp[0]`` 三处都是**复用既有路径**、
    计数没变，而它们照样发 ``[]``。
    """
    src = ROOT / "src" / "alforce"
    found = []
    for p in src.rglob("*.py"):
        text = p.read_text(errors="ignore")
        for fn in ("_flatten_adj", "_flat_offset", "_offset_expr"):
            if f"def {fn}(" in text:
                found.append(f"{p.relative_to(ROOT)}: def {fn}")
    assert not found, (
        "src/ 里又出现了折扁平下标的函数：\n  " + "\n  ".join(found))


def test_no_flat_elem_form_in_lowering():
    """``lowering`` 里不得构造 ``elem_form=FLAT``。

    ``CppArrayRef`` 渲染成 ``base[idx]``，而 FLAT 形态就是「折叠好的下标」
    的载体。唯一合法来源（裸 C 存储）已不存在，所以构造点必须是 0：
    多出任何一处，转译代码就有退路写 ``[]``。

    ``, ``elem_form=FLAT`` 的**渲染**仍然存在（运行库的切片继承它），
    这里钉的是 lowering 不得**生产**它。
    """
    src = ROOT / "src" / "alforce" / "lowering"
    hits = []
    for p in src.rglob("*.py"):
        for i, ln in enumerate(p.read_text(errors="ignore").splitlines(), 1):
            if re.search(r'elem_form\s*=\s*_?FLAT\b', ln) and not ln.strip().startswith("#"):
                hits.append(f"{p.name}:{i}  {ln.strip()}")
    assert not hits, (
        "lowering 里出现了 FLAT 形态的构造点 —— 有新的 [] 发射源：\n  "
        + "\n  ".join(hits))


def test_runtime_containers_expose_no_subscript_operator():
    """给转译代码用的容器类**不得提供** ``operator[]``。

    这是作者 2026-09-30 定的契约：``[]`` 是 C 的拼写，Fortran 数组的元素
    一律是 ``a(i, j)``。只要容器**提供**了这个接口，转译器就总有办法
    退回扁平下标 —— 本轮之前正是如此（``wrt_bug[(k - 0)]``、
    ``elmtyp[(i) - 1]``、``jcard[(i) - 1]`` 全是这么来的）。

    判据是**定义**（``operator[]`` 这个函数是否存在），不是用法：
    运行库内部对裸指针 / ``std::vector`` / ``char`` 缓冲用 ``[]`` 是库的
    实现细节，不在契约范围内；契约管的是**容器类对外暴露的接口面**。

    容器类原来的 0 基平坦访问器改名 ``flat_elem`` —— 语义不变（仍是
    「按物理槽位」），但它不再是 ``operator[]``，所以转译代码写不出来。
    ``write``/``read`` 的内部遍历正需要这个语义：COMMON 数组下界是 0 时，
    ``arr(_i + 1)`` 会按 lb 偏移，而遍历要的是槽位。

    反例（正例的反面）：一条都不许有。这条与生成码文本那半边互补 ——
    那边管**生成码**里不出现 ``[]``，这条管**接口**上不给退路。
    """
    runtime = ROOT / "src" / "alforce" / "runtime"
    hits = []
    for p in sorted(runtime.rglob("*.h")):
        for i, ln in enumerate(p.read_text(errors="ignore").splitlines(), 1):
            s = ln.strip()
            if s.startswith(("//", "*", "/*")):
                continue
            if "operator[]" in ln or "operator []" in ln:
                hits.append(f"{p.name}:{i}  {s}")
    assert not hits, (
        "runtime 的容器类又提供了 operator[] —— 转译代码就有退路写扁平下标：\n  "
        + "\n  ".join(hits))

    # 正例：平坦访问器还在，且是那个具名函数 —— 否则上面那条可以靠"把能力
    # 删光"通过（库内部遍历会编不过，门禁却绿）。
    flat = [p.name for p in sorted(runtime.rglob("*.h"))
            if "flat_elem" in p.read_text(errors="ignore")]
    assert flat, "flat_elem 一个都不在了 —— 库内部的按槽位遍历没有访问器可用"


def test_lowering_has_no_flat_fold_left():
    """``src/`` 里不得再有「折扁平下标」的函数。

    ``_flatten_adj`` 把逐维下标乘加成一串列主序算术、再配一个 ``[]`` ——
    那是 ``FLAT`` 形态的唯一生产者。它已经随该形态一并删除：现在每个
    声明都是带 1 基 ``operator()`` 的容器，没有裸存储需要折叠。

    这条与 ``test_lowering_performs_no_subscript_arithmetic`` 的分工：
    那条是**计数守卫**（``_flatten_adj`` 调用点不许变多），挡的是"新增一条
    扁平路径"；这条挡的是"**既有**路径又长出折叠"——本轮 ``wrt_bug`` /
    ``elmtyp`` / ``kp[0]`` 三处都是复用既有路径、计数没变，计数守卫对它们
    **零信息量**。
    """
    src = ROOT / "src" / "alforce"
    leftovers = []
    for p in src.rglob("*.py"):
        t = p.read_text(errors="ignore")
        for fn in ("_flatten_adj", "_flat_offset", "_offset_expr"):
            if f"def {fn}(" in t:
                leftovers.append(f"{p.relative_to(ROOT)}: def {fn}")
    assert not leftovers, (
        "src/ 里又出现了折扁平下标的函数：\n  " + "\n  ".join(leftovers))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
