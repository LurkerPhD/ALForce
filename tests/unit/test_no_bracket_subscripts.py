"""转译码里不得出现 ``[]`` 下标 —— 下标必须是 Fortran 原样。

作者 2026-09-29 定的契约：

* 业务码的数组元素一律 ``a(i, j)``；
* ``[]`` 只允许出现在**运行库内部**，不得由转译器生成；
* ``.py`` 里不得做下标算术（不折扁平、不减 1）；
* CHARACTER 与 Fortran 一致是 **1 基**。

本文件是这些契约的**硬门禁**：每条断言都同时给正例（必须出现的形态）与
反例（禁止出现的形态）。缺正例的断言在夹具没被真正转译时会**空过**——
那正是本轮之前三条守卫同时"通过"却仍有 74 处 ``[]`` 的原因。

## 为什么每条都要有自己的最小夹具

判据必须跨到**产它的那条代码路径**，否则样本同构（记忆
``gate-samples-must-cross-the-code-path``）。本文件的四条各走一条不同的路：

| 夹具 | 路径 | 曾经的坏形态 |
| --- | --- | --- |
| ``fstrs``   | 假定长度字符数组哑元 → ``fstrs_view`` | ``jcard[(i) - 1]`` |
| ``charslice`` | 字符元素数组整段写 → ``slice`` | ``x[(_lv - 1)] = "Y"`` |
| ``param``   | PARAMETER 数组作实参 | ``f2c::array<int>`` 传给 ``void*`` |
| ``common``  | COMMON 块字节缓冲 | 裸 C 数组（**允许**，见下） |

## COMMON 块的 ``[]`` 是契约，不是漏改

``common_blocks.cpp`` 里 ``char debug_[96]`` 是 COMMON 块的**字节精确镜像**：
原生 Fortran 对象定义的就是这段裸字节，任何包装都会改变符号内容，破坏
AGENTS.md 的「内存布局不变量」。那里的 ``[]`` 是**声明**，不是元素访问，
故本文件的判定只针对**表达式里的元素访问**。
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
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


def _transpile(tmp_path: Path, name: str, source: str) -> str:
    """转译 *source*，返回生成的 C++ 文本（并断言确实生成了）。"""
    f = tmp_path / f"{name}.f90"
    f.write_text(source)
    out = tmp_path / name
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = sorted(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-800:])
    return "\n".join(c.read_text() for c in cpp)


def _compile(out_dir: Path, cpp: Path):
    return _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out_dir),
                 "-I", str(ROOT / "src"), str(cpp)])


def _element_subscripts(text: str) -> list:
    """表达式里的 ``name[expr]`` 元素访问（声明除外）。

    只认带**圆括号下标**的形状（``name[...]``），并排除：
      * 声明/初始化行（``char debug_[96];``、``= {…}`` 的行首类型）；
      * COMMON 块的 ``alignas(...) char name_[N];``（裸字节镜像）。
    """
    hits = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith(("//", "/*", "*")):
            continue
        if re.search(r'\b(char|f2c_i\d|f2c_r\d|f2c_c\d)\s+\w+_\s*\[\d+\]', s):
            continue                      # COMMON 块 / 裸声明
        if re.match(r'^[\w:<>,*&\[\]\s]+\w+\s*(=|;)', s) and '[' in s \
                and '(' not in s.split('[')[0]:
            continue                      # 声明行
        for m in re.finditer(r'\b[A-Za-z_]\w*(?:\.\w+)?\[', s):
            hits.append(s)
            break
    return hits


# ═══════════════════════════════════════════════════════════════════
# 1. 假定长度 CHARACTER 数组哑元
# ═══════════════════════════════════════════════════════════════════

_CHAR_DUMMY = """\
      SUBROUTINE SHOWC(A, N)
      INTEGER N, I
      CHARACTER(LEN=*), INTENT(IN) :: A(N)
      DO I = 1, N
        WRITE(*,'(I2,1X,A)') I, A(I)
      END DO
      END
      SUBROUTINE FILLC(A, N)
      INTEGER N, I
      CHARACTER(LEN=*), INTENT(OUT) :: A(N)
      DO I = 1, N
        A(I) = 'AbCd'
      END DO
      END
      PROGRAM CD
      CHARACTER(6) :: B(2)
      CALL FILLC(B, 2)
      CALL SHOWC(B, 2)
      END
