r"""列表读取必须**丢弃当前记录剩余部分** —— 每个 READ 语句吃一整条记录。

语料现场（eddO/eddP 的 benchmark 挂起，`TESTING/sec.out` 无界写出 ~4GB/分钟）：

```
MAIN → schkee_ → schkec_ → sget40_ → sgemm_
```

`sget40` 的循环靠读到哨兵 `0 0 0` 退出，但永远读不到，于是把整个 `sec.in`
吃完后在 EOF 处空转。用 gdb 断在 `sget40` 上实测：**190 万次迭代、
N 恒为 3、`ftell` 冻结在文件末尾**。

**根因是 Fortran 的一条基础读取语义**：`READ(u,*)` 的输入列表被满足后，
**当前记录的剩余部分被丢弃**，下一条 READ 从**下一条记录**开始
（F2018 12.6.4.2；这也正是驱动里 `READ(u,*) N` 不会把 `,IFST,ILST` 留给
下一条语句的原因）。

受控实测（三条 `READ(5,*) x`，输入三条记录 `1 2 3` / `4 5 6` / `7 8 9`）：

```
gfortran: R 1 4 7     ← 每条 READ 消费一整条记录
deepf2c:  R 1 2 3     ← 修复前：只取下一个 token，剩余留在了流里
```

`sec.in` 的读取循环正是这种形状，本文件把它**内联成最小复现**：每个案例用
`READ( NIN, FMT = * )N`（`sget37.f:170`）从一条**三数记录**（`sec.in` 的
`   8   7   2`）起头，随后 `READ( NIN, FMT = * )( TMP( I, J ), J = 1, N )`
（`sget36.f:147`）按 N 个 token 读矩阵行，最后以 `0 0 0` 哨兵收尾。残留字段
使后续所有读取错位，循环于是跳过哨兵、把文件吃完。

**为什么断言打在运行期上**：根因在 `src/runtime/io.h` 的列表制导分支，
转换器只负责把 `READ(5,*) x` 译成 `f2c::read(5), x;`。所以本文件的三个夹具
都是**直接对着 `src/runtime/` 头文件编译的小 C++ 探针**（见
`test_list_directed_char_delimiters.py` 的同款写法），喂 stdin、断言运行期
自己的 stdout —— 不经转换器、不读语料、不需要 gfortran。

本文件断言：
1. **受控对照**：四条单值 READ 各自取下一条记录的**第一个**值
   （三条记录 `1 2 3`/`4 5 6`/`7 8 9`/`10 11 12` → `R 1 4 7 10`，即上面
   gfortran 实测的那一列；修复前是 `R 1 2 3 4`）；
2. **反向红线**：一条 READ 读**满**整条记录时不受影响（不许多消费一条记录）；
3. **语料形状**：`sec.in` 那个读取循环（三数记录起头 + `0 0 0` 哨兵）必须
   终止、案例数正确、矩阵行读到的正是每行自己的三个数。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

# 每条 READ 只要一个值，记录里各有三个 —— 残留字段会让下一条 READ 读错。
# 修复前实测 `R 1 2 3 4`（连着取 token），gfortran 实测 `R 1 4 7 10`。
SINGLE_VALUE_PROG = """\
#include "runtime/common.h"
#include <cstdio>

int main() {
    int a = -1, b = -1, c = -1, d = -1;
    f2c::read(5), a;
    f2c::read(5), b;
    f2c::read(5), c;
    f2c::read(5), d;
    std::printf("R %d %d %d %d\\n", a, b, c, d);
    return 0;
}
"""

# 三条记录，每条三个数；每条 READ 只取一个值 → 必须得到每条的**第一个**值。
SINGLE_VALUE_IN = "1 2 3\n4 5 6\n7 8 9\n10 11 12\n"

# 反向红线：每条 READ 正好读满一条记录 —— 不得多跳一条。
FULL_PROG = """\
#include "runtime/common.h"
#include <cstdio>

int main() {
    int a = -1, b = -1, c = -1, d = -1, e = -1, f = -1;
    f2c::read(5), a, b, c;
    f2c::read(5), d, e, f;
    std::printf("R %d %d %d %d %d %d\\n", a, b, c, d, e, f);
    return 0;
}
"""

FULL_IN = "1 2 3\n4 5 6\n"

# `sec.in` 的读取循环，缩到一个案例：三数记录起头、N=3 的矩阵行、`0 0 0`
# 哨兵。修复前第一个案例的矩阵行读到 `1 3 1`（起头记录剩下的 `1 3` 漏进了
# 下一行），循环再起头时 n 变成 8 而不是 0。
SEC_PROG = """\
#include "runtime/common.h"
#include <cstdio>

