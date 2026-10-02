"""C preprocessor conditionals are CARRIED THROUGH, not evaluated.

契约（作者 2026-10-01 定）: 预处理语句一律原样进入生成的 C++，条件由 C++
预处理器在前端求值 —— transpiler 不得自己判定并删组。

曾有过一个求值器（`step2_preproc._evaluate_cpp_conditionals`），按"空宏集"
求值并整组丢弃可判定的分组。它的引入理由是 `iparam2stage.F` 透传后编不过，
但真因**不是**透传本身，而是两处缺陷（今已修）：

1. 求值器自身**无条件吞掉每个 `#endif`**（`endif` 分支只有 `stack.pop()`
   没有 `out.append`），又只丢可判定组的 `#if` → 不可判定组只剩一个孤儿
   `#if` → `unterminated #if`；
2. 词法层 `_next_is_fixed_continuation` 把列 1 的 `#` 当普通源码行，读它
   第 6 个字符（`#endif` 的 `f`）当续行标记 → 前一条语句的 EOL 被抑制 →
   `skip_to_eol()` 顺路吃掉该指令（`USE OMP_LIB` / `#endif` / `IMPLICIT NONE`）。

两者都会**丢掉分组结构**，于是"整组丢弃"看起来像修好了。实际代价是语义：
`#ifdef M / v = 42 / #else / v = 7 / #endif` 且调用方定义了 `M` 时，
gfortran 印 42，而生成码永远印 7。

本文件钉住新契约，正反两面：
- 守卫（`#if` 与 `#endif`）必须**成对**出现在生成码里；
- 可判定与不可判定的条件**都**不得被求值；
- 宏必须真的能切分支（编译并运行，与 gfortran 比对）；
- `USE` 位于条件组内时，组结构不得被吸收成孤儿守卫。

配套的**生成码形态**断言在
`tests/e2e_single/gap_cpp_conditional_branch.F90` 的 CHECK 行里。

**为什么主体留 unit（2026-10-02 重审，实测）**：本文件的判据是**计数/配对**
（`text.count("#if defined(_OPENMP)") == 2`）。codegen_check 的语法**只有
HAS/NOT，没有计数** —— 实测把第二处守卫的 `#if`/`#endif` 删掉后 `HAS #if
defined(_OPENMP)` 仍被**第一处**满足，**照样 PASS**。而且 emitter 的 banner
自带 `#ifndef/#define/#endif`，`HAS #endif` 会被样板满足。e2e 只能抓住"掉了
`#endif` 导致 `unterminated #if` 编不过"的那一半，抓不住"守卫被搬走"。
计数这个判据面只有 unit 有。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path, text, name="t.F"):
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    (src / name).write_text(text)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "src"), "-o", str(out)])
    cpp = list(out.glob(f"**/{name.rsplit('.', 1)[0]}.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    return out, cpp[0]


def _compiles(out, cpp, defines=()):
    """Does the emitted C++ compile under *defines*?"""
    args = ["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
            "-I", str(ROOT / "src")] + [f"-D{d}" for d in defines] + [str(cpp)]
    return _run(args)


def _build_and_run(tmp_path, out, cpp, defines=(), stem="t"):
    """Compile to an executable and run it.  Returns stdout."""
    exe = tmp_path / f"{stem}_{'_'.join(defines) or 'nomacro'}"
    args = ["g++", "-std=c++17", "-O0", "-I", str(out),
            "-I", str(ROOT / "src")] + [f"-D{d}" for d in defines] \
        + [str(cpp), "-o", str(exe)]
    r = _run(args)
    assert r.returncode == 0, r.stderr[:1500]
    run = _run([str(exe)])
    return run.stdout


# The body calls an UNDEFINED function, so "did it survive to the compiler"
# is a link/syntax question with an unambiguous answer: with the guard in
# place the call is cpp-conditional, and under -D_OPENMP ... it is present.
# Name matching below is case-insensitive (the emitter lowers identifiers) --
# the point is that the construct is PRESENT with its guard, not how it is
# spelled.
_GUARDED = """\
      INTEGER FUNCTION F()
      IMPLICIT NONE
      INTEGER N
      N = 1
#ifdef SOME_UNDEFINED_MACRO
      N = NO_SUCH_FUNCTION(N)
#endif
      F = N
      END
"""


# Minimal reproduction of the corpus unit's construct (a fixed-format `.F`
# whose `#if defined(_OPENMP)` sits in COLUMN 1, once around a `USE` and once
# around the guarded call).  Both guards must survive with their `#endif`
# pairs, and the result must compile with and without `_OPENMP`.
_OPENMP_UNIT = """\
      INTEGER FUNCTION NTH(N)
#if defined(_OPENMP)
      USE OMP_LIB
#endif
      IMPLICIT NONE
      INTEGER NTH, N
      NTH = 1
#if defined(_OPENMP)
      NTH = OMP_GET_NUM_THREADS()
#endif
      NTH = NTH + N
      END
"""


# A guard whose condition the transpiler CANNOT decide.  It must be kept
# verbatim WITH its `#endif` — the removed evaluator kept the `#if` and
# dropped the `#endif`, producing `unterminated #if`.
_UNDECIDABLE = """\
      INTEGER FUNCTION G()
      IMPLICIT NONE
      INTEGER N
      N = 1
