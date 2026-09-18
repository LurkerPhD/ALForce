"""稠密复数 `(-6.0,-6.0)`：两个分量在**同一个 token** 里，不许去读下一个 token。

### 语料事实（`ced` 的 CSX 段读穿输入，CVX 段整个没跑）

`benchmarks/lapack/TESTING/EIG/ced.in` 的 CSX 段用**两种**复数写法：

```
( 5.0000E+00, 9.0000E+00)      ← 逗号后有空格：三个 token
(-6.0000E+00,-6.0000E+00)      ← 逗号后紧跟负号：**一个** token
```

R60 加的 `read_complex_pair` 把「逗号之后」一律当成**下一个 token**：

```cpp
if (*q == ',') { t.comma = true; *q = '\\0'; break; }   // 后半段被丢弃
...
if (t.comma) { if (!_cx_take(fp, t)) return -1; }        // 去读下一个 token
```

于是稠密形式：

* 实部读对（`-6`），
* 虚部去读**下一个 token** —— 那已经是下一条记录的实部（`-7`）。

最小复现（本文件钉住的行为）：

```
输入                           实测        应为
( 5.0000E+00, 9.0000E+00)     (5,9)       (5,9)      ✓
(-6.0000E+00,-6.0000E+00)     (-6,-7)     (-6,-6)    ✗
(-7.0000E+00,-7.0000E+00)     (-7,?)      (-7,-7)    ✗
```

**位置流对但位置错**：每条记录多读一个 token，第 11 条记录起整体错位，
最终 CSX 段读穿输入 —— 实测 `RCDEIN/RCDVIN` 读到的是该记录自己的 `ISLCT`
行（用插桩的参考 `CDRVSX` 逐条对比确认：记录 1-10 完全一致，记录 11 分叉）。

本文件断言：
1. **稠密形式**（两个分量同 token）必须读出两个分量；
2. **四种合法写法**（`( 1.0, 2.0)` / `(1.0,2.0)` / `1.0,2.0` / `( 1.0 , 2.0 )`）
   必须给出同一个值 —— 这正是 `read_complex_pair` 存在的理由；
3. 反向红线：稠密形式**不许**因此多吃一条记录（下一条记录必须完好）。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

# 与真实生成代码逐字一致：`f2c::read(u), f2c::ido(...)`。
# 写成 `f2c_c8 a[4]` 会走 operator,(T(&)[N]) —— 那是**另一条**重载。
_PROG = r"""
#include "runtime/common.h"
#include <cstdio>
int main() {
    f2c::arr<f2c_c8> a(4);
    f2c::read(5), f2c::ido(1, 4, [&](f2c_i4 i) -> decltype(auto){ return a[(i - 1)]; });
    for (int i = 1; i <= 4; ++i)
        std::printf("a%d=%.8g,%.8g\n", i, (double)a(i).r, (double)a(i).i);
    return 0;
}
"""

# ced.in 的 CSX 段原样：第 2、3 条是稠密写法。
_DENSE = ("( 5.0000E+00, 9.0000E+00)\n"
          "(-6.0000E+00,-6.0000E+00)\n"
          "(-7.0000E+00,-7.0000E+00)\n"
          "(-1.0000E+00,-2.0000E+00)\n")

# 四种合法写法必须等价（F2018 12.11.5）。
_FOUR_FORMS = "( 1.0, 2.0)\n(1.0,2.0)\n1.0,2.0\n( 1.0 , 2.0 )\n"


def _build_and_run(tmp_path: Path, stdin_text: str, name: str):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    cpp = tmp_path / f"{name}.cpp"
    cpp.write_text(_PROG)
    exe = tmp_path / name
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, f"{name} 探针没编过：\n" + r.stderr[:2000]
    return subprocess.run([str(exe)], input=stdin_text, capture_output=True,
                          text=True, timeout=60)


def _pairs(stdout: str):
    out = {}
    for ln in stdout.splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            out[k] = tuple(float(x) for x in v.split(","))
    return out


def test_dense_complex_reads_both_parts_from_the_same_token(tmp_path):
    """红线：`(-6.0,-6.0)` 是一个 token，虚部必须从**它自己**里取。

    现在的行为是虚部去读下一个 token —— 实测 `a2=(-6,-7)`，`-7` 是**下一条
    记录**的实部。每条记录多吃一个 token，第 11 条起整体错位，最终把输入读穿。
    """
    got = _build_and_run(tmp_path, _DENSE, "dense")
    got_pairs = _pairs(got.stdout)

    assert got_pairs.get("a2") == (-6.0, -6.0), (
        "稠密复数 `(-6.0000E+00,-6.0000E+00)` 的虚部读错了 —— "
        "去读了下一个 token（那是下一条记录的实部）。\n"
        f"  实测 a2={got_pairs.get('a2')}（应为 (-6.0, -6.0)）\n"
        f"  a3={got_pairs.get('a3')}（应为 (-7.0, -7.0)）\n"
        f"  完整输出：\n{got.stdout}")
    assert got_pairs.get("a3") == (-7.0, -7.0), (
        f"a3 读错了：{got_pairs.get('a3')}（应为 (-7.0, -7.0)）\n{got.stdout}")
    assert got_pairs.get("a4") == (-1.0, -2.0), (
        f"a4 读错了：{got_pairs.get('a4')}（应为 (-1.0, -2.0)）\n{got.stdout}")
    # 第一条是稀疏写法，回归：不许把它改坏。
    assert got_pairs.get("a1") == (5.0, 9.0), (
        f"a1 读错了：{got_pairs.get('a1')}（应为 (5.0, 9.0)）\n{got.stdout}")


def test_all_four_legal_forms_agree(tmp_path):
    """四种合法写法必须给出同一个值 —— 这是 `read_complex_pair` 的存在理由。"""
    got = _build_and_run(tmp_path, _FOUR_FORMS, "forms")
    got_pairs = _pairs(got.stdout)
    for k in ("a1", "a2", "a3", "a4"):
        assert got_pairs.get(k) == (1.0, 2.0), (
            f"{k} 读成了 {got_pairs.get(k)}（四种写法都应为 (1.0, 2.0)）\n"
            f"  a1=`( 1.0, 2.0)`  a2=`(1.0,2.0)`  a3=`1.0,2.0`  a4=`( 1.0 , 2.0 )`\n"
            + got.stdout)


def test_dense_form_does_not_swallow_the_next_value(tmp_path):
    """反向红线：修稠密形式时**不许**顺手多吃一条 —— 第 5 条必须完好。

    把虚部从同一个 token 里取之后，最容易犯的错是"再补一次 `_cx_take`"，
    那会让每条记录消费两个 token 的**值**，把下一条吃掉。
    """
    got = _build_and_run(tmp_path, _DENSE, "noswallow")
    got_pairs = _pairs(got.stdout)
    assert got_pairs.get("a4") == (-1.0, -2.0), (
        "第 4 条（也是稠密写法）被上一条吃掉了或多读了一个值：\n" + got.stdout)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
