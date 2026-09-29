"""假定大小哑元绑定为非拥有 ``f2c::arr``，不是裸指针。

``REAL A(LDA,*)`` / ``INTEGER IWORK(*)`` 的最后一维长度未知，C++ 侧原本
按**裸指针**恢复：

    f2c_i4* iwork = static_cast<f2c_i4*>(_p_iwork);

裸指针既没有 ``.slice()`` 也没有 ``operator()``，于是**每一个区段操作**
都成了特例 —— 读、列/行区段、整段写各自需要一条裸存储路径，而每次修复
只覆盖它当初写的那条：

    sgejsv.cpp:150: error: request for member 'slice' in 'iwork', which is of
      non-class type 'f2c_i4*' {aka 'int*'}
        iwork.slice(f2c::range{1, 3}) = 0;      <- sgejsv.f:590 IWORK(1:3) = 0
    sbdsvdx.cpp:413: error: 'z' cannot be used as a function
        z(_lv0, _lv1) = zero;                   <- sbdsvdx.f:775 Z(1:N*2,K+1:NS)=ZERO
    sbdsvdx.cpp:153: error: cannot convert 'f2c::arr<float, 1>' to 'void*'
        i = F2C_ABI_PROC(isamax)(f2c_arg(n), d, ...);   <- ISAMAX(N,D,1)

绑成 ``f2c::arr`` 之后，这些路径**同时**可用，因为 ``arr`` 本来就有这些成员。

**为什么末维填 1 就够（不变量，不是权宜）**：寻址永远不读末维 extent。

* ``operator()(i...)``: ``_idx += (is[d]-_lb[d]) * _stride; _stride *= _dims[d];``
  —— 末维的 ``_dims[N-1]`` 乘进 ``_stride`` 之后循环就结束了，无人再读。
* ``slice(range)``: 只用区段自身的 ``s``/``e`` 与 ``_lb[0]``，不读 ``_dims``。
* ``_slice_variadic_impl``: ``stride_src[d] = acc`` 在 ``acc *= _dims[d]``
  **之前**，故 ``_dims[N-1]`` 只影响一个不存在的 ``stride_src[N]``。

唯一读它的是 ``capacity()``（``∏_dims``），即**整体数组上下文** —— 而
假定大小哑元的整体数组上下文是**非法 Fortran**，gfortran 直接拒绝：

    A = 0     -> "The upper bound in the last dimension must appear in the
                  reference to the assumed size array"
    A(1:N)=0  -> 接受
    B = A     -> 同上（拒绝）

所以 extent 取 1（合法、非零，让 ``capacity()`` 对有意义的用法仍然成立）。

本文件的夹具全部**内联**（不再读取 ``benchmarks/`` 下的语料）：每一条都是
语料中首次暴露该缺陷那一处的**最小复现**，生成的代码与语料那一处**同一
形态**（见各夹具旁的出处注释）。既断言结构（不得出现裸指针声明），又断言
**与 gfortran 逐值相同** —— 结构断言只证明"不再是裸指针"，值断言才证明
"区段写对了位置、用对了主维"。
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


# 语料里覆盖四种形状的假定大小哑元（都曾被逐条路径补丁分别修过）。每条
# 下面的子程序是那一处的最小复现 —— 生成形态与语料同一处相同：
#   SETIW   sgejsv.f:590   IWORK(1:3) = 0          rank-1 整段写
#   SETZ    sbdsvdx.f:775  Z(1:N*2,K+1:NS) = ZERO  rank-2 区段写
#   SCALED  （提交信息里"合法"的那条）D(1:N) = 0   rank-1 区段写
#   AMAX    sbdsvdx.f:357  I = ISAMAX(N, D, 1)     表达式形态：整个哑元作实参
#   PASSD   sgejsv.f:413   CALL SGEQP3(..., IWORK, .) 语句形态：整个哑元作实参
#   CPYH    slaqz2.f:192   H = B(IHI-1:IHI,IHI-2:IHI) rank-2 目标 ← rank-1 视图
ASSUMED_SRC = """\
      SUBROUTINE SETIW( IWORK, N )
      INTEGER N
      INTEGER IWORK(*)
      IWORK(1:3) = 0
      END

      SUBROUTINE SETZ( Z, LDZ, N, K, NS )
      INTEGER LDZ, N, K, NS
      REAL    Z(LDZ, *)
      Z( 1:N*2, K+1:NS ) = 0.0
      END

      SUBROUTINE AMAX( N, D, I )
      INTEGER N, I, ISAMAX
      REAL    D(*)
      EXTERNAL ISAMAX
      I = ISAMAX( N, D, 1 )
      END

      SUBROUTINE SCALED( N, D )
      INTEGER N
      REAL    D(*)
      D( 1:N ) = 0.0
      END

      SUBROUTINE PASSD( N, D )
      INTEGER N
      REAL    D(*)
      CALL SCALED( N, D )
      END

      SUBROUTINE CPYH( B, LDB, IHI, H )
      INTEGER LDB, IHI
      REAL    B(LDB, *), H(2, 3)
      H = B( IHI-1:IHI, IHI-2:IHI )
      END