int main() {
    long cases = 0, iters = 0;
    for (;;) {
        // Bounded so a stream that never reaches the sentinel reports SPIN
        // instead of hanging the probe.
        if (++iters > 64) { std::printf("SPIN iters=%ld\\n", iters); return 0; }
        int n = -1;
        f2c::read(5), n;                    // sget37.f:170  READ( NIN, FMT = * )N
        if (n == 0) break;                  // the `0 0 0` sentinel
        if (n != 3) { std::printf("FIXTURE n=%d\\n", n); return 0; }
        ++cases;
        for (int i = 0; i < n; ++i) {
            double a = -1, b = -1, c = -1;
            // sget36.f:147  READ( NIN, FMT = * )( TMP( I, J ), J = 1, N )
            f2c::read(5), a, b, c;
            std::printf("row %d %.0f %.0f %.0f\\n", i, a, b, c);
        }
    }
    std::printf("DONE cases=%ld\\n", cases);
    return 0;
}
"""

# `3 1 3` is the header record (N, IFST, ILST — `sec.in` writes `   8   7   2`),
# read with a ONE-item list; the three `1 2 3`-shaped records are the matrix
# rows, read with a THREE-item list.  Only the header is over-wide for its list.
SEC_IN = "3 1 3\n1 2 3\n4 5 6\n7 8 9\n0 0 0\n"


def _probe(tmp_path: Path, name: str, program: str, stdin: str):
    """Compile `program` against `src/runtime/` and run it on `stdin`."""
    cpp = tmp_path / f"{name}.cpp"
    cpp.write_text(program)
    exe = tmp_path / name
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600, cwd=str(tmp_path))
    assert r.returncode == 0, "探针没有编译通过：\n" + r.stderr[:2000]
    try:
        return subprocess.run([str(exe)], input=stdin, capture_output=True,
                              text=True, timeout=60, cwd=str(tmp_path))
    except subprocess.TimeoutExpired:
        pytest.fail("列表制导 READ 没有返回（60s 超时）—— 读取错位导致空转")


def _assert_output(r, want_tokens: str, why: str):
    """Common gate: the probe must exit cleanly and print something, then match.

    A crashed probe prints nothing, and two empty outputs compare equal — the
    equality would then be a pass for entirely the wrong reason, so the empty
    case is rejected before any comparison.
    """
    assert r.returncode == 0, (
        f"探针没有正常退出（rc={r.returncode}）。{why}\n{r.stderr[:800]}")
    got = r.stdout.split()
    assert got, (
        "探针没有任何输出 —— 崩溃的探针两边都是空输出，空相等不是通过。"
        f"{why}\nrc={r.returncode}\n{r.stderr[:800]}")
    assert got == want_tokens.split(), (
        f"{why}\n  实测 {r.stdout!r}\n  期望 {want_tokens!r}")


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_single_value_reads_consume_whole_records(tmp_path):
    """四条 `READ(5,*) x`、四条记录 → 必须得到每条的**第一个**值。

    gfortran 在同一夹具上实测 `R 1 4 7 10`；修复前实测 `R 1 2 3 4` ——
    只取下一个 token，把记录的剩余部分留在了流里。
    """
    got = _probe(tmp_path, "discard", SINGLE_VALUE_PROG, SINGLE_VALUE_IN)
    _assert_output(
        got, "R 1 4 7 10",
        "列表读取没有丢弃当前记录的剩余部分（F2018 12.6.4.2）：每条 READ "
        "应从下一条记录开始，取到的应是每条的**第一个**值。")


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_a_read_that_fills_the_record_does_not_skip_one(tmp_path):
    """反向红线：读满整条记录的 READ 不得再跳过一条记录。

    这里输入列表与记录**等宽**（三条记录、每条三个数、列表三项），读取已经
    停在换行处，丢弃动作无事可做 —— 多跳一条会把 `4 5 6` 整个吞掉。
    """
    got = _probe(tmp_path, "fullrec", FULL_PROG, FULL_IN)
    _assert_output(
        got, "R 1 2 3 4 5 6",
        "读满一条记录后多消费了一条记录：列表与记录等宽时，读取已经停在"
        "换行处，不得再跳过下一条记录。")


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_the_sec_read_loop_keeps_its_records_aligned(tmp_path):
    """语料形状：`sec.in` 的读取循环必须终止、案例数正确、矩阵行不错位。

    内联夹具是 `sec.in` 那个循环的最小复现，行为与语料**逐点相同**：

    * 起头 `READ( NIN, FMT = * )N`（`sget37.f:170`）读一条**三数记录**
      （`sec.in` 的 `   8   7   2`），列表只有一项 —— 残留 `1 3` 若不丢弃，
      会漏进下一条矩阵行；
    * 矩阵行 `READ( NIN, FMT = * )( TMP( I, J ), J = 1, N )`
      （`sget36.f:147`）按 N 个 token 读，与记录等宽；
    * 以 `0 0 0` 哨兵收尾。

    修复前实测：矩阵行读到 `row 0 1 3 1` / `row 1 2 3 4` / `row 2 5 6 7`，
    循环再起头时 `n` 变成 8（`FIXTURE n=8`）而不是哨兵的 0 —— 这就是
    `sec` 把整个 `sec.in` 吃完后空转的形状。
    """
    got = _probe(tmp_path, "secshape", SEC_PROG, SEC_IN)
    _assert_output(
        got, "row 0 1 2 3 row 1 4 5 6 row 2 7 8 9 DONE cases=1",
        "读取错位：起头记录（三数、列表一项）的剩余字段漏进了下一条 READ，"
        "矩阵行读到的是别的记录的第一个 token，循环于是读不到 `0 0 0` 哨兵。")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
