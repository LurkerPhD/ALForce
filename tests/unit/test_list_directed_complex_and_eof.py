"""列表制导读 COMPLEX 与 END= —— 两个缺陷合起来把 `ced` 变成死循环。

语料事实（edd 门禁 TEST 5：**19 个 EIG 失败测试**里 `xeigtstc_ced_in`
及全部 `*ed`/`*gd`/`*sb`/`*bb`/`*gbal`/`*gbak` 都超时 60s）：

`build_lapack/curr/TESTING/ced.out` 有 **3,223,930 行**，尾部是 5 行一周期
无限重复：

```
 N=    7, input example =***,  test( 3)=  654.
 N=    7, input example =***,  test( 9)=  654.
 ...
```

`***` 是 `I3` 被 `jtype >= 1000` 撑爆。参考实现
（`_origin_release_tmp/TESTING/ced.out`）只有 125 行、0.13s、无此输出。

## 两个缺陷，缺一不可

### (A) 复数元素在列表制导读里只吃一个 token

`src/runtime/io.h` 的 `read_builder::operator,(T& val)` 类型分派链
（`is_fstring` → `f2c_i4` → `f2c_i8` → `f2c_r4/r8`）**落到裸 `else`**：

```cpp
} else {
    n = fscanf(fp, "%s", reinterpret_cast<char*>(&val));
}
```

整个 `io.h` 里 **`f2c_c8` 一次都没出现**（`write.h` 有，读侧没有）。
于是一个 COMPLEX 元素 = **一个空白分隔 token**，token 的字节被 `%s` 原样
写进复数对象。

`TESTING/EIG/ced.in` 的 CSX 段每条记录恰好放一个复数值（3 个 token）：

```
   5  3  0                    <- N NSLCT ISRT
  2  3  4                     <- ISLCT
 ( 0.0000E+00, 0.0000E+00)    <- 一个复数 = 1 条记录 = 3 个 token
 ... (N 条)
 1.0000E+00  2.9582E-31       <- RCDEIN RCDVIN
```

Fortran 语义（F2018 12.11.5）：`READ(u,*)(A(I,J),J=1,N)` 取 N 个**复数值**，
一条记录取一个值，不够就跨到下一记录继续 → **N 条记录**。
运行时每个元素取 **1 个 token** → N 个 token ≈ **N/3 条记录**。

**每读一行就少消费约 2N/3 条记录，流位置单向落后**，此后再也对不上头，
连终止记录 `   0  0  0` 都读不出来，循环一路冲进后面的段。

物证：`a(1,1)` 读成 `5.60519e-44` = 浮点 `0x00000028`，正是 token `(` 的
第一个字节（0x28）被写进复数实部低 2 字节。

### (B) 列表制导读在 EOF 不置 `end_of_file`

`io.h` 的列表制导分支（约 2129-2218 行）**没有一处**给成员 `end_of_file`
赋值。EOF 时 `read_list_token` 返回 false → `got_token=false`、`feof(fp)=true`，
于是：

```cpp
else if (got_token || !feof(fp)) read_error = true;
```

**既不置 `read_error` 也不置 `end_of_file`**。而

```cpp
bool was_eof() const { return end_of_file; }
```

恒为 false，生成代码里的 `if (var.was_eof()) goto label_N;`（对应
`cdrvsx.cpp:352` 的 `END = 200`）**永不成立**。

析构函数用的是**局部** `bool was_eof = feof(fp) != 0;`，所以 `iostat = -1`
是对的，`END=` 却看不到 —— 同一个概念有两个不一致的来源。

到 EOF 后：三个变量保持陈旧值 → `was_eof()` 仍 false → `IF (N.EQ.0)` 永不
成立 → `jtype` 无限自增 → 死循环。

本文件断言两件分开的事（各自独立可失败）：
1. **复数元素读对**：`(r,i)` 形式的记录必须读出 r 与 i，且**下一条记录从头开始**
   （这是"只吃一个 token"与"正确消费整条记录"的分界）；
2. **EOF 置位**：列表制导读到 EOF 时 `was_eof()` 必须为真，让 `END=` 生效；
   反向红线：读到**合法值**时 `was_eof()` 不许为真（否则正常读取会误跳 END=）。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"


# ── 探针 1：复数元素 + 记录边界 ────────────────────────────────
# 每条记录恰好一个复数 —— 这正是 ced.in 的 CSX 段形状。若复数只吃一个
# token，第三个 token 之后的记录位置就会错位，trace 会立刻显示出来。
PROG_COMPLEX = r"""
#include "runtime/common.h"
#include <cstdio>

