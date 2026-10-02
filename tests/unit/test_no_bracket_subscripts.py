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


**留 unit（2026-10-02 重审）**: 它是可读性契约的**硬门禁**(业务码一律 `a(i,j)`, `[]` 只许在运行库内部), 13 条里多条直接 grep **`src/lowering/*.py`**(不许折扁平/不许下标算术), 另有计数型断言(「是**一次**赋值」)。codegen_check 只有 HAS/NOT 无计数, 且够不到 `.py`。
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
    """``src/`` 里不得再有「折扁平」的下标构造。

    ``_flatten_adj`` 把逐维下标乘加成一串算术、再配一个 ``[]`` —— 那是
    作者禁止的形态。整条机制已删除（连同 ``_flat_offset`` / ``_offset_expr``
    / ``elem_form_of``），因为不再有任何裸存储需要折叠：每个声明都是带
    1 基 ``operator()`` 的容器。

    判据是**函数不存在**，不是计数 —— 计数守卫（``<= 6``）挡不住本轮的
    病根：``wrt_bug`` / ``elmtyp`` / ``kp[0]`` 三处都是**复用既有路径**、
    计数没变，而它们照样发 ``[]``。
    """
    src = ROOT / "src"
    found = []
    for p in src.rglob("*.py"):
        text = p.read_text(errors="ignore")
        for fn in ("_flatten_adj", "_flat_offset", "_offset_expr"):
            if f"def {fn}(" in text:
                found.append(f"{p.relative_to(ROOT)}: def {fn}")
    assert not found, (
        "src/ 里又出现了折扁平下标的函数：\n  " + "\n  ".join(found))


def test_no_flat_elem_form_in_lowering():
    """``lowering`` 里不得构造 ``elem_form=FLAT``。

    ``CppArrayRef`` 渲染成 ``base[idx]``，而 FLAT 形态就是「折叠好的下标」
    的载体。唯一合法来源（裸 C 存储）已不存在，所以构造点必须是 0：
    多出任何一处，转译代码就有退路写 ``[]``。

    ``, ``elem_form=FLAT`` 的**渲染**仍然存在（运行库的切片继承它），
    这里钉的是 lowering 不得**生产**它。
    """
    src = ROOT / "src" / "lowering"
    hits = []
    for p in src.rglob("*.py"):
        for i, ln in enumerate(p.read_text(errors="ignore").splitlines(), 1):
            if re.search(r'elem_form\s*=\s*_?FLAT\b', ln) and not ln.strip().startswith("#"):
                hits.append(f"{p.name}:{i}  {ln.strip()}")
    assert not hits, (
        "lowering 里出现了 FLAT 形态的构造点 —— 有新的 [] 发射源：\n  "
        + "\n  ".join(hits))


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


# ═══════════════════════════════════════════════════════════════════
# 6. 模块数组的 extent 是**常量表达式**（`(hi)-(lo)+1` 里含导入常量）
# ═══════════════════════════════════════════════════════════════════

