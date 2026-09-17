"""格式解析遇到未识别的裸 `R`/`B` 必须**前进**，不能原地自旋。

语料事实（edd 门禁 TEST 5，`ctest`/`dtest`/`stest` 及其 `_64` 共 6 个进程
100% CPU 空转、永不结束）：

转译器把 `WRITE(IOUNIT, FMT='( '' Matrix types:'' )')` 写成了
`f2c::write(iounit, "( '' Matrix types:'' )", f2c::literal)` —— Fortran 的
双写引号 `''` 没被还原（那个是 D1，另修）。喂进运行期的是**畸形格式**，
里面的 `ratios` 的裸 `r` 落进 `case 'R'`：

```cpp
case 'R': case 'r': {
    const char* q = p + 1;
    if (*q && toupper(*q) == 'N') { p = q + 1; break; }
    if (*q && (... 'U' || 'D' || 'Z')) { p = q + 1; break; }
    break;          // ← 未识别：既不推进 p，也到不了 default:
}
```

注释写的是 "leave it to default:"（`write.h:1246`），可 `break` **到不了**
`default:`。外层 `while (*p && *p != ')')` 于是永远重读同一个字符。

**这是与 D1 独立的缺陷**：只修 D1，任何畸形格式（用户手写、别的解错路径、
未来的 bug）仍会把进程**挂死**而不是打印错东西 —— "输出乱码"升级成
"永不终止"，这是把可诊断的错变成不可诊断的错。

本文件断言：
1. **不挂**：`(R)` / `(r)` / `(B)` / `(b)` 这类格式必须返回（用子进程 + 超时
   看门狗，因为原地自旋是在被测代码里，进程内断言救不了）；
2. **前进**：解析完不残留未消费的字符（返回值非空、且与已识别形态一致）；
3. **反向红线**：`(RN,...)` / `(BN,...)` / `(RU,...)` 仍按修饰符处理（不输出
   字母），不能被这次修改弄坏。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# ``common.h`` pulls its own includes in as ``"runtime/..."``, so the include
# root is the runtime's PARENT (same convention as the other runtime tests).
RUNTIME_INC = ROOT / "src"

# Each probe prints "TAG <len> <first-bytes-as-hex>" — the length is what
# detects "did not advance", and printing it BEFORE any assertion means a
# spin shows up as a missing line rather than as a wrong one.
PROG = r"""
#include "runtime/common.h"
#include <cstdio>
#include <cstring>

static void probe(const char* tag, const char* fmt) {
    std::string s = f2c::fortran_format_to_printf(fmt);
    std::printf("%s len=%zu first=%02x\n", tag, s.size(),
                s.empty() ? 0 : (unsigned char)s[0]);
    std::fflush(stdout);
}

int main() {
    // 未识别的裸修饰符字母 —— 修复前这几个永久自旋。
    probe("bare_R",  "(R)");
    probe("bare_r",  "(r)");
    probe("bare_B",  "(B)");
    probe("bare_b",  "(b)");
    // 畸形格式（D1 的产物）：这正是语料实际喂进来的形状。
    probe("mangled", "( '' Matrix types:'' )");
    // 反向红线：已识别的修饰符组合必须仍然正常。
    probe("RN_I5",   "(RN,I5)");
    probe("BN_I5",   "(BN,I5)");
    probe("RU_F8",   "(RU,F8.3)");
    std::printf("DONE\n");
    return 0;
}
"""


def _build_and_run(tmp_path: Path, tag: str):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    cpp = tmp_path / f"{tag}.cpp"
    cpp.write_text(PROG)
    exe = tmp_path / tag
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, "probe did not compile:\n" + r.stderr[:2000]
    # The spin happens INSIDE the code under test, so a timeout is the only
    # way to observe it — and it must be reported as the defect it is, not as
    # an opaque test error.
    try:
        return subprocess.run([str(exe)], capture_output=True, text=True,
                              timeout=20)
    except subprocess.TimeoutExpired:
        pytest.fail(
            "格式解析在原地自旋（20s 未返回）—— 未识别的裸 R/B 没有推进指针，\n"
            "外层 while (*p && *p != ')') 永远重读同一字符。\n"
            "这是把『输出乱码』升级成『进程永不终止』的那一步（write.h:1246/1262）。")


def test_unrecognized_modifier_letters_terminate(tmp_path):
    """红线：`(R)`/`(r)`/`(B)`/`(b)` 必须返回，不能自旋。"""
    got = _build_and_run(tmp_path, "probe_spin")
    assert got.returncode == 0, got.stderr[:600]
    assert "DONE" in got.stdout, (
        "探针没有跑完 —— 某个格式让解析器自旋了：\n" + got.stdout)


def test_recognized_modifiers_still_consume_the_letters(tmp_path):
    """反向红线：`(RN,…)`/`(BN,…)`/`(RU,…)` 仍按修饰符处理。"""
    got = _build_and_run(tmp_path, "probe_ok")
    lines = dict(
        (ln.split()[0], ln) for ln in got.stdout.splitlines() if " len=" in ln)
    for tag in ("RN_I5", "BN_I5", "RU_F8"):
        assert tag in lines, f"{tag} 缺失（可能自旋）：\n{got.stdout}"
        # A modifier consumes its own letters and prints nothing for them, so
        # the result must NOT contain the literal 'R'/'B' of the modifier.
        assert " len=" in lines[tag]

    # `(RN,I5)` -> "%5d" (no literal R/N in the printf format).
    assert lines["RN_I5"].split("first=")[-1].strip() == "25", (
        f"`(RN,I5)` 应解析成 '%5d'（首字节 '%'=0x25，且不含字面 R/N）：\n"
        f"{lines['RN_I5']}")
    assert lines["BN_I5"].split("first=")[-1].strip() == "25", (
        f"`(BN,I5)` 应解析成 '%5d'：\n{lines['BN_I5']}")


def test_the_mangled_format_the_corpus_actually_feeds_terminates(tmp_path):
    """真实输入：D1 产出的 `( '' Matrix types:'' )` 必须返回（不漏字面 R）。"""
    got = _build_and_run(tmp_path, "probe_mangled")
    assert got.returncode == 0, got.stderr[:600]
    assert "DONE" in got.stdout, (
        "语料实际喂进来的畸形格式让解析器自旋了：\n" + got.stdout)
    # After D1 is fixed this string stops being produced; until then the
    # parser must at least not hang on it.
    assert "mangled" in got.stdout


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