int main() {
    f2c::fstring<8> tag;
    f2c::read(5), tag;                 // 先吃掉标记行，确认起点
    // 用 f2c::arr + f2c::ido —— 与真实生成代码逐字一致。
    // 若写成 `f2c_c8 a[3]` 会走 operator,(T(&)[N])，那是**另一条**重载，
    // 测不到语料实际使用的标量路径（这正是"样本必须穿过代码路径"）。
    f2c::arr<f2c_c8> a(3);
    f2c::read(5), f2c::ido(1, 3, [&](f2c_i4 i) -> decltype(auto){ return a[(i - 1)]; });
    // 再读一个标记：只有把三条复数记录都消费干净，这里才会拿到第二行标记。
    f2c::fstring<8> tail;
    f2c::read(5), tail;
    std::printf("a1=%.8g,%.8g\n", (double)a(1).r, (double)a(1).i);
    std::printf("a2=%.8g,%.8g\n", (double)a(2).r, (double)a(2).i);
    std::printf("a3=%.8g,%.8g\n", (double)a(3).r, (double)a(3).i);
    // fstring 是空格填充的定长串，直接打印会带上尾部空格 —— 去掉再报。
    std::string _t(tail.data(), tail.capacity());
    while (!_t.empty() && _t.back() == ' ') _t.pop_back();
    std::printf("tail=%s\n", _t.c_str());
    return 0;
}
"""

# 刻意写成 ced.in 的原始形状（每记录一个复数，`( ` 与 `, ` 是独立 token）。
STDIN_COMPLEX = "START\n( 1.0000E+00, 0.0000E+00)\n( 2.0000E+00, 3.0000E+00)\n( 0.0000E+00, 4.0000E+00)\nFINISH\n"


# ── 探针 2：EOF 与 was_eof() ──────────────────────────────────
PROG_EOF = r"""
#include "runtime/common.h"
#include <cstdio>

