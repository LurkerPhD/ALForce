"""逗号两侧带空白的复数只能算**一个**值 —— 多吞一个 token 会让流位置单向漂移。

### 语料事实（edd 门禁 TEST 5：`zbal`/`zbal_64` 报 `End of file`）

`benchmarks/lapack/TESTING/EIG/zchkbl.f:113-124` 的读入循环没有 `END=`，
靠 `N = 0` 哨兵退出：

```fortran
   10 CONTINUE
      READ( NIN, FMT = * )N
      IF( N.EQ.0 ) GO TO 70
      DO 20 I = 1, N
         READ( NIN, FMT = * )( A( I, J ), J = 1, N )
   20 CONTINUE
```

参考构建读 **13 个例子、rc=0**；生成代码在第 13 个例子的 `A` 块上漂移，
`SCALIN` 段撞 EOF，被 R64 终止。

`zbal.in:326` 的中间那个值写成**逗号前带空格**：

```
(0.0000D+00,0.0000D+00)  (0.0000D+00 ,0.0000D+00) (0.0000D+00,0.0000D+00)
                              ^^^^^^^^^^^ 逗号前有空格
```

它被拆成两个 token：`(0.0000D+00` 与 `,0.0000D+00)`。

### 根因（`src/runtime/io.h` 的 `read_complex_pair`）

```cpp
if (!t.comma) {                       // 第一个 token 没有逗号
    if (!_cx_take(fp, t)) return -1;
    if (t.empty) { if (!_cx_take(fp, t)) return -1; }
    if (t.comma) {                    // ← 只看逗号标志
        if (!_cx_take(fp, t)) return -1;
    }
}
```

取到第二个 token `,0.0000D+00)` 时**值已经完整**（实部来自第一个 token，
虚部就是它的数值，且 `t.comma`/`t.number`/`t.closed` 全为真）。但
`if (t.comma)` 不看"数值是否已经到手"，又取了**第三个** token ——
把下一个值吞掉。

每出现一次这样的写法就丢一个值，累计成单向漂移。

**只有「逗号在 token 前面」这一种写法是坏的。** `(3.0D+00, 4.0D+00)`
（逗号后有空格）被拆成 `(3.0D+00,` + `4.0D+00)`，那个 token 里
`t.comma` 为真但**没有** `t.number`（逗号在尾部，数值在别处），所以
`if (t.comma)` 再取一个正是对的。区别在于「逗号是在数值**之前**还是
**之后**被扫到的」—— 用 `_cx_tok.comma_after_number` 区分，而不是
只用一个 `t.comma`。

本文件断言：三种写法各自只算一个值（下一个值不被吞），
稠密形与两侧留白形仍然只算一个值（反向守卫，防止修过头）。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

# zbal.in:326 的形态：一条记录里三个复数，中间那个逗号前有空格。
# 只读这一条记录上的**三个值**：多吞一个 token 时，第二个值的虚部会读到
# 第三个值上（`(3.0D+00 ,4.0D+00)` 变成 `(3,5)`），差异清晰可断言，
# 也不会撞到输入末尾。
_BODIES = {
    "space_before": "(1.0D+00,2.0D+00) (3.0D+00 ,4.0D+00) (5.0D+00,6.0D+00)",
    "space_after":  "(1.0D+00,2.0D+00) (3.0D+00, 4.0D+00) (5.0D+00,6.0D+00)",
    "dense":        "(1.0D+00,2.0D+00) (3.0D+00,4.0D+00) (5.0D+00,6.0D+00)",
    "padded":       "( 1.0D+00 , 2.0D+00 ) ( 3.0D+00 , 4.0D+00 ) (5.0D+00,6.0D+00)",
}

_PROBE = r"""
#include "runtime/common.h"
#include <cstdio>

static const char* CASES[][2] = {
    {"space_before", "(1.0D+00,2.0D+00) (3.0D+00 ,4.0D+00) (5.0D+00,6.0D+00)"},
    {"space_after",  "(1.0D+00,2.0D+00) (3.0D+00, 4.0D+00) (5.0D+00,6.0D+00)"},
    {"dense",        "(1.0D+00,2.0D+00) (3.0D+00,4.0D+00) (5.0D+00,6.0D+00)"},
    {"padded",       "( 1.0D+00 , 2.0D+00 ) ( 3.0D+00 , 4.0D+00 ) (5.0D+00,6.0D+00)"},
};

int main() {
    for (int k = 0; k < 4; ++k) {
        FILE* f = std::fopen("pair.in", "w");
        std::fprintf(f, "%s\n", CASES[k][1]);
        // 尾部留几行，避免任何读取走到输入末尾。
        std::fputs("0.0D+00 0.0D+00\n0.0D+00 0.0D+00\n0.0D+00 0.0D+00\n", f);
        std::fclose(f);
        f2c::open(8).file("pair.in");
        f2c_c16 x{0,0}, y{0,0}, z{0,0};
        { auto r = f2c::read(8); r, x, y, z; }
        std::printf("%s=%g,%g|%g,%g|%g,%g\n", CASES[k][0],
                    (double)x.r, (double)x.i, (double)y.r, (double)y.i,
                    (double)z.r, (double)z.i);
        f2c::close(8);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    d = tmp_path_factory.mktemp("cxpair")
    cpp = d / "probe.cpp"
    cpp.write_text(_PROBE)
    exe = d / "probe"
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, "探针没编过：\n" + r.stderr[:2000]
    got = subprocess.run([str(exe)], cwd=d, capture_output=True, text=True,
                         timeout=60)
    assert got.returncode == 0, got.stderr[-2000:]
    return dict(ln.split("=", 1) for ln in got.stdout.splitlines()
                if "=" in ln)


# 一条记录三个值，无论哪种写法都必须是 (1,2) (3,4) (5,6)。
_EXPECT = "1,2|3,4|5,6"


def test_a_space_before_the_comma_does_not_swallow_the_next_value(probe):
    """红线：`(3.0D+00 ,4.0D+00)` 只算一个值。

    多吞一个 token 时，第三个值会从下一条记录取 —— 实测 `zbal.in:326`
    正是这个写法，漂移让第 13 个例子的 `SCALIN` 段撞 EOF。
    """
    assert probe["space_before"] == _EXPECT, (
        f"逗号前有空格时被吞了值：{probe['space_before']}（期望 {_EXPECT}）—— "
        "`if (t.comma)` 取了第三个 token")


def test_a_space_after_the_comma_does_not_swallow_the_next_value(probe):
    """守卫（改动前就通过）：`(3.0D+00, 4.0D+00)` 只算一个值。

    这一形被拆成 `(3.0D+00,` + `4.0D+00)`：第一个 token 里逗号在**尾部**，
    数值在下一个 token —— `if (t.comma)` 再取一个是对的。修法不能把它
    一并砍掉（`t.comma && !t.number` 正是会砍坏它的写法）。"""
    assert probe["space_after"] == _EXPECT, (
        f"逗号后有空格时被吞了值：{probe['space_after']}（期望 {_EXPECT}）")


def test_the_dense_form_still_works(probe):
    """反向守卫：稠密形 `(1.0D+00,2.0D+00)` 本来就走 `t.second`，不能修坏。"""
    assert probe["dense"] == _EXPECT, (
        f"稠密形被修坏了：{probe['dense']}（期望 {_EXPECT}）")


def test_the_padded_form_still_works(probe):
    """反向守卫：`( 1.0 , 2.0 )` 两侧都有空白，也只能算一个值。"""
    assert probe["padded"] == _EXPECT, (
        f"两侧留白的写法被修坏了：{probe['padded']}（期望 {_EXPECT}）")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