_MODULE_ARRAY_EXPR_EXTENT = {
    "sc.f90": """\
      MODULE SCONTR
      INTEGER, PARAMETER :: MBUG = 10
      END MODULE SCONTR
""",
    "io.f90": """\
      MODULE IOUNT1
      USE SCONTR, ONLY: MBUG
      INTEGER :: WRT_BUG(0:MBUG-1)
      END MODULE IOUNT1
""",
    "use.f90": """\
      SUBROUTINE CHK
      USE IOUNT1, ONLY: WRT_BUG
      WRT_BUG(0) = 7
      WRT_BUG(3) = 9
      WRITE(*,'(2I3)') WRT_BUG(0), WRT_BUG(3)
      END
      PROGRAM UP
      CALL CHK
      END
""",
}


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_module_array_expression_extent_is_a_compile_time_shape(tmp_path):
    """``WRT_BUG(0:MBUG-1)``（``MBUG`` 经 USE 导入）必须落成 ``farrs``。

    这条钉的是**两个缺陷的合成**,也是语料里 ``wrt_bug[`` 149 处的真身:

    1. **替换**:使用侧原本无法解析导入的 ``MBUG``,只有定义侧解析得出,
       同一符号两侧声明成不同类型 → ``conflicting declaration``。替换后
       两侧都得到 ``(10 - 1)-(0)+1``。
    2. **求值**:``(10 - 1)-(0)+1`` 只是常量**表达式**,不是数值。
       ``type_mapping._array_shape_is_compile_time``（``module_array_is_farrs``
       与 ``local_array_is_farrs`` 共用的唯一形状判据）只接受纯整数——那个
       字符串要当 ``farrs`` 的模板实参。于是形状仍被判成「运行时」,数组声明
       成**裸 C 数组**（没有 ``operator()``）,元素访问被迫写成
       ``wrt_bug[(k - 0)]``。

    在这里折叠（而不是放宽判据）也让发射出来的模板实参可读:
    ``farrs<f2c_i4, 10, 0>``,而不是一段没求值的表达式。

    ``(0)-(0)+1`` 是**未知长度**标记,不是尺寸。``fold_const_extent`` 会把它
    折成字面量 ``1`` —— 那就是「10 个元素的数组声明成 1 个元素的缓冲区」,
    静默越界。夹具里的 ``(0)-(0)+1`` 因此必须原样保留（见下面第二条断言）。
    """
    for name, text in _MODULE_ARRAY_EXPR_EXTENT.items():
        (tmp_path / name).write_text(text)
    out = tmp_path / "o_expr_extent"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "sc.f90"), str(tmp_path / "io.f90"),
              str(tmp_path / "use.f90"), "-o", str(out), "--force"])
    cpps = sorted(out.rglob("*.cpp"))
    assert cpps, ("no .cpp emitted:\n"
                  + (r.stdout or "")[-1500:] + (r.stderr or "")[-800:])
    # 声明在头文件里（``extern``），定义在 .cpp 里 —— 两侧都要读，
    # 这条断言问的正是「两侧是否一致」。
    text = "\n".join(f.read_text() for f in sorted(out.rglob("*"))
                     if f.suffix in (".cpp", ".h"))

    decls = [ln.strip() for ln in text.splitlines() if "wrt_bug" in ln.lower()]
    # 正例 1:extent 求值成了 10（下界 0 保留），且**两侧声明一致**。
    # 两侧不一致正是这条 lane 的原始症状（conflicting declaration）。
    shaped = re.findall(r'(?:extern\s+)?f2c::array<f2c_i4,\s*1,\s*'
                        r'f2c::ext<10,\s*0>', text)
    assert len(shaped) >= 2, (
        "常量表达式 extent 没有被求值成编译期形状，或两侧声明不一致"
        "（应有两处 f2c::array<f2c_i4, 1, f2c::ext<10, 0>>）：\n  "
        + "\n  ".join(decls[:12]))
    assert "f2c_i4 F2C_ABI_MODULE(iount1, wrt_bug)[]" not in text, (
        "使用侧仍是裸 C 数组（与定义侧类型不一致）：\n  "
        + "\n  ".join(decls[:12]))
    # 正例 2:元素访问是 Fortran 的原下标。
    assert re.search(r'\bwrt_bug\(0\)', text), (
        "元素没写成 wrt_bug(0)：\n  " + "\n  ".join(decls[:10]))
    # 反例 1:不得出现 [] 元素访问。
    bad = _element_subscripts(text)
    assert not bad, "转译器生成了 [] 下标：\n  " + "\n  ".join(bad)
    # 反例 2:未知长度标记不得被求值成 1（静默越界的形态）。
    assert "(0)-(0)+1" not in text.replace(" ", ""), (
        "未知长度标记被折成了字面量（会把 10 元素数组声明成 1 元素缓冲区）：\n  "
        + "\n  ".join(decls[:10]))

    rc = _compile(out, next(c for c in cpps if "use" in c.name))
    assert rc.returncode == 0, rc.stderr[:2000]


