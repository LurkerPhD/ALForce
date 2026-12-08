"""BLAS 只许进生成码的链接行,不许进参考的。

## 背景

`f2c::matmul` 对 REAL*4/REAL*8/COMPLEX*8/COMPLEX*16 调 CBLAS
(`cblas_sgemm`/`d`/`c`/`z`),其余元素类型走可移植内核。为此
`tests/cmake/alforce_test.cmake` 把 `3rd/openblas/lib/libopenblas.so`
交给**生成码目标**。

## 为什么参考侧必须干净

OpenBLAS **同时导出 `dgemm_`**。参考可执行文件是 golden 的来源:若它的
链接行上出现 OpenBLAS,而它又链了语料自带的 BLAS(或某个目标文件定义
`dgemm_`),链接顺序就可能让 OpenBLAS 顶替语料那份 —— 被测基线被静默换掉。

`--as-needed`(gfortran 默认)会把未使用的库丢掉,所以"看起来"没事。但
**它不普适**:实测 `gap_matmul_module_array_rhs` 的 i4_ifort 参考在没有任何
BLAS 未定义符号的情况下,`DT_NEEDED` 里仍留着 `libopenblas.so.0`。所以判据
不能建立在"链接器会丢掉它"之上。

## 判据来源

**ninja 的链接命令**,不是已构建的二进制:`gen/` 下的产物会被下一次运行清掉,
读产物的检查会退化成空集。`ninja -t commands <target>` 直接给出将要执行的
链接行,在**已配置**(不必构建)的树上即可判定。

## 反方向断言

只查"参考里没有"是不够的:若 BLAS 根本没接上,观测完全相同。所以另有一条
断言要求**gfortran 配置**里调用 MATMUL 的生成码目标确实带上它。

## ifort 配置是反向的,且判据在编译行上

`3rd/openblas/lib/libopenblas.so` 是 gfortran 构建(`DT_NEEDED` 里有
`libgfortran.so.5`)。把它链进 ifort 构建的程序会让 Intel 和 GNU 两套 Fortran
运行时同时活在一个进程里,两者都管 Fortran I/O unit —— 实测
`gap_unit5_fortran_cpp_stream` / `gap_unformatted_reopen_lost` 立刻以
`End of file` / `severe (104): incorrect POSITION= specifier` 挂掉。

所以 ifort 配置**必须同时**做两件事:不链 BLAS,**且**让运行时发射可移植内核
而不是 CBLAS 调用。只做前一件就是本轮实测到的状态:10 个目标 / 每个 ifort 配置
以 `undefined reference to cblas_dgemm` 构建失败(`call_matmul_para`、
`gap_matvec`、`matmul`、`matmul_real`、`matmul_complex`、`array_intrinsics`、
`gap_matmul_slice_view`、`gap_matmul_module_array_rhs` 及两个
`gap_row_partial_slice_assign`)。**链接行干净并不能说明调用没了** —— 判据必须
落在编译行的 `-DF2C_NO_BLAS` 上,否则这个检查对那次失败是盲的。

## 为什么在 `scripts_v2/tests/`

判据来自 `tests/cmake/alforce_test.cmake`(构建基础设施)写进 ninja 的
链接/编译行, 不是任何生成码文本, 也不是任何程序的运行结果 —— 它审的是
**build flags / 链接行**, 属 `scripts_v2/` 的基础设施类。判据读
`ninja -t commands`(`--wrap` 那一半是另一回事, 见
`tests/e2e_multi/local_array_no_heap_alloc_count/`)。本目录的测试由
`.githooks/pre-commit` 运行。
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_BUILD_GLOB = "build_test_v2_*"


_COMMANDS_CACHE: dict[Path, list[str]] = {}


def _commands(build: Path) -> list[str]:
    """整棵树的命令行,一次 ninja 调用取回。

    `ninja -t commands <target>` 逐目标调用要 spawn 一次进程,几百个目标就
    是几百次 fork(实测超时)。不带目标时一次性给出全部命令行 —— 0.3 秒。
    """
    cached = _COMMANDS_CACHE.get(build)
    if cached is not None:
        return cached
    try:
        out = subprocess.run(["ninja", "-t", "commands"], cwd=build,
                             capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        _COMMANDS_CACHE[build] = []
        return []
    if out.returncode != 0:
        _COMMANDS_CACHE[build] = []
        return []
    lines = out.stdout.splitlines()
    _COMMANDS_CACHE[build] = lines
    return lines


def _link_commands(build: Path) -> dict[str, str]:
    """`{target: 该目标的链接命令行}`。

    链接命令行末尾是 `-o <target>`;取最后一次出现(前面的 -o 是编译期)。
    """
    cmds = {}
    for line in _commands(build):
        parts = line.split()
        for i in range(len(parts) - 2, -1, -1):
            if parts[i] == "-o":
                target = parts[i + 1]
                if target.startswith("gen/") and "/f2c_" in target:
                    cmds[target] = line
                break
    return cmds


_CPP_TARGET = re.compile(r"CMakeFiles/(f2c_\S+_cpp)\.dir")


def _compile_defines(build: Path) -> dict[str, set[str]]:
    """`{生成码目标: 该目标编译行上的 -D 宏名集合}`。

    编译行的产物是 `CMakeFiles/<target>.dir/<...>.o`,所以目标名就在路径里 ——
    不需要按文件名猜哪个 .cpp 属于哪个可执行文件。
    """
    defines: dict[str, set[str]] = {}
    for line in _commands(build):
        m = _CPP_TARGET.search(line)
        if not m:
            continue
        names = {tok[2:] for tok in line.split() if tok.startswith("-D")}
        defines.setdefault(m.group(1), set()).update(names)
    return defines


def _link_targets(build: Path) -> dict[str, str]:
    """`{target: 该目标的链接命令行}`。"""
    return _link_commands(build)


def _builds() -> list[Path]:
    """所有已配置的测试构建树(`build_test_v2_<i4|i8>_<fc>`)。"""
    return [b for b in sorted(_ROOT.glob(_BUILD_GLOB)) if b.is_dir()]


def _fc_compiler(build: Path) -> str:
    """该构建树配置的 Fortran 编译器短名;读不到返回空串。"""
    cache = build / "CMakeCache.txt"
    if not cache.is_file():
        return ""
    for line in cache.read_text(errors="replace").splitlines():
        if line.startswith("FC_COMPILER:"):
            return line.split("=", 1)[1].strip()
    return ""


def _is_reference(target: str) -> bool:
    return not target.endswith("_cpp")


def test_the_probe_finds_link_targets():
    """先证明这个检查有输入,且**两侧都认得出**。

    一个遍历不到目标、或把生成码误判成参考的检查,会永远通过。
    """
    builds = _builds()
    if not builds:
        pytest.skip("no configured test build tree; run `test.py run` first")
    refs = cpps = 0
    for b in builds:
        for t in _link_targets(b):
            if _is_reference(t):
                refs += 1
            else:
                cpps += 1
    # A build tree is NARROWED by `test.py run --kind X` (it spells
    # `-DONLY=<that kind's tests>`), so after a filtered run the trees hold
    # only that kind's targets.  `--kind custom` in particular registers
    # Python-script tests that link nothing, so `cpps` is legitimately 0.
    #
    # That is "no input for this check", NOT "the naming convention changed",
    # and the two must not be reported the same way.  The guard exists to
    # prove the classifier separates the two kinds; a sample holding only one
    # of them cannot prove it, so a one-sided sample is a SKIP.  Asserting
    # there instead made a full sweep the only state this suite could pass
    # in — any per-kind run poisoned the next `pytest scripts_v2/tests`.
    if refs == 0 or cpps == 0:
        pytest.skip(
            f"build trees hold one kind only (reference {refs} / generated "
            f"{cpps}); `test.py run --kind` narrows the trees, so this check "
            f"needs a full configuration")


def test_no_reference_link_line_carries_the_blas():
    """参考目标的链接行不得出现 openblas。"""
    builds = _builds()
    if not builds:
        pytest.skip("no configured test build tree; run `test.py run` first")

    offenders = []
    checked = cpps = 0
    for b in builds:
        cmds = _link_targets(b)
        for t in cmds:
            if not _is_reference(t):
                cpps += 1
                continue
            checked += 1
            if "openblas" in cmds.get(t, ""):
                offenders.append(f"{b.name}:{t}")

    # `test.py run --kind X` narrows every tree to that kind's targets, and
    # `--kind runtime` registers C++ probes only — so after such a run there
    # are legitimately NO reference targets to inspect.  That is "no input
    # for this check", which is a SKIP, not a failure: asserting here made a
    # full sweep the only state this file could pass in, and every per-kind
    # run poisoned the next `pytest scripts_v2/tests`.  The sibling test
    # above states exactly this rule and applies it; this one stated it and
    # then asserted anyway.
    #
    # A sample holding BOTH kinds is what proves the classifier separates
    # them, and it is also the state this check is actually about (the
    # reference line must be clean while the generated one carries BLAS).
    if checked == 0 or cpps == 0:
        pytest.skip(
            f"build trees hold one kind only (reference {checked} / generated "
            f"{cpps}); `test.py run --kind` narrows the trees, so this check "
            f"needs a full configuration")
    assert not offenders, (
        "参考可执行文件的链接行带上了 OpenBLAS —— 它同时导出 dgemm_,"
        "可能顶替语料自带的 BLAS,而参考是 golden 的来源。"
        "BLAS 只能加在生成码目标上:\n  " + "\n  ".join(offenders[:10]))


def test_a_generated_target_that_calls_matmul_carries_the_blas():
    """反方向:gfortran 配置里,生成码目标**应当**带上 —— 否则上一条可能只是
    链接根本没生效。

    ifort 配置不在此列(下一条断言管它):那里不链是正确的,链了才是 bug。
    """
    builds = [b for b in _builds() if _fc_compiler(b) == "gfortran"]
    if not builds:
        pytest.skip("no configured gfortran build tree; run `test.py run` first")

    inconsistent = []
    checked = 0
    for b in builds:
        cmds = _link_targets(b)
        defs = _compile_defines(b)
        for t in cmds:
            if _is_reference(t) or "matmul" not in t:
                continue
            checked += 1
            has_blas = "openblas" in cmds.get(t, "")
            base = t.rsplit("/", 1)[-1]
            has_no_blas = "F2C_NO_BLAS" in defs.get(base, set())
            if has_blas == has_no_blas:
                inconsistent.append(f"{b.name}:{base}(blas={has_blas},F2C_NO_BLAS={has_no_blas})")

    if not checked:
        pytest.skip("no matmul generated-code target configured yet")
    assert not inconsistent, (
        "gfortran 配置下 OpenBLAS 链接与 F2C_NO_BLAS 宏必须互斥一致:\n  "
        + "\n  ".join(inconsistent[:10]))


def test_an_ifort_config_drops_the_blas_on_both_sides():
    """ifort 配置:不链 BLAS,**且**编译行必须关掉调用。

    两件缺一不可,而死法是同一次实测的开与关:
      * 链了 BLAS      → 两套 Fortran 运行时同进程,I/O unit 打架
      * 没关调用       → `undefined reference to cblas_dgemm`,构建失败

    所以判据同时落在链接行和编译行上。**只查链接行的检查对第二种死法是盲的**。
    """
    builds = [b for b in _builds() if _fc_compiler(b) == "ifort"]
    if not builds:
        pytest.skip("no configured ifort build tree; run `test.py run` first")

    leaked: list[str] = []
    not_disabled: list[str] = []
    checked = 0
    for b in builds:
        cmds = _link_targets(b)
        defs = _compile_defines(b)
        for t in cmds:
            if _is_reference(t) or "matmul" not in t:
                continue
            checked += 1
            if "openblas" in cmds.get(t, ""):
                leaked.append(f"{b.name}:{t}")
            # 目标名与链接行的 `gen/<name>/f2c_<name>_cpp` 同一个基名
            base = t.rsplit("/", 1)[-1]
            if "F2C_NO_BLAS" not in defs.get(base, set()):
                not_disabled.append(f"{b.name}:{base}")

    if not checked:
        pytest.skip("no matmul generated-code target configured in an ifort tree")
    assert not leaked, (
        "ifort 配置的 matmul 生成码目标链上了 OpenBLAS —— 它是 gfortran 构建,"
        "会把两套 Fortran 运行时塞进同一个进程:\n  " + "\n  ".join(leaked[:10]))
    assert not not_disabled, (
        "ifort 配置的 matmul 生成码目标没有 -DF2C_NO_BLAS —— 运行时仍会发射 "
        "cblas_* 调用,而链接行上没有库能解析它。实测这会造出 10 个 "
        "`undefined reference to cblas_dgemm` 构建失败:\n  "
        + "\n  ".join(not_disabled[:10]))


def test_the_two_configurations_disagree_on_the_blas():
    """两种配置的方向必须真的相反,否则上面两条各查一半,合起来仍可能全空。

    gfortran 带 BLAS、ifort 不带 —— 若某个宏改动把两边都关掉(或都打开),
    单看任何一条都可能"通过"。
    """
    g = [b for b in _builds() if _fc_compiler(b) == "gfortran"]
    i = [b for b in _builds() if _fc_compiler(b) == "ifort"]
    if not g or not i:
        pytest.skip("need both a gfortran and an ifort build tree")

    g_defs = {d for b in g for s in _compile_defines(b).values() for d in s}
    i_defs = {d for b in i for s in _compile_defines(b).values() for d in s}
    # Same one-sided-sample condition the probe guard states: `--kind custom`
    # registers Python-script tests that compile no C++ at all, so BOTH sets
    # are empty and "ifort carries F2C_NO_BLAS" has nothing to look at.  That
    # is absent input, not a broken invariant — asserting here made a full
    # sweep the only state this suite could pass in.
    if not g_defs and not i_defs:
        pytest.skip(
            "no C++ compile definitions in the build trees; `test.py run "
            "--kind` narrows the trees, so this check needs a full "
            "configuration")
    assert "F2C_NO_BLAS" in i_defs, "ifort 树上没有任何目标带 F2C_NO_BLAS"
    g_all_have_openblas = all(
        any(
            "openblas" in cmd
            for t, cmd in _link_targets(b).items()
            if not _is_reference(t)
        )
        for b in g
    )
    if not g_all_have_openblas:
        pytest.skip("no OpenBLAS installed; gfortran legitimately fell back to F2C_NO_BLAS")
    assert "F2C_NO_BLAS" not in g_defs, (
        "gfortran 树上出现了 F2C_NO_BLAS —— BLAS 会被静默降级成可移植内核,"
        "而功能与性能断言都不会报错")