"""


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_runtime_length_char_array_dummy_has_no_brackets(tmp_path):
    """``CHARACTER(LEN=*) :: A(N)`` 的元素必须是 ``A(I)``，不得 ``a[(i)-1]``。

    这条钉的是最后一处由转译器生成的 ``[]``：哑元绑成**裸**
    ``fstring_view``，元素靠它 0 基的 ``operator[]`` 取，于是
    ``A(I)`` 变成 ``a[(i) - 1]`` —— 那个 ``- 1`` 是 Python 里的下标算术，
    ``[]`` 也不是任何 Fortran 源会写的东西。

    现在的绑定是 ``f2c::fstrs_view``：一个元素是**一整个 CHARACTER**
    （长度运行时才知道），所以 ``operator()(i)`` 返回元素视图 —— 1 基，
    与 Fortran 一致。``fstring_view`` 不能承担这个角色：它的
    ``operator()`` 早已是「第 i 个字符」。
    """
    text = _transpile(tmp_path, "cd", _CHAR_DUMMY)

    # 正例：绑定成了元素视图，且元素访问是 Fortran 的 A(I)。
    assert "f2c::fstrs_view a(" in text, (
        "假定长度字符数组哑元没有被绑定成元素视图：\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if "fstring_view" in ln or "fstrs_view" in ln))
    assert re.search(r'\ba\(i\)', text), (
        "没有出现 Fortran 形状的 A(I)：\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if re.search(r'\ba[\[(]', ln)))
    # 反例：不得出现 []，也不得出现减 1 的下标算术。
    bad = _element_subscripts(text)
    assert not bad, "转译器生成了 [] 下标：\n  " + "\n  ".join(bad)
    assert "a[(i) - 1]" not in text and "a[(i - 1)]" not in text

    out = tmp_path / "cd"
    rc = _compile(out, sorted(out.glob("*.cpp"))[0])
    assert rc.returncode == 0, rc.stderr[:2000]


# ═══════════════════════════════════════════════════════════════════
# 1b. 假定大小字符数组的 **元素子串** —— ASSUMED-SIZE × SUBSTRING
# ═══════════════════════════════════════════════════════════════════

_CHAR_DUMMY_SUBSTR = """\
      SUBROUTINE SUB(STRINGS)
      CHARACTER*(*) STRINGS(*)
      INTEGER I
      DO I = 1, 2
        CALL FOO(STRINGS(I)(2:2))
      END DO
      END
      SUBROUTINE FOO(A)
      CHARACTER*(*) A
      WRITE(*,'(A)') A
      END
      PROGRAM PS
      CHARACTER*3 STRINGS(2)
      STRINGS(1) = 'Abc'
      STRINGS(2) = 'dEF'
      CALL SUB(STRINGS)
      END
