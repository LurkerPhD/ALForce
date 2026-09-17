r"""整数组实参穿过 `[=]` lambda 时不能被 const 挡住。

语料事实（MYSTRAN `Source/Modules/BANDIT/BANDIT_MODULE.f` 的 `SUBROUTINE IGNOR`）：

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
`IGNOR` 里的 `INT(*)`、`LIST(*)`、`ILD(*)` 是**假定大小**，在 `97c0d79e`
之前绑成裸指针 `f2c_i4*` —— 那种情况下调用点走 `f2c_arg(inv)`（而 `f2c_arg`
自己就 `const_cast`），或者直接直通，都不会产生 const 限定。`97c0d79e` 把
假定大小也统一成 `f2c::arr` 之后，**这些调用点第一次开始走 `.data()`**：

    假定大小 dummy 的调用点：pre-A 6 处 → HEAD 17 处

而 `.data()` 本身带 const 重载，于是 const 就被引入了。所以修法不是给某个
consumer 打补丁，而是：**凡是从 `f2c::arr` 取数据指针交给 void\* ABI 的地方，
都必须走 `f2c_arg`** —— 它存在的理由就是剥 cv 限定（`fstring` 的
`is_const_lvalue` 分支早就这么做了，见 `_wrap_char_star_lvalue` 的注释）。

本文件断言两件不同的事：
1. **真实语料**：整份 `BANDIT_MODULE.f` 转换后 `g++ -fsyntax-only` 通过。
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
MYSTRAN = ROOT / "benchmarks" / "MYSTRAN" / "Source" / "Modules" / "BANDIT"
BANDIT = MYSTRAN / "BANDIT_MODULE.f"


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(not BANDIT.exists(), reason="needs the MYSTRAN sources")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_whole_module_with_a_const_captured_array_actual_compiles(tmp_path):
    """`IGNOR` 里 `inv.data()` 穿过 `[=]` lambda，必须仍能编译。

    真实语料。修前实测：`inv.data()` 出现 17 次、其中
    `BANDIT_MODULE.cpp:3455` 报 `invalid conversion from 'const void*' to
    'void*'`；pre-A（`97c0d79e~1`）同一文件 6 次且 0 错误 —— 差别正是
    假定大小哑元从裸指针改成了 `f2c::arr`。
    """
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(BANDIT), "-o", str(out)])
    cpp = list(out.glob("**/BANDIT_MODULE.cpp"))
    assert cpp, ("no BANDIT_MODULE.cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])

    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "`[=]` lambda 里按值捕获的数组是 const 副本，`.data()` 于是返回 "
        "`const T*`，绑不上 callee 的 `void*`。取数据指针交给 void* ABI 的"
        "地方必须走 f2c_arg（它存在的理由就是剥 cv 限定）：\n"
        + rc.stderr[:2500])


def test_f2c_arg_strips_const_from_a_const_array_view(tmp_path):
    """表示本身：const 的 `f2c::arr` 也必须能交给 void* ABI。

    这是上一条的机理。`arr::data()` 有 const / 非 const 两个重载，所以
    "const 副本"是正常且无法避免的（lambda 按值捕获就产生它）；能剥掉
    const 的只有 `f2c_arg`。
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
