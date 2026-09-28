"""runtime 数组契约由 C++ 探针直接验证。

## 为什么是 C++ 探针,不是 Fortran 用例

`f2c::arr` 的 C++ 接口(`operator()`/`operator[]`/`operator&`/`data()`/
`sum`/`dot_product`/`matmul`/`transpose`/`write`)平时只被**生成码**间接
使用。语料覆盖不到的接口面,生成码也就覆盖不到 —— 而换掉数组的存储
(这次是把 Eigen 换成 `std::vector`)改的正是这一层。

`tests/runtime_array_contract.cpp` 直接断言这层接口。它 2026-06-19 起
就编不过(引用已改名的 `f2c_integer`、把 `arr<T,rows,cols>` 当秩用),且
**从未接过任何构建**:`tests/CMakeLists.txt` 只 glob `.f/.f90`,
`pytest.ini` 的 `testpaths` 只收 Python。所以它是一个"存在但从不运行"的
检查 —— 等于没有。

## 这个测试钉什么

1. 探针**能编译**、**能运行**、且**真的通过了全部断言**(53 条)。
2. 它输出的通过计数 > 0 —— 一个 0/0 的"全通过"不是通过。

判据用编译+运行的退出码,不看源码文本:断言是否还在,由探针自己报告。
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_PROBE = _ROOT / "tests" / "runtime_array_contract.cpp"


def _build_and_run(tmp_path: Path) -> tuple[int, str, str]:
    exe = tmp_path / "runtime_array_contract"
    build = subprocess.run(
        ["g++", "-std=c++17", "-O1", f"-I{_ROOT / 'src'}",
         str(_PROBE), "-o", str(exe)],
        capture_output=True, text=True, timeout=600)
    if build.returncode != 0:
        return build.returncode, build.stdout, build.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=300)
    return run.returncode, run.stdout, run.stderr


def test_the_runtime_array_contract_probe_passes(tmp_path):
    """探针必须编译、运行、且退出码为 0(即全部断言通过)。"""
    rc, out, err = _build_and_run(tmp_path)

    assert rc == 0, (
        "runtime 数组契约探针失败。它直接断言 f2c::arr 的 C++ 接口 —— "
        "数组存储或接口改动只要漏了这里,生成码的用例不一定能发现。\n"
        f"--- stdout ---\n{out[-2000:]}\n--- stderr ---\n{err[-2000:]}")


def test_the_probe_actually_asserted_something(tmp_path):
    """反向:0/0 的"全通过"不是通过。

    探针自己报告"N/N tests passed";若它一条断言都没跑(例如断言被删光、
    或 main 提前 return),退出码同样是 0,与前一条不可区分。
    """
    rc, out, err = _build_and_run(tmp_path)
    assert rc == 0, f"probe failed, see the other test\n{out[-800:]}{err[-800:]}"

    m = re.search(r"=====\s*(\d+)/(\d+) tests passed\s*=====", out)
    assert m, f"探针未报告断言计数,输出格式已变:\n{out[-800:]}"
    passed, total = int(m.group(1)), int(m.group(2))
    assert total > 0, "探针跑了 0 条断言 —— 这个检查对接口改动零信息量"
    assert passed == total, f"{passed}/{total} 条断言通过,而非全部"