"""


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_assumed_size_char_array_element_substring(tmp_path):
    """``STRINGS(I)(2:2)`` —— 元素子串,必须经元素 ``operator()`` 取元素。

    这条是 ``tests/e2e_single/string_array.f`` 的形态,也是我第一版漏掉的样本:
    夹具只走到**普通**元素下标,没走到**元素子串**,于是第一个版本在四种配置
    下全红(``no match for operator[] (operand types are f2c::fstrs_view and
    int)``)。两个事实在这条路上**同时**成立、而且答案相反:

      * ``is_assumed_size`` 为真(``STRINGS(*)`` 末维是 binder 的占位),
        单看形状 ⇒ 没有视图可建 ⇒ ``FLAT``;
      * 但它的**声明**仍是 ``fstrs_view``(元素长度 <= 0),那个类型有元素
        ``operator()`` ⇒ ``OP_CALL``。

    声明说了算 —— 与 ``elem_form_of`` 的整条判据一致。
    """
    text = _transpile(tmp_path, "cds", _CHAR_DUMMY_SUBSTR)

    assert "f2c::fstrs_view strings(" in text, (
        "假定大小字符数组哑元没有被绑定成元素视图:\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if "fstring_view" in ln or "fstrs_view" in ln))
    # 正例:元素下标是 Fortran 的 strings(i),子串经它取出。
    assert re.search(r'\bstrings\(i\)', text), (
        "元素子串没有经元素 operator() 取元素:\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if re.search(r'\bstrings[\[(]', ln)))
    # 反例:不得出现 []。
    bad = _element_subscripts(text)
    assert not bad, "转译器生成了 [] 下标:\n  " + "\n  ".join(bad)
    assert "strings[(i) - 1]" not in text

    out = tmp_path / "cds"
    rc = _compile(out, sorted(out.glob("*.cpp"))[0])
    assert rc.returncode == 0, (
        "假定大小字符数组的元素子串未通过编译(这正是本条的判据):\n"
        + rc.stderr[:2000])


# ═══════════════════════════════════════════════════════════════════
# 2. 字符元素数组的整段写 —— 必须是区段赋值，不是逐字符循环
# ═══════════════════════════════════════════════════════════════════

_CHAR_SECTION = """\
      SUBROUTINE FIXED(A, N)
      INTEGER N, I
      CHARACTER(LEN=4), INTENT(OUT) :: A(N)
      A(1:N) = 'ab'
      DO I = 1, N
        WRITE(*,'(A)') A(I)
      END DO
      END
      SUBROUTINE ASSUMED(A, N)
      INTEGER N, I
      CHARACTER(LEN=*), INTENT(OUT) :: A(N)
      A(1:N) = 'q'
      DO I = 1, N
        WRITE(*,'(A)') A(I)
      END DO
      END
      PROGRAM CS
      CHARACTER(4) :: X(3)
      CHARACTER(7) :: Y(2)
      CALL FIXED(X, 3)
      CALL ASSUMED(Y, 2)
      END
"""


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_character_element_array_section_write_is_one_assignment(tmp_path):
    """``A(1:N) = 'ab'`` 是一次区段赋值，元素得到**整个** CHARACTER。

    Fortran 里 ``A(1:N) = 'ab'`` 把 ``'ab'`` 赋给**每个元素**；旧路径把
    它当成逐**字符**循环，写成 ``a[(_lv - 1)] = "ab";`` —— 既是 ``[]``，
    也是错的语义（一次只碰一个元素，且靠 0 基偏移）。这是 MYSTRAN
    OFP1/OFP2 ``WRITE_OGEL(1:NGRID) = 'Y'`` 的形状。
    """
    text = _transpile(tmp_path, "cs", _CHAR_SECTION)

    # 正例：两处（固定长度 / 假定长度）都是区段赋值。
    assert len(re.findall(r'\ba\(\{1, n\}\)', text)) == 2, (
        "字符元素数组的整段写没有落成区段赋值：\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if re.search(r'\ba[\[(]', ln)))
    # 反例：不得有逐元素循环，也不得有 []。
    assert "_lv" not in text, (
        "字符整段写仍被展开成逐元素循环：\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if "_lv" in ln))
    bad = _element_subscripts(text)
    assert not bad, "转译器生成了 [] 下标：\n  " + "\n  ".join(bad)

    out = tmp_path / "cs"
    rc = _compile(out, sorted(out.glob("*.cpp"))[0])
    assert rc.returncode == 0, rc.stderr[:2000]


# ═══════════════════════════════════════════════════════════════════
# 3. PARAMETER 数组作实参 —— 分类必须与声明同源
# ═══════════════════════════════════════════════════════════════════

_PARAM_ARG = """\
      SUBROUTINE TAKE(IX, N)
      INTEGER N, I
      INTEGER, INTENT(IN) :: IX(N)
      DO I = 1, N
        WRITE(*,'(I3)') IX(I)
      END DO
      END
      PROGRAM PA
      INTEGER, PARAMETER :: ID(4) = (/ 1, 2, 7, 8 /)
      CALL TAKE(ID, 4)
      END