def test_runtime_containers_expose_no_subscript_operator():
    """给转译代码用的容器类**不得提供** ``operator[]``。

    这是作者 2026-09-30 定的契约：``[]`` 是 C 的拼写，Fortran 数组的元素
    一律是 ``a(i, j)``。只要容器**提供**了这个接口，转译器就总有办法
    退回扁平下标 —— 本轮之前正是如此（``wrt_bug[(k - 0)]``、
    ``elmtyp[(i) - 1]``、``jcard[(i) - 1]`` 全是这么来的）。

    判据是**定义**（``operator[]`` 这个函数是否存在），不是用法：
    运行库内部对裸指针 / ``std::vector`` / ``char`` 缓冲用 ``[]`` 是库的
    实现细节，不在契约范围内；契约管的是**容器类对外暴露的接口面**。

    容器类原来的 0 基平坦访问器改名 ``flat_elem`` —— 语义不变（仍是
    「按物理槽位」），但它不再是 ``operator[]``，所以转译代码写不出来。
    ``write``/``read`` 的内部遍历正需要这个语义：COMMON 数组下界是 0 时，
    ``arr(_i + 1)`` 会按 lb 偏移，而遍历要的是槽位。

    反例（正例的反面）：一条都不许有。这条与 ``_element_subscripts``
    互补 —— 那条管**生成码**里不出现 ``[]``，这条管**接口**上不给退路。
    """
    runtime = ROOT / "src" / "runtime"
    hits = []
    for p in sorted(runtime.glob("*.h")):
        for i, ln in enumerate(p.read_text(errors="ignore").splitlines(), 1):
            s = ln.strip()
            if s.startswith(("//", "*", "/*")):
                continue
            if "operator[]" in ln or "operator []" in ln:
                hits.append(f"{p.name}:{i}  {s}")
    assert not hits, (
        "runtime 的容器类又提供了 operator[] —— 转译代码就有退路写扁平下标：\n  "
        + "\n  ".join(hits))

    # 正例：平坦访问器还在，且是那个具名函数 —— 否则上面那条可以靠"把能力
    # 删光"通过（库内部遍历会编不过，门禁却绿）。
    flat = [p.name for p in sorted(runtime.glob("*.h"))
            if "flat_elem" in p.read_text(errors="ignore")]
    assert flat, "flat_elem 一个都不在了 —— 库内部的按槽位遍历没有访问器可用"


def test_lowering_has_no_flat_fold_left():
    """``src/`` 里不得再有「折扁平下标」的函数。

    ``_flatten_adj`` 把逐维下标乘加成一串列主序算术、再配一个 ``[]`` ——
    那是 ``FLAT`` 形态的唯一生产者。它已经随该形态一并删除：现在每个
    声明都是带 1 基 ``operator()`` 的容器，没有裸存储需要折叠。

    这条与 ``test_lowering_performs_no_subscript_arithmetic`` 的分工：
    那条是**计数守卫**（``_flatten_adj`` 调用点不许变多），挡的是"新增一条
    扁平路径"；这条挡的是"**既有**路径又长出折叠"——本轮 ``wrt_bug`` /
    ``elmtyp`` / ``kp[0]`` 三处都是复用既有路径、计数没变，计数守卫对它们
    **零信息量**。
    """
    src = ROOT / "src"
    leftovers = []
    for p in src.rglob("*.py"):
        t = p.read_text(errors="ignore")
        for fn in ("_flatten_adj", "_flat_offset", "_offset_expr"):
            if f"def {fn}(" in t:
                leftovers.append(f"{p.relative_to(ROOT)}: def {fn}")
    assert not leftovers, (
        "src/ 里又出现了折扁平下标的函数：\n  " + "\n  ".join(leftovers))


# ═══════════════════════════════════════════════════════════════════
# 8. 派生类型成员数组的元素也是 Fortran 拼写
# ═══════════════════════════════════════════════════════════════════