"""

# (单元, 假定大小哑元) —— 每一个都必须由 ``void*`` 槽位**构造**出视图，
# 而不是由裸指针强转恢复。
ASSUMED_UNITS = (
    ("setiw", "iwork"),
    ("setz", "z"),
    ("amax", "d"),
    ("scaled", "d"),
    ("passd", "d"),
    ("cpyh", "b"),
)


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_assumed_size_dummies_bind_as_non_owning_arr(tmp_path):
    """假定大小哑元必须是非拥有数组视图，且生成代码可编译。"""
    f = tmp_path / "assumed.f"
    f.write_text(ASSUMED_SRC)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    text = "\n".join(c.read_text() for c in cpp)

    # 结构：不得再出现"假定大小哑元是裸指针"的 deref。
    # 该形态是 ``T* name = static_cast<T*>(_p_name);``，只针对哑元
    # （局部变量也用 static_cast，但源是别的），所以按 _p_ 限定。
    bare = [ln.strip() for ln in text.splitlines()
            if re.search(r'\w+\*\s+\w+\s*=\s*static_cast<\w+\*>\(_p_\w+\)', ln)]
    assert not bare, (
        "假定大小哑元仍被恢复成裸指针 —— 它没有 .slice()/operator()，"
        "会让每个区段操作都成为特例：\n  " + "\n  ".join(bare))

    # 正向：每个（单元, 哑元）都要有"从 void* 槽位构造视图"的那条语句。
    # 只有它存在，"不得是裸指针"才有意义 —— 否则单元缺失时上面的断言空过。
    for unit, dummy in ASSUMED_UNITS:
        body = _unit_body(text, unit)
        assert body, f"{unit} 没有出现在生成代码里"
        bind = [ln.strip() for ln in body.splitlines()
                if re.search(rf'_p_{dummy}\b', ln) and "static_cast<" in ln]
        assert bind, (
            f"{unit}: 生成代码里找不到由 void* 槽位绑定哑元 {dummy} 的语句"
            " —— 夹具没有被真正转译，结构断言会空过")
        assert all(re.search(rf'\b{dummy}\s*\(', ln) for ln in bind), (
            f"{unit}: 假定大小哑元 {dummy} 由裸指针恢复，而不是从 void* 槽位"
            "构造的数组视图（裸指针没有 .slice()/operator()）：\n  "
            + "\n  ".join(bind))

    # 行为：能编译（裸指针形态在这几个单元上正是编译错 —— iwork.slice /
    # z(_lv0,_lv1) / b.slice）
    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "生成的 C++ 未通过编译：\n" + rc.stderr[:2500])


# ── 值断言：区段写必须落在正确的列（用声明的主维，不是区段长度）──────────
VALUE_SRC = """\
      PROGRAM V
      INTEGER :: I, J
      REAL    :: Z(6, 4)
      DO J = 1, 4
         DO I = 1, 6
            Z(I, J) = -1.0
         END DO
      END DO
      CALL SETZ( Z, 6, 3, 2, 4 )
      WRITE(*,'(24F6.1)') ((Z(I,J), I = 1, 6), J = 1, 4)
      END PROGRAM V

      SUBROUTINE SETZ( Z, LDZ, N, K, NS )
      INTEGER :: LDZ, N, K, NS
      REAL    :: Z(LDZ, *)
      REAL    :: S(4)
      S(1:4) = -1.0
      Z( 1:N*2, K+1:NS ) = 0.0
      S( K+1:NS ) = 7.0
      WRITE(*,'(4F6.1)') S
      END SUBROUTINE SETZ