int main() {
    f2c_i4 n = -1, a = -1, b = -1;
    {
        auto r = f2c::read(5);
        r, n, a, b;
        // 第一次读：记录里只有 3 个整数，够用 → was_eof() 必须为假。
        std::printf("read1_eof=%d\n", (int)r.was_eof());
        std::printf("read1_n=%d\n", (int)n);
    }
    {
        auto r = f2c::read(5);
        r, n, a, b;
        // 第二次仍能读到值 → was_eof() 还必须为假。
        std::printf("read2_eof=%d\n", (int)r.was_eof());
    }
    {
        // 第三次：文件已耗尽 → was_eof() 必须为真，END= 才会生效。
        //
        // 这一次**必须**带 `END=`：R64 之后，"无 handler 的 READ 撞 EOF"
        // 会按 gfortran 语义终止进程（`Fortran runtime error: End of file`，
        // 退出码 2），进程都没了也就无从观察 was_eof()。要求 `END=` 才能
        // 观察，正是这条路径的真实契约 —— 见
        // tests/unit/test_unhandled_eof_terminates.py。
        auto r = f2c::read(5).end(99);
        r, n, a, b;
        std::printf("read3_eof=%d\n", (int)r.was_eof());
        if (r.was_eof()) std::printf("read3_end=1\n");
    }
    return 0;
}
"""


def _build_and_run(tmp_path: Path, prog: str, stdin_text: str, name: str):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    cpp = tmp_path / f"{name}.cpp"
    cpp.write_text(prog)
    exe = tmp_path / name
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, f"{name} 探针没编过：\n" + r.stderr[:2000]
    try:
        got = subprocess.run([str(exe)], input=stdin_text, capture_output=True,
                             text=True, timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail(f"{name} 探针没有返回（60s 超时）")
    return got


def _vals(stdout: str) -> dict:
    return dict(ln.split("=", 1) for ln in stdout.splitlines() if "=" in ln)


def test_complex_element_reads_both_components_and_consumes_the_record(tmp_path):
    """红线：`( r, i )` 要读出 r 与 i，且下一条记录从头开始。

    只吃一个 token 时：`a1` 会是 `(` 的字节按浮点解释的垃圾（实测
    `5.60519e-44`），并且 `tail` 永远拿不到 `FINISH`（流位置已错位）。
    """
    got = _build_and_run(tmp_path, PROG_COMPLEX, STDIN_COMPLEX, "cx")
    assert got.returncode == 0, got.stderr[:600]
    out = _vals(got.stdout)

    assert out.get("tail") == "FINISH", (
        "复数读取没有把整条记录消费干净 —— 流位置错位，下一条记录读不到了。\n"
        f"  tail={out.get('tail')!r}（期望 'FINISH'）\n"
        f"  a1={out.get('a1')!r}  ← 若像 5.6e-44 就是 '(' 的字节被当成浮点")
    assert out.get("a1") == "1,0", f"a1 读错了：{out.get('a1')!r}（期望 '1,0'）"
    assert out.get("a2") == "2,3", f"a2 读错了：{out.get('a2')!r}（期望 '2,3'）"
    assert out.get("a3") == "0,4", f"a3 读错了：{out.get('a3')!r}（期望 '0,4'）"


def test_list_directed_read_sets_eof_so_end_branch_can_fire(tmp_path):
    """红线：EOF 时 `was_eof()` 必须为真；合法读取时不许为真。

    输入刻意给**两条**记录：第一条读完时流不在文件尾，`was_eof()` 必须是假
    ——否则每次正常 READ 都会误跳 END= 分支（那就比原来更坏）。
    第二条撞 EOF 时必须为真，`END=` 才会生效。
    """
    got = _build_and_run(tmp_path, PROG_EOF, "  5   3   7\n  9   8   6\n", "eof")
    assert got.returncode == 0, got.stderr[:600]
    out = _vals(got.stdout)

    assert out.get("read1_eof") == "0", (
        "读到合法值（且流未到文件尾）时 was_eof() 就是真了 —— "
        "正常的 READ 会误跳 END= 分支")
    assert out.get("read2_eof") == "0", (
        "第二条记录读完就报 EOF —— 那会让正常读取少读一条")
    assert out.get("read3_eof") == "1", (
        "EOF 时 was_eof() 仍为假 —— `READ(u,*,END=n)` 永远不会跳转。\n"
        "  列表制导分支从不为成员 end_of_file 赋值（析构里那个是局部变量），\n"
        "  而 was_eof() 读的正是成员。")


def test_the_corpus_record_shape_is_the_one_the_driver_uses(tmp_path):
    """真实语料：`ced.in` 里的复数记录**一条只有一个复数值**。

    这是本修复的前提：若语料里一条记录放多个复数，症状机制就不成立。
    `5 3 0` 这种表头在文件里出现多次（各段都有），所以只按**形状**断言，
    不去锚定某一段。
    """
    fin = ROOT / "benchmarks" / "lapack" / "TESTING" / "ced.in"
    if not fin.exists():
        pytest.skip("needs the reference-LAPACK sources")
    lines = fin.read_text().splitlines()

    rows = [ln.strip() for ln in lines if ln.strip().startswith("(")]
    assert len(rows) >= 100, (
        f"ced.in 里以 '(' 开头的记录太少（{len(rows)}），语料形状可能变了")

    bad = []
    for s in rows:
        if not (s.endswith(")") and "," in s):
            bad.append(s)
            continue
        # 关键：「( 」与「, 」是各自独立的 token —— 一个元素 ≠ 一个 token。
        toks = s.replace("(", " ( ").replace(")", " ) ").replace(",", " , ").split()
        if len(toks) < 2:
            bad.append(s)
    assert not bad, (
        "存在只含一个 token 的复数记录，本修复的前提不成立：\n  "
        + "\n  ".join(bad[:5]))
