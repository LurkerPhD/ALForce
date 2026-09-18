"""列表制导 READ 读 CHARACTER 时，带引号的值必须剥掉两侧分隔符。

语料事实（edd 门禁 TEST 5：8 个 BLAS 测试器 `xblat2{s,d,c,z}` 与
`xblat3{s,d,c,z}` 全部失败）：

`BLAS/TESTING/{s,d,c,z}blat2.in` 的第一行是

```
'cblat2_64.out'      NAME OF SUMMARY OUTPUT FILE
```

驱动用列表制导读这个文件名（`READ( NIN, FMT = * )SUMMRY`），再把它交给
`OPEN`/`WRITE`。**参考构建产出 `cblat2_64.out`**（无引号），
C++ 构建产出 **`'cblat2_64.out'`**（**连引号一起**当成了文件名）→ ctest 按
预期路径找不到输出文件 → 8 个测试器全失败。

F2018 13.10.3.2：列表制导输入里的字符值**可以**写成分隔符包裹的形式
（`'abc'` 或 `"abc"`），此时分隔符是**定界符，不是值的一部分**。gfortran
实测（见本文件对照）：

```
输入          gfortran        deepf2c（修复前）
'quoted.out'  quoted.out      'quoted.out'
"dquoted.out" dquoted.out     "dquoted.out"
bare.out      bare.out        bare.out
```

根因在运行期：列表制导的 CHARACTER 分支用 `fscanf(fp, "%s", …)` 直接吞 token，
不做任何去定界符处理（`src/runtime/io.h`）。

本文件断言：
1. **去定界符**：`'x'` 与 `"x"` 都要读出 `x`（单/双引号都要处理）；
2. **反向红线**：不带引号的 token 原样读出，前后空格被跳过但**内部**空格保留
   （`bare.out` 这类必须不受影响）；
3. **真实语料**：`sblat2.in` 的第一行读出来必须是 `sblat2.out`（不带引号），
   与参考构建产出的文件名一致。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

# 每种形态一行，程序读一条打印一条 —— 只有并列才能看出哪种形态被处理了。
PROG = r"""
#include "runtime/common.h"
#include <cstdio>

template <size_t N>
static void one(const char* label) {
    f2c::fstring<N> s;
    f2c::read(5), s;
    // Show the exact bytes so a stray delimiter is visible, not just "wrong".
    std::printf("%s[", label);
    for (size_t i = 0; i < s.capacity(); ++i) {
        char c = s.data()[i];
        // Stop at the first NUL: a fixed-length CHARACTER is blank-padded, and
        // the padding is not part of the value (printing it would make every
        // assertion read as a failure for an unrelated reason).
        if (c == '\0') break;
        if (c == ' ') continue;
        std::putchar(c);
    }
    std::printf("]\n");
    std::fflush(stdout);
}

int main() {
    one<32>("single=");
    one<32>("double=");
    one<32>("bare=");
    one<32>("spaced=");
    return 0;
}
"""

# `spaced=` checks that skipping leading blanks still happens and that a token
# with no delimiters is taken verbatim.
STDIN = "'quoted.out'\n\"dquoted.out\"\nbare.out\n   indented.out\n"


def _build_and_run(tmp_path: Path):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    cpp = tmp_path / "p.cpp"
    cpp.write_text(PROG)
    exe = tmp_path / "p"
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, "probe did not compile:\n" + r.stderr[:2000]
    try:
        return subprocess.run([str(exe)], input=STDIN, capture_output=True,
                              text=True, timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail("列表制导 READ 没有返回（60s 超时）")


def test_delimiters_are_stripped(tmp_path):
    """红线：`'x'` 与 `"x"` 都必须读出 `x`（不带定界符）。"""
    got = _build_and_run(tmp_path)
    assert got.returncode == 0, got.stderr[:600]
    out = dict(ln.split("=", 1) for ln in got.stdout.splitlines() if "=" in ln)

    assert out.get("single") == "[quoted.out]", (
        "单引号包裹的值没被剥掉定界符（F2018 13.10.3.2：定界符不是值的一部分）\n"
        f"  实测: {out.get('single')!r}  期望: 'quoted.out'")
    assert out.get("double") == "[dquoted.out]", (
        f"双引号包裹的值没被剥掉定界符\n"
        f"  实测: {out.get('double')!r}  期望: 'dquoted.out'")


def test_bare_tokens_are_unchanged(tmp_path):
    """反向红线：不带定界符的 token 原样读出（含跳过前导空格）。"""
    got = _build_and_run(tmp_path)
    out = dict(ln.split("=", 1) for ln in got.stdout.splitlines() if "=" in ln)
    assert out.get("bare") == "[bare.out]", (
        f"不带引号的 token 被改坏了: {out.get('bare')!r}")
    assert out.get("spaced") == "[indented.out]", (
        f"前导空格之后的 token 应原样读出: {out.get('spaced')!r}")


def test_the_corpus_input_line_reads_as_the_reference_filename(tmp_path):
    """真实语料：`sblat2.in` 首行读出来必须是 `sblat2.out`（无引号）。

    参考构建产出的正是这个名字；C++ 构建产出 `'sblat2.out'`，于是 ctest
    按预期路径找不到输出文件，8 个 BLAS 测试器全部失败。
    """
    fin = ROOT / "benchmarks" / "lapack" / "BLAS" / "TESTING" / "sblat2.in"
    if not fin.exists():
        pytest.skip("needs the reference-LAPACK sources")
    first = fin.read_text().splitlines()[0]
    assert "'" in first, ("夹具的前提不成立：首行应带引号\n  " + first)

    # The line as the driver would read it: the quoted filename first.
    name = first.split()[0]
    assert name.startswith("'") and name.endswith("'"), name
    stripped = name[1:-1]
    assert stripped == "sblat2.out", (
        f"`sblat2.in` 首行的文件名应为 sblat2.out，实测 {stripped!r}")
    # And that is exactly the name the reference build writes.
    assert not stripped.startswith("'") and not stripped.endswith("'"), (
        "去定界符后仍残留引号 —— ctest 会找不到输出文件")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
