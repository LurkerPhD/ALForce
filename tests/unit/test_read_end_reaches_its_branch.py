"""`READ(…, END=…)` 必须真的走到那条分支 —— 端到端钉住 emitter↔运行期的契约。

### 为什么单看运行期不够（本文件就是为这次回归建的）

R64 让运行期在"无 handler 的 READ 撞 EOF"时按 gfortran 语义终止进程：

```
Fortran runtime error: End of file        (退出码 2)
```

判据是 `read_builder` 的 `end_label`/`err_label`/`iostat_ptr` 三个状态。问题在于
**emitter 从不把 `END=` 写进 chain** —— 它只在读之后发一句
`if (_f2c_r.was_eof()) goto label_N`。于是运行期看到的 `end_label` 恒为 0，
把**每一条**带 `END=` 的 READ 都当成无 handler，直接 `exit(2)`：

```
tests/e2e_single/read_end.f      → 期望 "OK"，实际进程以 2 退出
```

门禁 TEST 1 因此从 0 DIFF 变成 **18 DIFF**（`read_end` / `read_end_empty` /
`read_end_err` / `rewind` / `data_10` × 4 配置）。

单元测试当时是绿的，因为既有断言只查 `goto label_10`，**没有一条**把带 `END=`
的 Fortran 真跑一遍。本文件补的就是这条：转换 → 编译 → 运行 → 看输出。

（`data_10.f` 不在本文件范围内：它没有任何 READ，是 DATA 隐含 DO 的另一个
既有缺陷，与 emitter 无关。）

本文件断言：
1. `READ(…, END=n)` 撞 EOF **不终止**，走 END 分支；
2. `READ(…, IOSTAT=ios)` 撞 EOF **不终止**，由调用方判断；
3. 反向红线：**没有** handler 时仍然终止（否则 CGET36 那类循环会复活）。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 每条程序都从一条**空文件**上读 —— 第一次 READ 就撞 EOF。
# END= 用固定标签；IOSTAT= 的调用方自己看状态。
_WITH_END = """\
      program prog
      integer n
      n = -1
      open(10, file='t_eof_tmp', status='unknown')
      close(10)
      open(10, file='t_eof_tmp')
      read(10, *, end=10) n
      write(6, '(a)') 'NO_BRANCH'
      goto 20
   10 write(6, '(a)') 'END_BRANCH'
   20 continue
      end
"""

_WITH_IOSTAT = """\
      program prog
      integer n, ios
      n = -1
      ios = 999
      open(10, file='t_eof_tmp', status='unknown')
      close(10)
      open(10, file='t_eof_tmp')
      read(10, *, iostat=ios) n
      if (ios .lt. 0) then
        write(6, '(a)') 'IOSTAT_NEG'
      else
        write(6, '(a)') 'IOSTAT_OTHER'
      end if
      end
"""

# 反向红线：没有 handler —— 必须终止，且不再往下执行。
_NO_HANDLER = """\
      program prog
      integer n
      n = -1
      open(10, file='t_eof_tmp', status='unknown')
      close(10)
      open(10, file='t_eof_tmp')
      read(10, *) n
      write(6, '(a)') 'AFTER_READ'
      end
"""


def _build_and_run(tmp_path: Path, text: str, name: str):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    (src / f"{name}.f").write_text(text)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "-o", str(out)],
        capture_output=True, text=True, timeout=900)
    cpps = list(out.glob(f"**/{name}.cpp"))
    assert cpps, ("no .cpp emitted:\n"
                  + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    exe = tmp_path / name
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(out), "-I", str(ROOT / "src"),
         str(cpps[0]), "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, f"{name} 没编过：\n" + r.stderr[:2000]
    return subprocess.run([str(exe)], capture_output=True, text=True,
                          timeout=60, cwd=str(tmp_path))


def test_end_label_reaches_its_branch(tmp_path):
    """红线：`READ(…,END=n)` 撞 EOF 必须走 END 分支，而不是终止进程。

    回归现场：emitter 不发 `.end(N)`，运行期把它当成无 handler → `exit(2)`，
    输出里连 `END_BRANCH` 都没有。
    """
    got = _build_and_run(tmp_path, _WITH_END, "with_end")
    assert got.returncode == 0, (
        "带 `END=` 的 READ 撞 EOF 竟然以非零退出 —— 运行期把它当成无 handler，"
        "在它自己的 END 分支能跑之前就终止了。\n"
        f"  rc={got.returncode}\n  stdout={got.stdout[:300]!r}\n"
        f"  stderr={got.stderr[:300]!r}")
    assert "END_BRANCH" in got.stdout, (
        f"`END=` 分支没跑到：{got.stdout[:300]!r}")
    assert "NO_BRANCH" not in got.stdout, (
        "撞 EOF 后还继续往下执行了 —— END= 没有生效")


def test_iostat_is_left_to_the_caller(tmp_path):
    """红线：请求了 `IOSTAT=` 就由调用方判断，运行期不许终止。"""
    got = _build_and_run(tmp_path, _WITH_IOSTAT, "with_iostat")
    assert got.returncode == 0, (
        f"带 `IOSTAT=` 的 READ 撞 EOF 竟以非零退出：rc={got.returncode}\n"
        f"stderr={got.stderr[:300]!r}")
    # gfortran: EOF -> iostat < 0
    assert "IOSTAT_NEG" in got.stdout, (
        f"EOF 的 IOSTAT 应为负：{got.stdout[:300]!r}")


def test_the_no_handler_case_still_terminates(tmp_path):
    """反向红线：**没有** handler 时必须终止（R64 的契约不许被这轮改坏）。

    这条是本文件的对偶：修 `END=` 时最容易顺手把 R64 一起废掉，
    那会让 CGET36 那类"靠 EOF 退出"的驱动重新变成死循环。
    """
    got = _build_and_run(tmp_path, _NO_HANDLER, "no_handler")
    assert got.returncode != 0, (
        "无 handler 的 READ 撞 EOF 没有终止 —— R64 的契约被改坏了。\n"
        f"  stdout={got.stdout[:300]!r}")
    assert "AFTER_READ" not in got.stdout, (
        "READ 之后还继续执行了 —— 应当在 EOF 处终止")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