#if SOME_MACRO > 1
      N = 2
#endif
      N = N + 1
      G = N
      END
"""


# The behavioural red line: the macro must actually select the branch.  A
# value (not a symbol) is what distinguishes the two branches, so this is
# compiled and RUN under both macro states.
_BRANCHES = """\
      PROGRAM BRANCHES
      IMPLICIT NONE
      INTEGER V
#ifdef F2C_TEST_MACRO
      V = 42
#else
      V = 7
#endif
      WRITE (*,'(I4)') V
      END
"""


def test_a_guard_and_its_endif_both_survive(tmp_path):
    """守卫必须成对保留 —— `#endif` 不得被吞（`unterminated #if` 的真因）。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path, _GUARDED)
    text = cpp.read_text()
    assert "#ifdef SOME_UNDEFINED_MACRO" in text, (
        "守卫必须逐字保留：\n" + text)
    assert "#endif" in text, (
        "`#endif` 必须与 `#if` 成对保留（丢了就是 `unterminated #if`）：\n" + text)
    assert "no_such_function" in text.lower(), (
        "被守卫的块体也必须保留 —— 交给 C++ 预处理器去切：\n" + text)
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, rc.stderr[:1500]


def test_a_guard_around_a_use_keeps_its_structure(tmp_path):
    """`USE` 在条件组内时不得被吸收成孤儿守卫（`iparam2stage.F` 的形态）。

    这条同时覆盖固定格式：第 1 列的 `#` 必须被识别为指令，而不是按
    `line[6:]` 当语句解析（历史 bug 里它曾变成 `fined(_OPENMP)`），
    且它的第 6 个字符不得被当成续行标记（那会抑制前一行的 EOL，
    让 `skip_to_eol()` 吃掉 `#endif`）。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path, _OPENMP_UNIT)
    text = cpp.read_text()
    # Guard the count, not a substring: "fined" also matches inside
    # "deFINE D(_OPENMP)", so a bare `"fined" not in text` can never fail --
    # the same unsatisfiable-pattern trap this file's CHECK counterparts had.
    # The truncation bug dropped the directive entirely (it became a parsed
    # `fined(_OPENMP)` reference), so counting the directive lines proves
    # both that it survived and that the pairs are complete.
    assert text.count("#if defined(_OPENMP)") == 2, (
        "两处守卫都必须逐字保留（被截断成 `fined(_OPENMP)` 时计数归零）：\n" + text)
    # Balance, not a literal count: the file also carries the emitter's own
    # boilerplate guards (F2C_COMPILER_* / the header's include guard), so
    # counting `#endif` alone over-counts.  What must hold is that every
    # conditional opened anywhere in the file is closed somewhere in it.
    opens = len(re.findall(r"^\s*#\s*(?:if|ifdef|ifndef)\b", text, re.M))
    closes = len(re.findall(r"^\s*#\s*endif\b", text, re.M))
    assert opens == closes and opens > 0, (
        f"预处理器必须配平（#{opens} if / #{closes} endif）：\n" + text)
    assert "omp_get_num_threads" in text.lower(), (
        "被守卫的调用要留下，由 C++ 预处理器决定是否编译：\n" + text)
    for defines in ((), ("_OPENMP",)):
        rc = _compiles(out, cpp, defines)
        assert rc.returncode == 0, (defines, rc.stderr[:1500])


def test_an_undecidable_condition_is_kept_whole(tmp_path):
    """不可判定的条件不得被猜 —— 数值保留且配对完整（原 xfail，已修）。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path, _UNDECIDABLE)
    text = cpp.read_text()
    assert "#if SOME_MACRO > 1" in text, (
        "不可判定的条件不能猜 —— 必须逐字保留：\n" + text)
    assert "#endif" in text, "配对必须完整（否则 `unterminated #if`）：\n" + text
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, rc.stderr[:1500]


def test_the_macro_really_selects_the_branch(tmp_path):
    """行为红线：宏必须真的能切分支，与 gfortran 逐字一致。

    这是删除求值器的直接理由 —— 求值时两个宏状态都印 7，
    而 gfortran 无宏印 7、`-DF2C_TEST_MACRO` 印 42。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    if shutil.which("gfortran") is None:
        pytest.skip("needs gfortran")
    out, cpp = _convert(tmp_path, _BRANCHES)
    ref_no = _run(["gfortran", "-cpp", "-o", str(tmp_path / "gf1"),
                   str(tmp_path / "src" / "SRC" / "t.F")])
    assert ref_no.returncode == 0, ref_no.stderr[:800]
    ref_yes = _run(["gfortran", "-cpp", "-DF2C_TEST_MACRO",
                    "-o", str(tmp_path / "gf2"),
                    str(tmp_path / "src" / "SRC" / "t.F")])
    assert ref_yes.returncode == 0, ref_yes.stderr[:800]
    want = {
        (): _run([str(tmp_path / "gf1")]).stdout.strip(),
        ("F2C_TEST_MACRO",): _run([str(tmp_path / "gf2")]).stdout.strip(),
    }
    for defines, expected in want.items():
        got = _build_and_run(tmp_path, out, cpp, defines).strip()
        assert got == expected, (
            f"defines={defines}: 生成码印 {got!r}，gfortran 印 {expected!r}"
            " —— 分支没有交给 C++ 预处理器")
