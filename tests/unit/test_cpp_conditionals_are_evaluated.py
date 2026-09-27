"""固定格式源里的 cpp 条件指令必须作为**指令**到达 C++（守卫与块体一起）。

缺陷出处（语料 `benchmarks/lapack/SRC/iparam2stage.F`，eddL baseline 链接失败，
`src_overlay/SRC/iparam2stage.cpp:50`，源码 `iparam2stage.F:194-198`）：

```fortran
      NTHREADS = 1
#if defined(_OPENMP)
!$OMP PARALLEL
      NTHREADS = OMP_GET_NUM_THREADS()
!$OMP END PARALLEL
#endif
```

发射结果**自相矛盾** —— 守卫没了，两个赋值都在：

```cpp
nthreads = 1;
nthreads = F2C_ABI_PROC(omp_get_num_threads)();
```

```
ld: lib/liblapack.a(iparam2stage.cpp.o): undefined reference to `omp_get_num_threads_'
```

**参考构建里两者都不存在**：实测
`nm -u build_lapack/_origin_release_tmp/lib/liblapack.a | grep -i omp` 为空。

**本文件不依赖任何语料目录**：每个用例的 fixture 都是写在本文件里的 Fortran
源码字符串，是对上述语料构造的**最小复现**。复现是忠实的 —— 实测其发射结果
与语料在相关构造上一致（宏集为空 → 可判定为假 → 整组丢弃，没有任何 omp 符号
存活）；`_OPENMP_UNIT` 逐字保留了语料的两处 `#if defined(_OPENMP)`（一处裹
`USE`、一处裹被守卫的调用），因为正是这个组合让"整组丢弃"成为必需。

**根因是词法层的格式分裂**：`#` 指令的识别只加在**自由格式**分支
（`lexer._tokenize_free_format`），而 `iparam2stage.F` 是**固定格式**（大写
`.F`）。固定格式分支走到

```python
stmt_text = line[6:]          # cols 7+
```

—— 前六列被当作标签区丢弃，`#if defined(_OPENMP)` 变成 `fined(_OPENMP)`，
被解析成名为 `fined` 的**数组引用**（实测 parse.json：
`{"name": "fined", "col": 7, "indices": [{"name": "_OPENMP"}]}`）。

这正是 `step2_preproc._is_cpp_directive` docstring 描述的同一个 bug ——
那里的修复（以及词法层的对应物）**只覆盖了自由格式**。

**修法**：固定格式分支按同一条规则识别 `#` 在第 1 列的指令，产出
``CPP_DIRECTIVE`` token（整行逐字携带）。仓库的既有链路接收它：
``ast_to_hir`` → ``HirCppDirective`` → ``CppPreprocDirective`` → emitter 原样打印，
**由 C++ 编译器做与 Fortran 构建相同的条件裁剪**（emitter 与 nodes 的注释
都是这么写的）。

**这份测试因此断言"编译后的语义"而不是"发射文本"**：先前的写法假设
预处理阶段丢弃块体，那会**丢掉守卫**，与设计相反 —— 保留守卫才是对的。

本文件断言：
1. 可判定为假的组**整组**丢弃（守卫与块体一起）—— 未定义符号不得进入发射码；
2. `#else` 分支的取舍；
3. 指令行不进 Fortran 解析器（`fined(_OPENMP)` 那个历史 bug）；
4. 固定格式里第 1 列的 `#if defined(_OPENMP)` 组（上述语料构造的最小复现）
   转换后不再引用 `omp_get_num_threads`，且编译通过。
"""

from __future__ import annotations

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


# The body calls an UNDEFINED function, so "did it survive to the compiler"
# is a link/syntax question with an unambiguous answer: with the guard in
# place the call is cpp-conditional, and under -D_OPENMP ... it is present.
# Name matching below is case-insensitive (the emitter lowers identifiers) --
# the point is that the construct is GONE, not how it is spelled.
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
# around the guarded call).  Under the empty macro set the whole group is
# false and must be dropped; measured identical to what `iparam2stage.F`
# produces for that construct.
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