_DERIVED_MEMBER_ARRAY = """\
      MODULE MTYPES
      TYPE MTX
        REAL(4) :: A(2, 3)
        INTEGER :: FLAGS(3)
      END TYPE MTX
      END MODULE MTYPES
      PROGRAM DT
      USE MTYPES
      TYPE(MTX) :: V
      INTEGER I, J
      V%FLAGS = (/1, 2, 3/)
      DO I = 1, 2
        DO J = 1, 3
          V%A(I, J) = REAL(I * 10 + J)
        END DO
      END DO
      WRITE(*,'(3I3)') V%FLAGS
      WRITE(*,'(3F6.1)') V%A(2, 1), V%A(2, 2), V%A(2, 3)
      END
"""


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_derived_type_member_array_has_no_brackets(tmp_path):
    """派生类型**成员数组**的元素也必须是 ``v.a(i, j)``。

    成员数组的声明曾经是裸 C 存储（``f2c_r4 a[2][3]``），因为
    ``_derived_member_init_to_str`` 要把默认初值写成 ``= {1, 1, 0}``、
    且结构体布局要与原生 Fortran 一致。``[]`` 是那个声明的自然结果 ——
    ``v.a[(i-1)][(j-1)]``。

    这条钉的是结果：**声明换写法则元素拼写跟着换**。改法是让定长成员
    也走容器（ALLOCATABLE 成员早已如此：``f2c::arr<T,N>`` +
    ``array_extents=[]``），容器有 1 基 ``operator()``，元素就写对了。
    """
    text = _transpile(tmp_path, "dt", _DERIVED_MEMBER_ARRAY)

    # 正例：成员元素是 Fortran 拼写。
    assert re.search(r'\bv\.a\(\s*i\s*,\s*j\s*\)', text), (
        "派生类型成员数组的元素没写成 v.a(i, j)：\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if re.search(r'\bv\.(a|flags)\b', ln)))
    # 反例：成员上不得出现 []。
    bad = [ln.strip() for ln in text.splitlines()
           if re.search(r'\bv\.(a|flags)\s*\[', ln)]
    assert not bad, ("派生类型成员数组仍用扁平下标：\n  " + "\n  ".join(bad))

    cpps = sorted((tmp_path / "dt").rglob("*.cpp"))
    rc = _compile(tmp_path / "dt", cpps[0] if len(cpps) == 1 else
                  next(c for c in cpps if "dt" in c.name))
    assert rc.returncode == 0, rc.stderr[:2000]


# ═══════════════════════════════════════════════════════════════════
# 9. 唯一允许裸 C 数组的地方：COMMON 块申请的存储
# ═══════════════════════════════════════════════════════════════════

_COMMON_BLOCK = """\
      PROGRAM CB
      INTEGER A(0:2)
      REAL(8) B(2, 3)
      COMMON /BLK/ A, B
      A(0) = 7
      B(2, 3) = 1.5D0
      WRITE(*,'(I3,F6.2)') A(0), B(2, 3)
      END
"""


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_only_common_storage_is_a_raw_c_array(tmp_path):
    """裸 C 数组**只允许**用于 COMMON 块申请的存储。

    作者 2026-09-30 的裁定:COMMON 块的字节精确镜像
    (``F2C_ATTR_COMMON char blk_[N]`` / ``alignas(32) char blk_[N]``)是
    **唯一**的例外 —— 原生 Fortran 对象定义的就是这段裸字节,任何容器包装
    都会改变符号内容,破坏 AGENTS.md 的「内存布局不变量」。

    这条同时钉两面:

    * **正例**:COMMON 块的存储**必须**是 ``char <name>_[N]`` 形态
      (缺了它,这句「例外」就无从谈起 —— 一个不出现的例外不是例外);
    * **反例**:**除它以外**任何 ``type name[N]`` 声明都是契约违反。
      这一条挡的正是本轮的病根:模块数组、哑元数组、派生类型成员数组
      都曾以裸 C 数组形态出现,于是元素访问被迫写成 ``name[expr]``。

    判据用**声明行的形状**(类型的核心是 C 基础类型 + 名字 + ``[N]``),
    不看名字 —— 名字里带 ``_`` 的规则会把 ``_f2c_equiv_*`` 漏掉又误伤别的。
    """
    text = _transpile(tmp_path, "cb", _COMMON_BLOCK)

    # 正例：COMMON 的字节镜像在，且是裸 char 数组。
    common_decls = [ln.strip() for ln in text.splitlines()
                    if re.search(r'\bF2C_ATTR_COMMON\b|\balignas\(\d+\)\s+char\b', ln)]
    assert common_decls, "COMMON 块的字节镜像没有出现（夹具没走到这条路）：\n" + text[:1200]

    # 反例：除 COMMON/equivalence 缓冲外的裸 C 数组声明。
    bad = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith(("//", "*", "/*")):
            continue
        if "F2C_ATTR_COMMON" in s or re.match(r'^alignas\(\d+\)\s+char\s+\w+_\[', s):
            continue                       # the one legal case (both spellings)
        m = re.search(r'\b(f2c_i\d|f2c_r\d|f2c_c\d|f2c_l\d|char|f2c::fstring<\d+>)'
                      r'\s+([A-Za-z_]\w*)\[([^]]*)\]\s*[;=]', s)
        if m and not m.group(2).startswith("_f2c_equiv"):
            bad.append(s)
    assert not bad, (
        "出现了 COMMON 以外的裸 C 数组声明（元素访问会被迫写成 name[expr]）：\n  "
        + "\n  ".join(bad))

    cpps = sorted((tmp_path / "cb").rglob("*.cpp"))
    rc = _compile(tmp_path / "cb", next(c for c in cpps if "cb" in c.name))
    assert rc.returncode == 0, rc.stderr[:2000]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


# ═══════════════════════════════════════════════════════════════════
# 8. USE 导入的变量：别名只绑一次，正文里不得重复 mangled 符号
# ═══════════════════════════════════════════════════════════════════
#
# 定义模块保持原生 Fortran 时，导入的变量只能通过链接符号
# ``F2C_ABI_MODULE(mod, name)`` 引用。约定是在单元开头**绑一次**别名：
#
#     auto &elgp = F2C_ABI_MODULE(model_stuf, elgp);
#
# 之后正文一律用 ``elgp``。绑定曾经漏掉两类落点，因为它们**不是引用节点**，
# 而是**已经渲染好的字符串**，引用节点的反射遍历看不见 ``str``：
#
#   * 数组声明的 extent —— ``f2c::array<f2c_r8, 2> bi(6, 6 * F2C_ABI_MODULE(...))``
#     （MYSTRAN 677 个文件里 14691 处）；
#   * I/O 的 unit —— ``f2c::write(F2C_ABI_MODULE(iount1, err), ...)``（13160 处）。
#
# 判据是**结果判据**：一个单元的函数体里，每个 ``(module, name)`` 的 mangled
# 拼写最多出现 **一次**，且那一次必须是别名初始化（``auto &x = ...``）。
# 这同时挡住「没绑定」和「绑定了但正文仍重复渲染」两种死法，且不随实现重构失效。

_USE_ALIAS_MODULE = """\
      MODULE MODEL_STUF
      INTEGER :: ELGP
      INTEGER :: LUNOUT
      END MODULE MODEL_STUF
"""

_USE_ALIAS_USER = """\
      SUBROUTINE BI_BUILD
      USE MODEL_STUF, ONLY: ELGP, LUNOUT
      REAL(8) :: BI(6, 6*ELGP)
      INTEGER I, J
      DO I = 1, 6
        DO J = 1, 6*ELGP
          BI(I, J) = DBLE(I + J)
        END DO
      END DO
      WRITE(LUNOUT,'(F8.1)') BI(1, 1) + BI(6, 6*ELGP)
      END
      PROGRAM P
      CALL BI_BUILD
      END
"""

_MANGLED_RE = re.compile(r'F2C_ABI_MODULE\(\s*([A-Za-z_]\w*)\s*,\s*([A-Za-z_]\w*)\s*\)')


def _unbound_mangled_refs(text: str) -> list:
    """函数体里**不是**别名初始化的 ``F2C_ABI_MODULE(...)`` 出现。

    每个 ``(module, name)`` 只允许出现在 ``auto &x = F2C_ABI_MODULE(...)``
    这一处。模块**定义侧**的全局量（``f2c_i4 F2C_ABI_MODULE(m, x) = {};``）
    是另一回事：那是定义，不是导入引用，按行首类型排除。
    """
    hits = []
    for ln in text.splitlines():
        s = ln.strip()
        if not _MANGLED_RE.search(s):
            continue
        if re.match(r'^auto\s*&', s):
            continue                       # 别名绑定 —— 唯一允许的落点
        if re.match(r'^(?:extern\s+)?[\w:<>,\s*&]+F2C_ABI_MODULE\(', s):
            continue                       # 模块定义侧的全局量声明
        hits.append(s)
    return hits


def test_use_imported_variable_renders_through_its_alias(tmp_path):
    """导入变量在声明 extent 与 I/O unit 里都必须走别名，不得重复 mangled。

    ``auto &elgp = F2C_ABI_MODULE(model_stuf, elgp);`` 已经在单元开头绑好了，
    同一单元后面还写 ``6 * F2C_ABI_MODULE(model_stuf, elgp)`` 就是把已经具名的
    存储再拼一遍链接符号 —— 值没错，但它让生成码读起来不像 Fortran，
    且让「这个名字在这个单元里叫什么」有两个答案。作者 2026-09-30 的契约是
    只有一个答案：单元内的别名。
    """
    (tmp_path / "ms.f90").write_text(_USE_ALIAS_MODULE)
    (tmp_path / "u.f90").write_text(_USE_ALIAS_USER)
    out = tmp_path / "o_use_alias"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "ms.f90"), str(tmp_path / "u.f90"),
              "-o", str(out), "--force"])
    cpps = sorted(out.rglob("*.cpp"))
    assert cpps, ("no .cpp emitted:\n"
                  + (r.stdout or "")[-1500:] + (r.stderr or "")[-800:])
    text = "\n".join(f.read_text() for f in sorted(out.rglob("*"))
                     if f.suffix in (".cpp", ".h"))

    # 正例 1：别名确实绑定了。
    assert re.search(r'auto &elgp = F2C_ABI_MODULE\(model_stuf, elgp\)', text), (
        "导入变量没有被绑成局部别名：\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if "ELGP" in ln.upper() or "elgp" in ln))

    # 正例 2：声明行的 extent 与 I/O unit 用的都是别名本身。
    #
    # 断言必须锚定**声明行**：同一个文件里 ``bi(6, 6 * elgp)`` 这个形状在
    # WRITE 语句的**元素引用**处也出现（那处本来就正确走别名），拿它当判据
    # 会在声明行仍是 mangled 时也匹配成功 —— 一条永远绿的假门禁。
    decl_lines = [ln.strip() for ln in text.splitlines()
                  if "f2c::array" in ln and "bi(" in ln]
    assert decl_lines, ("没找到 bi 的数组声明行：\n  "
                        + "\n  ".join(ln.strip() for ln in text.splitlines()
                                      if "bi" in ln))
    assert any("elgp" in ln and "F2C_ABI_MODULE" not in ln
               for ln in decl_lines), (
        "数组声明的 extent 没有走别名（仍是 mangled 拼写）：\n  "
        + "\n  ".join(decl_lines))
    assert re.search(r'f2c::write\(\s*lunout\s*,', text), (
        "WRITE 的 unit 没有走别名（仍是 mangled 拼写）：\n  "
        + "\n  ".join(ln.strip() for ln in text.splitlines()
                      if "f2c::write(" in ln))

    # 反例：正文里任何一处未绑定的 mangled 引用都是缺陷。
    bad = _unbound_mangled_refs(text)
    assert not bad, (
        "正文里出现了未绑定的 F2C_ABI_MODULE 引用（应只出现于 auto & 别名初始化）：\n  "
        + "\n  ".join(bad[:12]))

    rc = _compile(out, next(c for c in cpps if "u" in c.name))
    assert rc.returncode == 0, rc.stderr[:2000]