"""


@pytest.mark.skipif(shutil.which("gfortran") is None, reason="needs gfortran")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_assumed_size_section_write_lands_in_the_right_columns(tmp_path):
    """``Z(1:N*2,K+1:NS)=0`` 与 ``S(K+1:NS)=7`` 必须与 gfortran 逐值相同。

    主维用**声明的 LDZ**（=6），不是区段长度 —— 用区段长度会假定连续步长
    而写进错误的列（R23 量过 42.0/13.0 vs gfortran 的 24.0/34.0）。

    夹具出处：sbdsvdx.f:775 ``Z(1:N*2,K+1:NS) = ZERO``。
    """
    f = tmp_path / "v.f90"
    f.write_text(VALUE_SRC)

    gexe = tmp_path / "vg"
    r = _run(["gfortran", "-o", str(gexe), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:800]}"
    want = _run([str(gexe)]).stdout.split()

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-500:])

    exe = tmp_path / "vcpp"
    rc = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
               "-I", str(ROOT / "src"), "-o", str(exe)] + [str(c) for c in cpp])
    assert rc.returncode == 0, (
        "生成的 C++ 未通过编译：\n" + rc.stderr[:2000])

    got = _run([str(exe)]).stdout.split()
    assert got == want, (
        f"值不一致：gfortran\n  {want}\n生成代码\n  {got}\n"
        "—— 主维或区段边界用错了")


# 标量下标版本的夹具：假定大小哑元 ``Z(LDZ,*)`` 上直接写 ``Z(I,1)`` /
# ``Z(I,2)``。主维 LDZ=6 与循环上界 N=3 **不相等**，所以任何"用区段长度当
# 步长"的错误都会把第 2 列的值写进错误的位置，值断言能看出来。
SCALAR_SRC = """\
      PROGRAM W
      INTEGER :: I, J
      REAL    :: Z(6, 4)
      DO J = 1, 4
         DO I = 1, 6
            Z(I, J) = -1.0
         END DO
      END DO
      CALL FILLZ( Z, 6, 3 )
      WRITE(*,'(24F6.1)') ((Z(I,J), I = 1, 6), J = 1, 4)
      END PROGRAM W

      SUBROUTINE FILLZ( Z, LDZ, N )
      INTEGER :: LDZ, N
      REAL    :: Z(LDZ, *)
      INTEGER :: I
      DO I = 1, N
         Z(I, 1) = REAL(I)
         Z(I, 2) = -REAL(I)
      END DO
      END SUBROUTINE FILLZ
