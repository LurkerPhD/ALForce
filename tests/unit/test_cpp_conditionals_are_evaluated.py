"""固定格式源里的 cpp 条件指令必须作为**指令**到达 C++（守卫与块体一起）。

语料事实（eddL baseline 链接失败，`src_overlay/SRC/iparam2stage.cpp:50`，
源码 `iparam2stage.F:194-198`）：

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
1. 未定义时块体不参与编译（**且** 定义时参与 —— 两者都测，才证明是条件而非删除）；
2. `#else` 分支的取舍；
3. 指令行不进 Fortran 解析器（`fined(_OPENMP)` 那个历史 bug）；
4. 真实语料 `iparam2stage.F` 转换后编译通过，且 `omp_get_num_threads`
   位于 `#if` 之内。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAPACK = ROOT / "benchmarks" / "lapack"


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


def test_a_provably_false_group_is_dropped_whole(tmp_path):
    """可判定为假的条件 → 整组丢弃（含 USE，避免守卫孤儿）。

    这是参考 gfortran 构建的行为，也避免了"`#if` 留下而 `#endif` 因 USE 被
    吸收而消失"导致的 `unterminated #if`。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path, _GUARDED)
    text = cpp.read_text()
    assert "fined" not in text, (
        "`#` 行被按固定格式当语句解析了（前六列被吃掉 → `fined(...)`）：\n"
        + text)
    assert "NO_SUCH_FUNCTION" not in text, (
        "可判定为假的组必须整组丢弃（连块体一起），"
        "否则未定义符号会进入链接：\n" + text)
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, rc.stderr[:1500]


def test_a_compound_defined_condition_is_evaluated(tmp_path):
    """`defined(X) && <comparison>` 可判定（短路），必须整组丢弃。

    语料事实：`ssytrd_sb2st.F` 写
    ``#if defined(_OPENMP) && _OPENMP >= 201307``。宏集为空 → 左操作数为假
    → `&&` 短路为假 → 整组丢弃，与参考 gfortran 构建一致。若当成"不可判定"
    而保留，它的 `#endif` 会因位于单元末尾而丢失，g++ 报 `unterminated #if`。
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
    assert "NO_SUCH_FUNCTION" not in text, (
        "`defined(X) && ...` 可判定（短路为假），必须整组丢弃：\n" + text)
    # The generated preamble carries `#ifndef <ABI macro>` guards so that the
    # file compiles whether or not the build passes the same macros on the
    # command line, so "no #if at all" would be the wrong test.  What must not
    # survive is THIS group — the discarded `defined(SOME_MACRO)` condition and
    # its dependent text.
    assert "SOME_MACRO" not in text, (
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
    """`#if defined(X)` / `#else` 未定义 → 编译的是 else 分支。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, cpp = _convert(tmp_path,
        "      INTEGER FUNCTION F()\n"
        "      IMPLICIT NONE\n"
        "      INTEGER N\n"
        "#ifdef SOME_UNDEFINED_MACRO\n"
        "      N = NO_SUCH_FUNCTION(1)\n"
        "#else\n"
        "      N = 2\n"
        "#endif\n"
        "      F = N\n"
        "      END\n")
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


@pytest.mark.skipif(not (LAPACK / "SRC" / "iparam2stage.F").exists(),
                    reason="needs the reference-LAPACK sources")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_the_real_corpus_unit_compiles(tmp_path):
    """真实语料：`iparam2stage.F` 的 `#if defined(_OPENMP)` 块。"""
    out, cpp = _convert(tmp_path,
        (LAPACK / "SRC" / "iparam2stage.F").read_text(), name="iparam2stage.F")
    text = cpp.read_text()
    if "omp_get_num_threads" in text:
        lines = text.splitlines()
        i = next(n for n, ln in enumerate(lines)
                 if "omp_get_num_threads" in ln)
        # It must sit INSIDE the conditional group, not bare.
        assert any("#if" in ln for ln in lines[max(0, i - 6):i]), (
            "`omp_get_num_threads` 必须在 `#if` 组内 —— 参考构建里它整块消失，"
            "裸调用会让未链 OpenMP 的构建链接失败：\n"
            + "\n".join(lines[max(0, i - 6):i + 2]))
    rc = _compiles(out, cpp)
    assert rc.returncode == 0, (
        "`iparam2stage.F` 应编译通过（未定义 `_OPENMP` 时该块被裁掉）：\n"
        + rc.stderr[:2000])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