"""


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_parameter_array_actual_argument_builds(tmp_path):
    """PARAMETER 数组作实参时，按**声明**决定传什么。

    编译期形状的 PARAMETER 数组现在声明成 ``f2c::array``（与其他定长数组
    同一个可读形态），于是实参要走 ``f2c_arg(id)``；分类若仍旧按
    「CppArrayType + 有 extents」推断，就会直接传数组对象给 ``void*``
    —— MYSTRAN BMQMEM 的 ``cannot convert 'f2c::array<int>' to 'void*'``。
    """
    text = _transpile(tmp_path, "pa", _PARAM_ARG)

    # 正例：元素访问是 Fortran 形状。
    assert "ix(i)" in text, (
        "PARAMETER 数组的元素访问不是 Fortran 形状：\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if re.search(r'\bix[\[(]', ln)))
    bad = _element_subscripts(text)
    assert not bad, "转译器生成了 [] 下标：\n  " + "\n  ".join(bad)

    out = tmp_path / "pa"
    rc = _compile(out, sorted(out.glob("*.cpp"))[0])
    assert rc.returncode == 0, (
        "PARAMETER 数组实参的分类与声明不一致（编译失败即为此类）：\n"
        + rc.stderr[:2000])


# ═══════════════════════════════════════════════════════════════════
# 4. .py 里不得做下标算术
# ═══════════════════════════════════════════════════════════════════

def test_lowering_performs_no_subscript_arithmetic():
    """``src/`` 里不得再出现「折扁平」的下标构造。

    ``_flatten_adj`` 把逐维下标乘加成一串算术、再配一个 ``[]``；那正是
    作者禁止的形态。它保留着**只为**裸 C 存储（``is_c_array``）服务，
    所以判据是「调用者只剩裸存储那几条」，而不是「函数不存在」。
    """
    src = ROOT / "src"
    callers = []
    for p in src.rglob("*.py"):
        for i, ln in enumerate(p.read_text(errors="ignore").splitlines(), 1):
            if "_flatten_adj(" in ln and "def _flatten_adj" not in ln:
                callers.append(f"{p.relative_to(ROOT)}:{i}")
    # 现存的 6 处，每一处都只服务**裸 C 存储**（没有 ``operator()`` 的
    # 声明），因此那一个 ``[]`` 是唯一可用的形态：
    #
    #   expr_hir 1646  _lower_cstyle_ref 的 FLAT 分支（elem_form_of 的答案）
    #   expr_hir 2091  模块数组，过了 elem_form_of(cat) == OP_CALL 之后
    #   expr_hir 2409  USE 导入的裸 external-module 数组元素子串
    #   stmt_hir 1280  同上，写侧
    #   stmt_hir 2254  区段循环的 ``is_bare`` 分支
    #   stmt_hir 2320  区段循环的 LHS，过了 elem_form_of 的 FLAT 判据
    #
    # 判据是**计数**：既有的 6 处都在 elem_form_of / is_bare_array_view 的
    # 判据之后，所以多出来的任何一处都意味着一条**新的、未经该判据的**
    # Python 侧下标算术。数字变了就必须逐条解释，而不是改数字。
    allowed = 6
    assert len(callers) <= allowed, (
        f"_flatten_adj 的调用者从 {allowed} 涨到 {len(callers)} —— "
        "新出现了一处 Python 侧的下标算术：\n  " + "\n  ".join(callers))


def test_no_flat_bracket_emission_in_lowering():
    """``[]`` 只能来自裸 C 存储，不能来自「折叠好的下标」。

    ``CppArrayRef`` 渲染成 ``base[idx]``。它的合法来源只有两类：
    裸 C 数组（``is_c_array``）、以及已经带 ``elem_form=FLAT`` 的
    裸存储路径。``elem_form=FLAT`` 的构造点数是这个契约的计数。
    """
    src = ROOT / "src" / "lowering"
    n = 0
    for p in src.rglob("*.py"):
        t = p.read_text(errors="ignore")
        n += len(re.findall(r'elem_form=FLAT|elem_form=_FLAT|== _FLAT', t))
    assert n <= 6, (
        f"lowering 里 FLAT 形态的构造点从 6 涨到 {n} —— 有新的 [] 发射源")


# ═══════════════════════════════════════════════════════════════════
# 5. 模块数组(跨文件/符号 extent)的元素与元素子串
# ═══════════════════════════════════════════════════════════════════

# 三个文件,因为这条路的判据就是「USE 导入的模块数组」——
# 模块和调用方放同一文件时 ``ext_info`` 为 None,根本走不到。
_MODULE_ARRAY = {
    "sc.f90": """\
      MODULE SCONTR
      INTEGER, PARAMETER :: METYPE = 3
      END MODULE SCONTR
