r"""整数组实参穿过 `[=]` lambda 时不能被 const 挡住。

**最小复现（不是转述）**：fixture 里 `SUMUP` 把假定大小的实参 `INT_(*)`、
`INV(2,*)` 交给同一 module 的 `INTERN`，而整条 WRITE 的隐含 DO 被降级成
`[=]` lambda。语料（MYSTRAN `Source/Modules/BANDIT/BANDIT_MODULE.f`）修前在
`BANDIT_MODULE.cpp:3455` 报的就是这一行 —— fixture 在同一修订上生成的对应行
与它**逐字相同**（同一个 module 名、同一条 WRITE、同一个隐含 DO 头）：

    f2c::write(iou6, "(5X,'Criterion',34X,'Bandwidth')"),
      f2c::ido(1, nn, [=](f2c_i4 i){ return std::make_tuple(
        int_[(i - 1)], i,
        F2C_ABI_MODULE(bandit_module, intern)(
            f2c_arg(int_[(i - 1)]), inv.data(), f2c_arg(ii3), f2c_arg(ier))); });

    BANDIT_MODULE.cpp:3455: error: invalid conversion from 'const void*' to 'void*'

`[=]` 按值捕获 → lambda 体内 `inv` 是 **const 副本** → `inv.data()` 命中
`const T* data() const` 重载 → 得到 `const f2c_i4*`，而 `intern` 的形参是
`void*`。

**为什么以前不出错**：`INV(2,II3)` 是显式形状，一直是 `f2c::arr`；但同一个
调用点旁边的 `INT(*)` 是**假定大小**，在 `97c0d79e` 之前绑成裸指针
`f2c_i4*` —— 那种情况下调用点走 `f2c_arg(inv)`（而 `f2c_arg` 自己就
`const_cast`），或者直接直通，都不会产生 const 限定。`97c0d79e` 把假定大小
也统一成 `f2c::arr`（现名 `f2c::array`，`arr` 的别名）之后，**这些调用点
第一次开始走 `.data()`**：

    假定大小 dummy 的调用点：pre-A 6 处 → HEAD 17 处

而 `.data()` 本身带 const 重载，于是 const 就被引入了。所以修法不是给某个
consumer 打补丁，而是：**凡是从 `f2c::arr` 取数据指针交给 void\* ABI 的地方，
都必须走 `f2c_arg`** —— 它存在的理由就是剥 cv 限定（`fstring` 的
`is_const_lvalue` 分支早就这么做了，见 `_wrap_char_star_lvalue` 的注释）。

本文件断言两件不同的事：
1. **这个构造**：上面那份 fixture 转换后既要编译通过，调用点也必须走
   `f2c_arg(inv)` 而不是裸的 `inv.data()`。
2. **表示本身**：`arr` 的 const 副本必须能被 `f2c_arg` 正确取出数据指针 ——
   否则任何 `[=]` lambda 里的数组实参都会重犯同一个错。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The corpus's `BANDIT_MODULE.f` call site, reduced to the three declarations
# that produce it: an assumed-size actual (`INT_(*)`), an explicit-shape actual
# (`INV(2,*)`), and a WRITE whose implied DO lowers to a `[=]` lambda.  Same
# module name, same WRITE, same implied-DO header as the corpus, so
# `BANDIT_MODULE.cpp:3455` and this fixture's call site are the same generated
# line.
FIXTURE = """\
      MODULE BANDIT_MODULE
      CONTAINS
      INTEGER FUNCTION INTERN(IGRID, INV, II3, IER)
      INTEGER IGRID, II3, IER
      INTEGER INV(2, II3)
      INTERN = INV(2, IGRID)
      RETURN
      END FUNCTION INTERN

      SUBROUTINE SUMUP(NN, INT_, INV, II3, IER)
      INTEGER NN, II3, IER
      INTEGER INT_(*), INV(2, *)
      INTEGER I, IOU6
      DATA IOU6 /6/
      WRITE(IOU6,20) (INT_(I), I, INTERN(INT_(I),INV,II3,IER), I=1,NN)
 20   FORMAT(5X,'Criterion',34X,'Bandwidth')
      RETURN
      END SUBROUTINE SUMUP
      END MODULE BANDIT_MODULE
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_const_captured_array_actual_reaches_the_void_slot_through_f2c_arg(tmp_path):
    """`INV` 穿过 `[=]` lambda 交给 `intern` 的 `void*` 形参，必须走 `f2c_arg`。

    修前实测就是这样一行失败的 —— `inv.data()` 在 const 副本上返回
    `const f2c_i4*`，绑不上 callee 的 `void*`：

        error: invalid conversion from 'const void*' to 'void*'
          f2c::ido(1, nn, [=](f2c_i4 i){ return std::make_tuple(
            int_[(i - 1)], i, F2C_ABI_MODULE(bandit_module, intern)(
              f2c_arg(int_[(i - 1)]), inv.data(), ...)); });

    所以两个断言都指同一件事：调用点取数据指针必须经过 `f2c_arg`（它存在的
    理由就是剥 cv 限定），并且由此整份生成码必须能编译。
    """
    src = tmp_path / "bandit_module.f"
    src.write_text(FIXTURE)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("**/bandit_module.cpp"))
    assert cpp, ("no bandit_module.cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])

    text = cpp[0].read_text()
    ido = [line for line in text.splitlines() if "f2c::ido(" in line]
    assert len(ido) == 1, f"expected one implied-DO call site, got {len(ido)}"

    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "`[=]` lambda 里按值捕获的数组是 const 副本，`.data()` 于是返回 "
        "`const T*`，绑不上 callee 的 `void*`。取数据指针交给 void* ABI 的"
        "地方必须走 f2c_arg（它存在的理由就是剥 cv 限定）：\n"
        + rc.stderr[:2500])

    assert "f2c_arg(inv)" in ido[0] and ".data()" not in ido[0], (
        "上面那行虽然编过了，但调用点不该靠别的写法绕过：`[=]` 按值捕获的数组"
        "在 lambda 体内是 const 副本，裸 `.data()` 于是返回 `const T*`，绑不上"
        "callee 的 `void*`；取数据指针交给 void* ABI 的地方必须走 `f2c_arg`"
        "（它存在的理由就是剥 cv 限定）。实际生成：\n"
        + ido[0])


def test_f2c_arg_strips_const_from_a_const_array_view(tmp_path):
    """表示本身：const 的 `f2c::arr` 也必须能交给 void* ABI。

    这是上一条的机理。`arr::data()` 有 const / 非 const 两个重载，所以
    "const 副本"是正常且无法避免的（lambda 按值捕获就产生它）；能剥掉
    const 的只有 `f2c_arg`。这里直接构造那个 const 副本，不经过转换器。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    src = tmp_path / "t.cpp"
    src.write_text(
        '#include "runtime/common.h"\n'
        "extern \"C\" void sink(void*);\n"
        "void f(f2c::arr<f2c_i4, 2> a) {\n"
        "    auto lam = [=](f2c_i4 i) { sink(f2c_arg(a)); (void)i; };\n"
        "    lam(1);\n"
        "}\n"
    )
    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(ROOT / "src"),
               str(src)])
    assert rc.returncode == 0, (
        "const 的 f2c::arr 走 f2c_arg 必须能剥掉 cv 限定：\n"
        + rc.stderr[:2000])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