def test_a_provably_false_group_is_dropped_whole(tmp_path):
    """可判定为假的条件 → 整组丢弃（含 USE，避免守卫孤儿）。

    这是参考 gfortran 构建的行为，也避免了"`#if` 留下而 `#endif` 因 USE 被
    吸收而消失"导致的 `unterminated #if`。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path, _GUARDED)
    text = cpp.read_text()
    assert "fined" not in text.lower(), (
        "`#` 行被按固定格式当语句解析了（前六列被吃掉 → `fined(...)`）：\n"
        + text)
    assert "no_such_function" not in text.lower(), (
        "可判定为假的组必须整组丢弃（连块体一起），"
        "否则未定义符号会进入链接：\n" + text)
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, rc.stderr[:1500]


def test_a_compound_defined_condition_is_evaluated(tmp_path):
    """`defined(X) && <comparison>` 可判定（短路），必须整组丢弃。

    语料 `ssytrd_sb2st.F` 写 ``#if defined(_OPENMP) && _OPENMP >= 201307``；
    下面是它的最小复现。宏集为空 → 左操作数为假 → `&&` 短路为假 → 整组丢弃，
    与参考 gfortran 构建一致。若当成"不可判定"而保留，它的 `#endif` 会因位于
    单元末尾而丢失，g++ 报 `unterminated #if`。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path,
        "      INTEGER FUNCTION F()\n"
        "      IMPLICIT NONE\n"
        "      INTEGER N\n"
        "      N = 1\n"
        "#if defined(SOME_MACRO) && SOME_MACRO >= 201307\n"
        "      N = NO_SUCH_FUNCTION(N)\n"
        "#endif\n"
        "      F = N\n"
        "      END\n")
    text = cpp.read_text()
    assert "no_such_function" not in text.lower(), (
        "`defined(X) && ...` 可判定（短路为假），必须整组丢弃：\n" + text)
    # The generated preamble carries `#ifndef <ABI macro>` guards so that the
    # file compiles whether or not the build passes the same macros on the
    # command line, so "no #if at all" would be the wrong test.  What must not
    # survive is THIS group — the discarded `defined(SOME_MACRO)` condition and
    # its dependent text.
    assert "some_macro" not in text.lower(), (
        "该组不该留下任何指令（条件本身的宏名也不该出现）：\n" + text)
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, rc.stderr[:1500]


@pytest.mark.xfail(
    reason="既有缺陷（非本次引入）：真不可判定的条件被逐字保留时，若该组以 "
           "`#endif` 结尾（单元末尾），解析器会丢掉那个 `#endif`，g++ 报 "
           "`unterminated #if`。自由格式同样如此（实测）。语料里的条件都是"
           "可判定的，走整组丢弃那条路。",
    strict=True)
def test_a_truly_undecidable_group_keeps_its_guard(tmp_path):
    """真不可判定（如 `#if FOO > 1`）→ 逐字保留，且配对完整。

    ``xfail(strict)``：见 reason。本文件钉住这个既有缺陷；本轮修复不依赖它。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path,
        "      INTEGER FUNCTION F()\n"
        "      IMPLICIT NONE\n"
        "      INTEGER N\n"
        "      N = 1\n"
        "#if SOME_MACRO > 1\n"
        "      N = 2\n"
        "#endif\n"
        "      N = 3\n"
        "      F = N\n"
        "      END\n")
    text = cpp.read_text()
    assert "#if SOME_MACRO > 1" in text, (
        "不可判定的条件不能猜 —— 必须逐字保留：\n" + text)
    assert "#endif" in text, "配对必须完整（否则 `unterminated #if`）：\n" + text
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, rc.stderr[:1500]


def test_a_use_inside_a_false_group_does_not_orphan_the_guard(tmp_path):
    """反向红线：假组里的 USE 被吸收，守卫不能因此变成孤儿。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path,
        "      INTEGER FUNCTION F()\n"
        "#ifdef SOME_UNDEFINED_MACRO\n"
        "      USE OMP_LIB\n"
        "#endif\n"
        "      IMPLICIT NONE\n"
        "      F = 1\n"
        "      END\n")
    text = cpp.read_text()
    # A lone #if without its #endif is the failure this guards against.
    assert text.count("#if") == text.count("#endif") or "#if" not in text, (
        "`#if` 与 `#endif` 必须配对 —— USE 被吸收进单元头后，"
        "只留 `#if` 会吞掉整个函数体（`unterminated #if`）：\n" + text)
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, rc.stderr[:1500]