"""


def _unit_body(text: str, unit: str) -> str:
    """The emitted C++ body of ``unit``, ending at its closing brace.

    The terminator is a line consisting of ``}`` alone (how the emitter closes
    every function) — *not* the next ``F2C_ABI_PROC(`` signature, which would
    run past a unit emitted as ``void MAIN__()`` and swallow the rest of the
    file (that is what made the local-array control assertion below fail).
    """
    m = re.search(rf'^void (?:F2C_ABI_PROC\({unit}\)|{unit})\s*\(.*?^\}}$',
                  text, re.S | re.M)
    return m.group(0) if m else ""


def test_assumed_size_scalar_subscripts_keep_fortran_form(tmp_path):
    """假定大小哑元的标量下标要写成 ``z(i, j)``，不是展平的 ``z[...]``。

    同一份夹具（``Z(LDZ,*)``）此前渲染成

        z[((i-1))*((1)*(ldz))+((1-1))]        // Z(I,1)

    算术上是对的（rank-2 的 ``*`` 只进 capacity，不进步长），但读的人要
    心算一遍列主序偏移才能认出这是 ``Z(I,1)``。``operator()`` 的 ``_lb``
    就是同一个符号的 lower bound（``abi.calling._arr_view_deref`` 与
    ``_param_subscript_info`` 读的是同一个 ``CppArrayType.lower_bounds``），
    所以 ``(idx - _lb)`` 与展平式逐位相同 —— 下一条测试把值钉住。

    断言**限定在 fillz 体内**：同一文件里 ``main__`` 的 ``Z(6,4)`` 是常量界
    的数值型**局部量**，那里展平是实测 2.7-2.9x 的收益
    （``perf_gauss2_complex``），必须继续保持展平。
    """
    f = tmp_path / "w.f90"
    f.write_text(SCALAR_SRC)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-500:])
    text = "\n".join(c.read_text() for c in cpp)

    body = _unit_body(text, "fillz")
    assert body, "fillz 没有出现在生成代码里"
    assert "z(i, 1)" in body and "z(i, 2)" in body, (
        "假定大小哑元的标量下标没有写成 Fortran 形态 z(i, j)；"
        "fillz 体里 z 的下标是：\n  "
        + "\n  ".join(ln.strip() for ln in body.splitlines()
                      if re.search(r'\bz[\[(]', ln))[:1200])
    assert not re.search(r'\bz\[', body), (
        "假定大小哑元仍在用展平 [] 下标：\n  "
        + "\n  ".join(ln.strip() for ln in body.splitlines()
                      if "z[" in ln)[:1200])

    # 常量界数值型局部量：**一律** Fortran 形态。
    #
    # 这里原先钉的是「拼写跟随声明」——compile-time 形状的局部量（``farrs``，
    # 偏移编译期折叠）用 ``()``，runtime-extent 的（``arr``，extent 存活在
    # ``_dims``/``_lb`` 成员里，强制的 ``-fno-strict-aliasing`` 下每元素重新
    # 载入）保持扁平，后者实测 ~0.5%（MYSTRAN 485/485，各 3 轮交替：
    # 扁平 46.968-47.157s vs ``operator()`` 47.274-47.340s）。
    #
    # 作者 2026-09-29 的契约取代了这条折中：转译出的业务码**不得出现任何显式
    # ``operator[]``**，扁平下标的计算只允许在 runtime 里做（「阵列下标必须和
    # fortran 原代码一样」）。所以现在两个分支都钉 ``()``，断言反而更严——它
    # 无条件禁止 ``z[``，谁把扁平形态改回来都会红。那 ~0.5% 是明知而付的：
    # 契约的优先级是 正确性 > 可读性 > 性能，追回它是库层的事（plan §2 #2
    # 「开销由库层解决，不改接口」），不是靠让业务码退回扁平。
    main_body = _unit_body(text, "MAIN__")
    assert main_body, "MAIN__ 没有出现在生成代码里"
    assert re.search(r'\bz\(', main_body), (
        "局部量没有用 Fortran 形态 z(i, j)：\n  "
        + "\n  ".join(ln.strip() for ln in main_body.splitlines()
                      if re.search(r'\bz[\[(]', ln))[:1200])
    assert not re.search(r'\bz\[', main_body), (
        "局部量仍在用扁平 [] 下标——扁平计算属 runtime，业务码不得携带：\n  "
        + "\n  ".join(ln.strip() for ln in main_body.splitlines()
                      if "z[" in ln)[:1200])


@pytest.mark.skipif(shutil.which("gfortran") is None, reason="needs gfortran")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_assumed_size_scalar_subscripts_still_agree_with_gfortran(tmp_path):
    """``Z(I,1)`` 改成 ``z(i,1)`` 之后，逐值结果必须与 gfortran 相同。

    结构断言只证明"写法变了"；这条证明"位置没变"。下标从
    ``(idx - lb)``（展平、lb 写死为声明的下界）换成 ``operator()`` 自己减
    ``_lb``（运行时同一个值），若两者不同源就会在这里露出来。主维 LDZ=6
    与循环上界 N=3 不等，用错步长会立刻改变输出。
    """
    f = tmp_path / "w.f90"
    f.write_text(SCALAR_SRC)

    gexe = tmp_path / "wg"
    r = _run(["gfortran", "-o", str(gexe), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:800]}"
    want = _run([str(gexe)]).stdout.split()
    assert want, "gfortran produced no output — the fixture is broken"

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-500:])

    exe = tmp_path / "wcpp"
    rc = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
               "-I", str(ROOT / "src"), "-o", str(exe)] + [str(c) for c in cpp])
    assert rc.returncode == 0, (
        "生成的 C++ 未通过编译：\n" + rc.stderr[:2000])

    got = _run([str(exe)]).stdout.split()
    assert got == want, (
        f"值不一致：gfortran\n  {want}\n生成代码\n  {got}\n"
        "—— 去扁平化改变了寻址（_lb 与 lowering 用的下界不同源）")


# 假定大小 **CHARACTER** 数组哑元 ``CHARACTER*(*) STRS(*)``：它的名字是一
# 个元素视图（``fstring_view``），``operator[]`` 给的是第 i 个**元素视图**，
# ``operator()`` 给的是 ``char&``。所以下标必须是 ``strs[...]``。
#
# 语料里跨到这条路的两条样本（``tests/e2e_single`` 的
# ``string_sub_array_passing`` 与 ``intrinsics_iargc_getarg``）在这里内联成
# 最小复现：``strs1(i)`` 的读/写，以及 ``getarg(i, buf(i))``。生成形态与那
# 两个样本同一处相同。
# (名字, 假定大小字符哑元, 源码)
CHAR_FIXTURES = (
    ("sub_array_passing", "strs", """\
      SUBROUTINE SHOWC( STRS )
      CHARACTER*(*) STRS(*)
      INTEGER I
      DO I = 1, 2
        WRITE(6, '(A)') STRS(I)
      END DO
      END

      SUBROUTINE FILLC( STRS )
      CHARACTER*(*) STRS(*)
      INTEGER I
      DO I = 1, 2
        STRS(I) = 'AbCd'
      END DO
      END

      PROGRAM SCP
      CHARACTER STRS2*4(2, 3)
      INTEGER J
      DO J = 1, 3
        CALL SHOWC( STRS2(1, J) )
        CALL FILLC( STRS2(1, J) )
      END DO
      END
"""),
    ("getarg", "buf", """\
      SUBROUTINE GRABC( N, BUF )
      CHARACTER BUF*(*)(*)
      INTEGER N, I
      N = IARGC()
      DO I = 1, N
        CALL GETARG( I, BUF(I) )
      END DO
      END

      PROGRAM GCP
      CHARACTER*4 BUFF(10)
      CALL GRABC( 1, BUFF )
      END
"""),
)


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_assumed_size_character_array_keeps_element_view_subscripts(tmp_path):
    """假定大小的 **CHARACTER** 数组必须用 ``()``，且不与数值哑元混为一谈。

    它的名字是一个**元素视图**：一个元素是一整个 CHARACTER（长度运行时才
    知道），不是 ``fstring_view`` 的单个 ``char``。所以绑定它的类型必须把
    元素作为取值返回 —— ``f2c::fstrs_view`` —— 而它的下标就是 Fortran 写的
    那个 ``STRS(I)``。

    这里曾经钉的是相反的形状：名字绑成裸 ``fstring_view``，元素靠它 **0 基**
    的 ``operator[]`` 取（``strs[i-1]``）。那个 ``- 1`` 是转译器在 Python 里
    做的下标算术，``[]`` 也不是任何 Fortran 源会写的东西 —— 两者都随绑定一起
    删掉了。

    值断言与编译断言要一起上，因为这两个夹具的形状正是编译错误的历史现场：

        strs(i) = "AbCd"     -> 元素视图的赋值（fstring_view ⇐ const char*）
        getarg(i, buf(i))    -> 元素视图作为 CHARACTER 实参

    绑成裸 ``fstring_view`` 时这两个形状都编不过；绑成单个 ``char&`` 也编不过。
    只有元素视图类型两个都成立 —— 所以「编译通过」在这里是内容断言，不是形式。
    """
    for name, view, source in CHAR_FIXTURES:
        f = tmp_path / f"{name}.f"
        f.write_text(source)

        out = tmp_path / name
        r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
                  str(f), "-o", str(out)])
        cpp = list(out.glob("*.cpp"))
        assert cpp, ("no .cpp emitted:\n"
                     + (r.stdout or "")[-1200:] + (r.stderr or "")[-500:])
        text = "\n".join(c.read_text() for c in cpp)

        # 形态断言收在**声明了元素视图的那个单元内**：同一个文件里 main 的
        # ``buf`` 是**局部** ``f2c::array<fstring<4>>``，它是另一个类型，
        # 不在本条的判定面内。声明行自身也含名字，同样排除。
        all_views: set[str] = set()          # 文件里所有元素视图名
        in_unit: dict[str, str] = {}         # 当前单元里声明过的名字
        bracket_form, call_form = [], []
        for ln in text.splitlines():
            t = ln.strip()
            m = re.match(r'[\w:]*fstrs_view\s+(\w+)\s*\(', t)
            if m:
                in_unit[m.group(1)] = t
                all_views.add(m.group(1))
                continue
            if t == "}":
                in_unit.clear()
                continue
            for nm in in_unit:
                if re.search(rf'\b{nm}\s*\[', t):
                    bracket_form.append(t)
                    break
                if re.search(rf'\b{nm}\s*\(', t):
                    call_form.append(t)
                    break
        # 正向：哑元确实被绑定成元素视图。缺了它，下面的两条都会空过
        # （夹具没被真正转译时也一样绿）。
        assert view in all_views, (
            f"{name}: 生成代码里没有把假定大小的字符数组哑元 {view} 绑定成"
            "元素视图 —— 夹具没有被真正转译")
        # 反例：不得出现 [] —— Fortran 的下标里没有方括号，而 0 基的
        # operator[] 正是被删掉的那个下标算术。
        assert not bracket_form, (
            f"{name}: 假定大小的字符数组用了 [] 下标（应为 Fortran 的 "
            "name(i)）：\n  " + "\n  ".join(bracket_form))
        # 正例：必须出现 Fortran 写的那个 name(i)。
        assert call_form, (
            f"{name}: 元素视图 {view} 没有任何 name(i) 形式的元素访问 —— "
            "夹具没跨到这条路")

        rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
                   "-I", str(ROOT / "src"), str(cpp[0])])
        assert rc.returncode == 0, (
            f"{name}: 生成的 C++ 未通过编译（元素视图的赋值 / CHARACTER "
            "实参正是这条路的判据）：\n" + rc.stderr[:2000])


def test_numeric_assumed_size_dummy_still_keeps_fortran_form(tmp_path):
    """对照组：**数值**假定大小哑元仍然走 ``()``（R92 的收益不能被一起回退）。

    与上一条同源但不同路：只有 ``f2c::arr`` 的 ``operator()`` 才与展平式
    逐位等价，字符元素数组不是。两条一起绿才说明守卫分对了。
    """
    f = tmp_path / "w.f90"
    f.write_text(SCALAR_SRC)          # SUBROUTINE FILLZ(Z, LDZ, N)，Z(LDZ,*)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-500:])
    body = _unit_body("\n".join(c.read_text() for c in cpp), "fillz")
    assert "z(i, 1)" in body and "z(i, 2)" in body, (
        "数值假定大小哑元被一并退回了 [] 形态 —— R92 的（）形态必须保留：\n  "
        + "\n  ".join(ln.strip() for ln in body.splitlines()
                      if re.search(r'\bz[\[(]', ln))[:800])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
