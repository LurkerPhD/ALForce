"""同名单元共存时，kind 必须取自**该单元自己**的声明。

LAPACK 在一个目录里放四个同名程序：`TESTING/EIG/{d,s,c,z}chkdmd.f90` 都是
`PROGRAM DMD_TEST`，各自声明 `WP`（s/c = real32，d/z = real64）。
`gs.set_current_unit(hu.name.lower())` 按**名字**索引作用域，四个同名单元
于是互相覆盖 —— dchkdmd 的 `REAL(KIND=WP)` 会拿到兄弟单元的 real32。

后果是**堆越界写**：`DLATM1` 按 `DOUBLE PRECISION` 往 4 字节分配里写 8 字节，
之后任意一次 `free()` 崩（`dtrevc3_` 里的 `free(): invalid pointer`，即
`ddmd`/`zdmd` 两个 ctest 用例 ×2 变体失败）。

**这条为什么还留在 tests/unit**（2026-10-02 重审，理由已更新）：判据是「**每个
同名单元各自**取自己的 WP」，而

* 四个单元都叫 `PROGRAM DMD_TEST` ⇒ 四个 CMake target **同名**（CMake target
  是全局命名空间）⇒ 不能进 e2e_multi；
* `codegen_check_multi` 的 `--multi` 把 gen/ 下全部 .cpp/.h 拼成一份文本, 而那
  里**同时**含 `f2c_r8`(d/z) 与 `f2c_r4`(s/c) —— `HAS f2c_r8` 会被 s.c 的兄弟
  满足、`NOT f2c_r4` 会被它自己满足, **两条断言都空转**;
* `codegen_check` 单文件模式只看单个 stem 的 .cpp, 够不到"四个一起"这件事。

只有 unit 能「一次转译整棵树 + 逐文件读自己的生成码」。

同族的前两条（单元本地 PARAMETER 作 kind 选择器、本地遮蔽导入）是单文件形态，
已迁到 tests/codegen_check/：`local_kind_parameter_resolves.f90` 与
`local_parameter_shadows_an_imported_one.f90`。

**2026-10-10 重审（实测）**：上面第 2、3 条对**这个夹具**成立，但对**这条性质**
不成立 —— 断言只要锚在**变量名**上（兄弟各用 `DA_D`/`DA_S`，而不是语料那份
同名 `DA`），合并文本里 `HAS f2c::array<f2c_r8> da_d(0)` 与
`NOT f2c::array<f2c_r4> da_d(0)` 就都不空转（实测: 四份都改成 r4 后两条红）。
所以"够不到"的是**语料那份同名拼写**，不是判据面。
判据面本身**早已有家**：`tests/codegen_check_multi/same_named_programs_keep_their_own_kind`
（两份同名单元、宽度相反、HAS 两条），作者在那里写明"混合核对无法表达'这份里
没有'，判别力由相反宽度保证" —— 一个**刻意**的选择。
本文件多出来的正是那份**逐文件 NOT**，故留在此处，不重复造第二个同性质的目录。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# LAPACK 在一个目录里放四个同名程序：TESTING/EIG/{d,s,c,z}chkdmd.f90 都是
# `PROGRAM DMD_TEST`，各自声明 `WP`（s/c = real32，d/z = real64）。
_SIBLING_TEMPLATE = """\
      PROGRAM DMD_TEST
      use iso_fortran_env, only: {kind}
      IMPLICIT NONE
      integer, parameter :: WP = {kind}
      REAL(KIND=WP), ALLOCATABLE, DIMENSION(:) :: DA
      ALLOCATE(DA(2))
      DA(1) = 1.0_WP
      WRITE(6,*) DA(1)
      END
"""


def _body(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines()
                     if not ln.lstrip().startswith("//"))


def test_same_named_units_keep_their_own_kind(tmp_path):
    """红线：四个同名 `PROGRAM DMD_TEST` 放在一起，各自用自己的 `WP`。

    单独转 `dchkdmd.f90` 是对的（f2c_r8），**一起转就退化成 f2c_r4** ——
    因为作用域按单元名索引，sibling 的 `WP = real32` 把你的顶掉了。
    这正是 `ddmd`/`zdmd` 堆越界写（`free(): invalid pointer`）的根因。
    """
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    want = {"d": "real64", "z": "real64", "s": "real32", "c": "real32"}
    for tag, k in want.items():
        (src / f"{tag}chkdmd.f90").write_text(
            _SIBLING_TEMPLATE.format(kind=k))
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "-o", str(out)],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (r.stdout or "")[-1500:] + (r.stderr or "")[-800:]
    for tag, k in want.items():
        cpp = out / f"{tag}chkdmd.cpp"
        assert cpp.exists(), f"{tag}chkdmd.cpp 没生成"
        body = _body(cpp.read_text())
        expect = "f2c_r8" if k == "real64" else "f2c_r4"
        other = "f2c_r4" if expect == "f2c_r8" else "f2c_r8"
        assert expect in body, (
            f"{tag}chkdmd 的 WP = {k}，`DA` 应为 {expect}：\n" + body)
        assert other not in body, (
            f"{tag}chkdmd 拿到了兄弟单元的宽度（{other}）—— "
            f"作用域被同名单元覆盖了：\n" + body)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