def test_the_else_branch_is_what_compiles_when_undefined(tmp_path):
    """`#if defined(X)` / `#else` 未定义 → 编译的只有 else 分支。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path,
        "      INTEGER FUNCTION F()\n"
        "      IMPLICIT NONE\n"
        "      INTEGER N\n"
        "      N = 1\n"
        "#ifdef SOME_UNDEFINED_MACRO\n"
        "      N = NO_SUCH_FUNCTION(1)\n"
        "#else\n"
        "      N = 2\n"
        "#endif\n"
        "      F = N\n"
        "      END\n")
    text = cpp.read_text()
    assert "no_such_function" not in text.lower(), (
        "未定义时应只保留 `#else` 分支 —— 被丢弃的 then 分支不能留在发射结果里"
        "（固定格式把 `#ifdef` 截断后，两个分支都会留下）：\n" + text)
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, (
        "未定义时应编译 `#else` 分支（它不引用未定义函数）：\n"
        + rc.stderr[:1500])


def test_a_cpp_style_hash_inside_the_statement_field_is_not_a_directive(
        tmp_path):
    """反向红线：语句区里的 `#` **不是**指令（只在第 1 列才算）。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path,
        "      INTEGER FUNCTION F()\n"
        "      IMPLICIT NONE\n"
        "      CHARACTER*8 S\n"
        "      S = 'A#B'\n"
        "      IF (S(2:2) .EQ. '#') THEN\n"
        "        F = 1\n"
        "      ELSE\n"
        "        F = 0\n"
        "      END IF\n"
        "      END\n")
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, (
        "语句区里的 `#` 不能被当成指令：\n" + rc.stderr[:1500])


def test_the_fixed_format_openmp_group_never_reaches_the_compiler(tmp_path):
    """固定格式里第 1 列的 `#if defined(_OPENMP)` 组 → 整组丢弃。

    这是语料 `iparam2stage.F` 构造的最小复现（见模块 docstring）：宏集为空时
    `#if defined(_OPENMP)` 可判定为假，守卫与块体必须一起消失 —— 参考 gfortran
    构建里没有任何 omp 符号，裸调用会让未链 OpenMP 的构建链接失败。

    缺陷下 `line[6:]` 把 `#if defined(_OPENMP)` 截成 `fined(_OPENMP)`，守卫
    消失而块体留下，发射码里就出现 `omp_get_num_threads`。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path, _OPENMP_UNIT, name="nth.F")
    text = cpp.read_text()
    assert "omp_get_num_threads" not in text.lower(), (
        "`omp_get_num_threads` 必须随 `#if defined(_OPENMP)` 整组消失 —— "
        "守卫被截断而块体存活，就会留下未定义符号：\n" + text)
    # A lone #if whose #endif was absorbed would swallow the body.
    assert text.count("#if") == text.count("#endif"), (
        "`#if` 与 `#endif` 必须配对（孤儿守卫会吞掉整个函数体）：\n" + text)
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, (
        "该单元应编译通过（未定义 `_OPENMP` 时整组被裁掉）：\n"
        + rc.stderr[:2000])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