""",
    "ms.f90": """\
      MODULE MODEL_STUF
      USE SCONTR, ONLY: METYPE
      CHARACTER(8) :: ELMTYP(METYPE) = (/'BAR     ','TRIA3   ','HEXA    '/)
      END MODULE MODEL_STUF
""",
    "use.f90": """\
      SUBROUTINE CHK
      USE MODEL_STUF, ONLY: ELMTYP
      INTEGER I, METYPE
      METYPE = 3
      DO I = 1, METYPE
        IF (ELMTYP(I)(1:5) == 'TRIA3') WRITE(*,'(A,I1)') 'T', I
        IF (ELMTYP(I)(1:4) == 'HEXA') WRITE(*,'(A,I1)') 'H', I
        IF (ELMTYP(I) == 'BAR     ') WRITE(*,'(A,I1)') 'B', I
      END DO
      END
      PROGRAM UP
      CALL CHK
      END
""",
}


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_module_array_element_and_substring(tmp_path):
    """USE 导入的模块数组:``ELMTYP(I)`` 与 ``ELMTYP(I)(1:5)`` 都不得出现 ``[]``。

    这条覆盖的是最隐蔽的一种:模块数组的 extent 来自**另一个模块的符号**
    (``CHARACTER(8) :: ELMTYP(METYPE)``,``METYPE`` 由 ``USE SCONTR`` 导入)。
    声明本身是正确的 ``farrs``(有 ``operator()``),但元素子串那条路只问了
    ``is_descriptor_view``,对 ``farrs`` 为假,于是掉到 ``[i - lb]`` ——
    **同一文件里同一个变量被写成两种形态**:

        elmtyp[(i) - 1]({1, 5})     <- 元素子串(坏)
        elmtyp(i)                   <- 普通元素(好)

    最小复现需要三个文件:模块和调用方同文件时 ``ext_info`` 为 None,
    走不到这条路。语料实测:MYSTRAN ``OFP3_STRN_NO_PCOMP.cpp`` 8 处。
    """
    for name, text in _MODULE_ARRAY.items():
        (tmp_path / name).write_text(text)
    out = tmp_path / "o_modarr"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "sc.f90"), str(tmp_path / "ms.f90"),
              str(tmp_path / "use.f90"), "-o", str(out), "--force"])
    cpps = sorted(out.rglob("*.cpp"))
    assert cpps, ("no .cpp emitted:\n"
                  + (r.stdout or "")[-1500:] + (r.stderr or "")[-800:])
    text = "\n".join(c.read_text() for c in cpps)

    # 正例:两种形态都写成 Fortran 的原下标。
    assert re.search(r'\belmtyp\(i\)', text), (
        "模块数组的普通元素没写成 elmtyp(i):\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if "elmtyp" in ln))
    assert re.search(r'\belmtyp\(i\)\(\{1, 5\}\)', text), (
        "模块数组的元素子串没写成 elmtyp(i)({{1, 5}}):\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if "elmtyp" in ln))
    # 反例:一个 [] 都不许有。
    bad = _element_subscripts(text)
    assert not bad, "转译器生成了 [] 下标:\n  " + "\n  ".join(bad)

    rc = _compile(out, cpps[0] if len(cpps) == 1 else
                  next(c for c in cpps if "use" in c.name))
    assert rc.returncode == 0, rc.stderr[:2000]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
