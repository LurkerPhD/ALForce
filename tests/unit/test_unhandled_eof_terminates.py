"""无 `END=`/`ERR=`/`IOSTAT=` 的 READ 撞 EOF 必须**终止**，不是留下陈旧值。

语料事实（edd 门禁 TEST 5，`cec`/`zec` 写出 **2.5–2.7 GB** 并拖垮 ctest）：

`benchmarks/lapack/TESTING/EIG/cget36.f:135`（`cget38` 同）:

```fortran
   10 CONTINUE
      READ( NIN, FMT = * )N, IFST, ILST       ← 没有 END=
      IF( N.EQ.0 ) RETURN
      ...
      GO TO 10
```

它的终止**不靠** `N=0` 哨兵（那是别的段的约定），而靠"输入耗尽时 READ 报错
并终止程序"。gfortran 实测：

```
Fortran runtime error: End of file     (退出码 2)
```

而运行期在 EOF 时只 `iostat = -1` 就返回了，**不终止**。于是：
`N` 保持上一轮的值 → `IF (N.EQ.0) RETURN` 永不成立 → 驱动反复重读已耗尽的
输入 → 每次经 `CTRSEN`→`XERBLA` 打两行 → **2.7 GB 输出**（实测
`cec.out` 2.5G / `cec_64.out` 2.7G / `zec.out` 2.4G / `zec_64.out` 2.5G），
最终 ctest 自己 `std::bad_alloc` 崩溃 → benchmark 拿不到汇总行 →
报 "no tests ran"。

这条路径**只有 R60 把复数矩阵读取修对之后才走得到** —— 在此之前
`cget36` 读到的矩阵是垃圾，输入流也早已错位，根本到不了耗尽那一步。

本文件断言：
1. **终止**：无 handler 的 READ 撞 EOF 必须让进程非零退出（gfortran 行为）；
2. **有 END= 时不终止**：给了 `END=` 就必须走那条分支继续跑；
3. **有 IOSTAT= 时不终止**：请求了状态变量就由调用方自己判断。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

# 三种形态各一个程序，其余完全相同 —— 只有"有没有 handler"这一处差别。
# 每条程序都读两次：第一次拿掉唯一一条记录，第二次必然撞 EOF。
# `end()`/`err()` 返回 read_builder&&，必须就地链式调用 —— 存进 `auto r` 再
# 调 `r.end(...)` 改的是临时对象，`r` 根本没拿到 handler。
_COMMON = """
#include "runtime/common.h"
#include <cstdio>
int main() {
    f2c_i4 n = -1, a = -1, b = -1;
    { auto r = f2c::read(5); r, n, a, b; }        // 第一条记录：成功
    std::printf("read1 n=%%d\\n", (int)n);
    %s
    std::printf("after_read n=%%d\\n", (int)n);
    return 0;
}
"""

PROG_UNHANDLED = _COMMON % "{ auto r = f2c::read(5); r, n, a, b; }"
PROG_END = _COMMON % ("{ auto r = f2c::read(5).end(77); r, n, a, b;\n"
                      "  if (r.was_eof()) { std::printf(\"END_BRANCH\\n\"); return 0; } }")
PROG_IOSTAT = _COMMON % ("{ f2c_i4 ios = 999; auto r = f2c::read(5); "
                         "r.iostat_ptr.bind(ios); r, n, a, b;\n"
                         "  std::printf(\"iostat=%d\\n\", (int)ios); }")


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
    return subprocess.run([str(exe)], input=stdin_text, capture_output=True,
                          text=True, timeout=60)


# 只给一条记录：读完它，下一次 READ 必然撞 EOF。
EMPTY_AFTER_ONE = "  1   2   3\n"


def test_unhandled_eof_terminates(tmp_path):
    """红线：没有 END=/ERR=/IOSTAT= 时，EOF 必须终止进程。

    gfortran 对同一形状给 `Fortran runtime error: End of file` 且非零退出。
    若不终止，`n` 保持陈旧值，靠 `IF (N.EQ.0)` 退出的驱动会无限重读。
    """
    got = _build_and_run(tmp_path, PROG_UNHANDLED, EMPTY_AFTER_ONE, "unh")
    assert got.returncode != 0, (
        "无 handler 的 READ 撞 EOF 竟然正常返回了 —— 驱动会无限重读输入。\n"
        f"  stdout={got.stdout[:300]!r}\n  stderr={got.stderr[:300]!r}")
    assert "after_read" not in got.stdout, (
        "READ 之后还继续执行了 —— 应当在 EOF 处终止")


def test_end_label_does_not_terminate(tmp_path):
    """反向红线：给了 `END=` 就必须走那条路继续跑，不许终止。"""
    got = _build_and_run(tmp_path, PROG_END, EMPTY_AFTER_ONE, "end")
    assert got.returncode == 0, (
        f"有 END= 时不该终止：rc={got.returncode}\n{got.stderr[:400]}")
    assert "END_BRANCH" in got.stdout, (
        f"有 END= 却没走 END 分支：{got.stdout[:300]!r}")


def test_iostat_does_not_terminate(tmp_path):
    """反向红线：请求了 `IOSTAT=` 就由调用方判断，运行期不许终止。"""
    got = _build_and_run(tmp_path, PROG_IOSTAT, EMPTY_AFTER_ONE, "ios")
    assert got.returncode == 0, (
        f"有 IOSTAT= 时不该终止：rc={got.returncode}\n{got.stderr[:400]}")
    assert "iostat=" in got.stdout, f"{got.stdout[:300]!r}"
    # gfortran: EOF -> iostat < 0
    val = int(got.stdout.split("iostat=")[1].split()[0])
    assert val < 0, f"EOF 的 IOSTAT 应为负，实测 {val}"
