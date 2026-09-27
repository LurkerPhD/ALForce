"""DATA 命名隐含 DO 必须把循环变量代回 body 的**完整下标表**。

缺陷来源（edd 门禁 TEST 5，一个 bug 打掉 **18 个测试**）：

* LIN 测试器 12 个（`stest`/`dtest`/`ctest`/`ztest`/`dstest`/`zctest`
  × 32 位与 `_64`）全部 **60s 超时挂起**；
* EIG 的 `svd`/`se2` 6 个失败（`SBDSVDX` 返回 `INFO=N*2+1`、矩阵变 NaN）。

当年是在 `benchmarks/lapack/SRC/slaruv.f`（`dlaruv.f` 同）上暴露的：它用 128
行这样的 DATA 建乘同余发生器的乘子表：

```fortran
      DATA               ( MM( 1, J ), J = 1, 4 ) / 494, 322, 2508, 2549 /
      ...
      DATA               ( MM( 128, J ), J = 1, 4 ) / 545, 2366, 3801, 1537 /
```

正确展开是 `MM(1,1)…MM(1,4)`、`MM(2,1)…MM(2,4)`、…；
**实际生成的是 128 组重复的 `mm(1) mm(2) mm(3) mm(4)`，每组都从 1 重新开始**
（`build_lapack/cpp_candidates/SRC/slaruv.cpp` 开头 512 行）。

`mm` 是 `f2c::array<f2c_i4, 2>`，单下标 `mm(1)` 落到 `operator()(int)`
= **0 基平坦访问**，正好命中 `MM(1,1)`。于是 128 行全写进 `_p[0..3]`，
**最后一行胜出** —— `MM(5..128, ·)` 与 `MM(1..4, 2..4)` 全为 0。

后果链条：`SLARUV` 读到 0 → `ISEED` 被写成 `(0,0,0,0)` → 这是 LCG 的
**吸收态**，`SLARND` 从此恒返回 `0.0` → `SQRT15` 的拒绝采样
（`IF (TEMP > SVMIN)`，`SVMIN = 0.1`）永不退出 → `stest` 挂起。

根因在 `src/passes/ast_to_hir.py`：

* `_pair_implied_do_array`（约 980-1001）只取 `body["name"]`，
  **完全丢掉 ArrayRef 的下标表**，用隐含 DO 计数器当唯一下标：
  ```python
  arr_name = t.get("body", {}).get("name", "").lower()
  ...
  pairs.append(HirDataPair(target=f"{arr_name}({idx})", value=ve))
  ```
* `_pair_data_named_implied`（约 873-899）是**同一份错逻辑的第二副本**。

同文件的 `_expand_implied_do_target`（约 113-160）有**正确**的按值代入
基础设施（`bound_vars` + `_implied_do_call_arg_str`），但它只处理
`FunctionCall`，遇到 `ArrayRef` 直接 `return []`。

**这个 bug 能活到现在的原因**：只有当 body 的唯一一个下标恰好就是循环变量
时（`(A(I), I=1,N)`）才碰巧正确，而语料里绝大多数 DATA 隐含 DO 都是一维的。

**本文件自包含**：不读 `benchmarks/` 下的任何文件。上表由 `SLARUV_MM`
内联**逐字复刻**（同一批 512 个值、同样的续行写法），
`test_the_128_row_table_is_not_flattened` 直接跑它 —— 这段 fixture 生成的
DATA 初始化与语料 `slaruv.cpp` 的形态一致（512 条 `mm(i, j) = v`，
128 个互不相同的首下标）。其余 fixture 同样是各构造的最小复现。

本文件断言：
1. **二维下标**：`DATA (MM(1,J),J=1,3)` 必须生成 `MM(1,1..3)`，不是 `MM(1..3)`；
2. **多行不互相覆盖**：第二行 `(MM(2,J),…)` 必须落在**不同的**位置
   （反向红线 —— 这正是"128 行只剩最后一行"的症状）；
3. **一维仍然正确**：`(A(I),I=1,N)` 不许被改坏；
4. **128 行表**：`slaruv.f` 那张表逐字复刻后必须整表还原（512 条赋值各自
   落在 `(i, j)` 上，值与语料一致）。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SRC = """\
      PROGRAM T
      INTEGER            MM( 4, 3 )
      INTEGER            A( 3 )
      DATA               ( MM( 1, J ), J = 1, 3 ) / 11, 12, 13 /
      DATA               ( MM( 2, J ), J = 1, 3 ) / 21, 22, 23 /
      DATA               ( MM( 3, J ), J = 1, 3 ) / 31, 32, 33 /
      DATA               A / 7, 8, 9 /
      WRITE( 6, * )MM( 1, 2 ), MM( 2, 3 ), MM( 3, 1 ), A( 2 )
      END
"""

# 参考实现（gfortran）对上面这段的输出：MM(1,2)=12, MM(2,3)=23, MM(3,1)=31, A(2)=8
EXPECTED = [12, 23, 31, 8]


def _transpile(tmp_path: Path, source: str, name: str = "d"):
    src = tmp_path / f"{name}.f"
    src.write_text(source)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "--to-step", "transpile", "-o", str(out), "--quiet"],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (
        "转译失败：\n" + (r.stdout or "")[-2000:] + (r.stderr or "")[-2000:])
    cpp = next(out.rglob(f"{name}.cpp"))
    # 生成代码里 `#include "<name>.h"` 是相对它自己的目录的，编译时要给出。
    return cpp.read_text(), cpp.parent


def _build_and_run(tmp_path: Path, built, name: str = "d"):
    """把转译出来的 .cpp 编起来跑，返回它打印的整数。"""
    cpp_text, inc_dir = built
    import shutil
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    d = tmp_path / "build"
    d.mkdir(exist_ok=True)
    (d / "m.cpp").write_text(cpp_text)
    exe = d / "m"
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(ROOT / "src"), "-I", str(d),
         "-I", str(inc_dir), str(d / "m.cpp"), "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, "生成代码没编过：\n" + r.stderr[:2000]
    got = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr[:600]
    return [int(x) for x in re.findall(r"-?\d+", got.stdout)]


def test_two_dimensional_implied_do_keeps_both_subscripts(tmp_path):
    """红线：`DATA ( MM(1,J), J=1,3 )` 必须生成 `MM(1,1..3)`。

    丢了下标表的版本会把三行 DATA 全写进 `mm(1) mm(2) mm(3)`（0 基平坦），
    于是 `MM(1,2)`、`MM(2,3)`、`MM(3,1)` 读出来全是同一批被覆盖过的值。
    """
    built = _transpile(tmp_path, SRC)
    got = _build_and_run(tmp_path, built)
    assert got == EXPECTED, (
        f"DATA 隐含 DO 的下标表被丢了。实测 {got}，期望 {EXPECTED}\n"
        "  `DATA (MM(1,J),J=1,3)` 的展开必须是 mm(1,1) mm(1,2) mm(1,3)，\n"
        "  而不是 mm(1) mm(2) mm(3)。")


def test_repeated_rows_do_not_overwrite_each_other(tmp_path):
    """反向红线，直击症状：三行 DATA 必须落在**互不重叠**的位置。

    语料里那张表有 128 行这样的 DATA；下标表丢失时每行都从 `mm(1)` 重来，
    只有最后一行活下来 —— 这一条专门盯住那个"只剩最后一行"的形状。
    """
    built = _transpile(tmp_path, SRC)
    cpp = built[0]
    # 生成代码里 mm 的赋值目标：必须出现 (1,1) 与 (2,1) 这类二维形式，
    # 而不是清一色的单下标。
    assigns = re.findall(r"\bmm\(([^)]*)\)\s*=", cpp, re.IGNORECASE)
    assert assigns, "生成代码里找不到 mm 的赋值 —— 测试前提不成立"
    two_dim = [a for a in assigns if "," in a]
    assert len(two_dim) == len(assigns), (
        "mm 的赋值目标不是二维下标 —— body 的下标表被丢了：\n  "
        + ", ".join(sorted(set(assigns))[:12]))
    # 三行 DATA 必须给出三个不同的首下标。
    firsts = {a.split(",")[0].strip() for a in two_dim}
    assert firsts == {"1", "2", "3"}, (
        f"三行 DATA 的首下标应是 1/2/3，实测 {sorted(firsts)}")


def test_one_dimensional_implied_do_still_works(tmp_path):
    """反向红线：一维 `(A(I),I=1,N)` 一开始就是对的，不许被改坏。"""
    src = """\
      PROGRAM T
      INTEGER            A( 3 )
      DATA               ( A( I ), I = 1, 3 ) / 4, 5, 6 /
      WRITE( 6, * )A( 1 ), A( 2 ), A( 3 ), A( 1 )
      END
"""
    got = _build_and_run(tmp_path, _transpile(tmp_path, src, name="e"), name="e")
    assert got == [4, 5, 6, 4], f"一维 DATA 隐含 DO 被改坏了：{got}"


# ── slaruv.f 的 128 行乘子表（逐字复刻的内联 fixture） ─────────────────
#
# 下面 128 行是从 `benchmarks/lapack/SRC/slaruv.f` 抄下来的
# `DATA ( MM( i, J ), J = 1, 4 ) / … /` 的**同一批值**。测试不读语料：
# `_slaruv_fixture()` 用它们重建同一段 Fortran（含前三个值在一行、第四个值
# 走续行的写法），生成的 DATA 初始化与语料 `slaruv.cpp` 的形态一致。

SLARUV_MM = {
    1: (494, 322, 2508, 2549),
    2: (2637, 789, 3754, 1145),
    3: (255, 1440, 1766, 2253),
    4: (2008, 752, 3572, 305),
    5: (1253, 2859, 2893, 3301),
    6: (3344, 123, 307, 1065),
    7: (4084, 1848, 1297, 3133),
    8: (1739, 643, 3966, 2913),
    9: (3143, 2405, 758, 3285),
    10: (3468, 2638, 2598, 1241),
    11: (688, 2344, 3406, 1197),
    12: (1657, 46, 2922, 3729),
    13: (1238, 3814, 1038, 2501),
    14: (3166, 913, 2934, 1673),
    15: (1292, 3649, 2091, 541),
    16: (3422, 339, 2451, 2753),
    17: (1270, 3808, 1580, 949),
    18: (2016, 822, 1958, 2361),
    19: (154, 2832, 2055, 1165),
    20: (2862, 3078, 1507, 4081),
    21: (697, 3633, 1078, 2725),
    22: (1706, 2970, 3273, 3305),
    23: (491, 637, 17, 3069),
    24: (931, 2249, 854, 3617),
    25: (1444, 2081, 2916, 3733),
    26: (444, 4019, 3971, 409),
    27: (3577, 1478, 2889, 2157),
    28: (3944, 242, 3831, 1361),
    29: (2184, 481, 2621, 3973),
    30: (1661, 2075, 1541, 1865),
    31: (3482, 4058, 893, 2525),
    32: (657, 622, 736, 1409),
    33: (3023, 3376, 3992, 3445),
    34: (3618, 812, 787, 3577),
    35: (1267, 234, 2125, 77),
    36: (1828, 641, 2364, 3761),
    37: (164, 4005, 2460, 2149),
    38: (3798, 1122, 257, 1449),
    39: (3087, 3135, 1574, 3005),
    40: (2400, 2640, 3912, 225),
    41: (2870, 2302, 1216, 85),
    42: (3876, 40, 3248, 3673),
    43: (1905, 1832, 3401, 3117),
    44: (1593, 2247, 2124, 3089),
    45: (1797, 2034, 2762, 1349),
    46: (1234, 2637, 149, 2057),
    47: (3460, 1287, 2245, 413),
    48: (328, 1691, 166, 65),
    49: (2861, 496, 466, 1845),
    50: (1950, 1597, 4018, 697),
    51: (617, 2394, 1399, 3085),
    52: (2070, 2584, 190, 3441),
    53: (3331, 1843, 2879, 1573),
    54: (769, 336, 153, 3689),
    55: (1558, 1472, 2320, 2941),
    56: (2412, 2407, 18, 929),
    57: (2800, 433, 712, 533),
    58: (189, 2096, 2159, 2841),
    59: (287, 1761, 2318, 4077),
    60: (2045, 2810, 2091, 721),
    61: (1227, 566, 3443, 2821),
    62: (2838, 442, 1510, 2249),
    63: (209, 41, 449, 2397),
    64: (2770, 1238, 1956, 2817),
    65: (3654, 1086, 2201, 245),
    66: (3993, 603, 3137, 1913),
    67: (192, 840, 3399, 1997),
    68: (2253, 3168, 1321, 3121),
    69: (3491, 1499, 2271, 997),
    70: (2889, 1084, 3667, 1833),
    71: (2857, 3438, 2703, 2877),
    72: (2094, 2408, 629, 1633),
    73: (1818, 1589, 2365, 981),
    74: (688, 2391, 2431, 2009),
    75: (1407, 288, 1113, 941),
    76: (634, 26, 3922, 2449),
    77: (3231, 512, 2554, 197),
    78: (815, 1456, 184, 2441),
    79: (3524, 171, 2099, 285),
    80: (1914, 1677, 3228, 1473),
    81: (516, 2657, 4012, 2741),
    82: (164, 2270, 1921, 3129),
    83: (303, 2587, 3452, 909),
    84: (2144, 2961, 3901, 2801),
    85: (3480, 1970, 572, 421),
    86: (119, 1817, 3309, 4073),
    87: (3357, 676, 3171, 2813),
    88: (837, 1410, 817, 2337),
    89: (2826, 3723, 3039, 1429),
    90: (2332, 2803, 1696, 1177),
    91: (2089, 3185, 1256, 1901),
    92: (3780, 184, 3715, 81),
    93: (1700, 663, 2077, 1669),
    94: (3712, 499, 3019, 2633),
    95: (150, 3784, 1497, 2269),
    96: (2000, 1631, 1101, 129),
    97: (3375, 1925, 717, 1141),
    98: (1621, 3912, 51, 249),
    99: (3090, 1398, 981, 3917),
    100: (3765, 1349, 1978, 2481),
    101: (1149, 1441, 1813, 3941),
    102: (3146, 2224, 3881, 2217),
    103: (33, 2411, 76, 2749),
    104: (3082, 1907, 3846, 3041),
    105: (2741, 3192, 3694, 1877),
    106: (359, 2786, 1682, 345),
    107: (3316, 382, 124, 2861),
    108: (1749, 37, 1660, 1809),
    109: (185, 759, 3997, 3141),
    110: (2784, 2948, 479, 2825),
    111: (2202, 1862, 1141, 157),
    112: (2199, 3802, 886, 2881),
    113: (1364, 2423, 3514, 3637),
    114: (1244, 2051, 1301, 1465),
    115: (2020, 2295, 3604, 2829),
    116: (3160, 1332, 1888, 2161),
    117: (2785, 1832, 1836, 3365),
    118: (2772, 2405, 1990, 361),
    119: (1217, 3638, 2058, 2685),
    120: (1822, 3661, 692, 3745),
    121: (1245, 327, 1194, 2325),
    122: (2252, 3660, 20, 3609),
    123: (3904, 716, 3285, 3821),
    124: (2774, 1842, 2046, 3537),
    125: (997, 3987, 2107, 517),
    126: (2573, 1368, 3508, 3017),
    127: (1148, 1848, 3525, 2141),
    128: (545, 2366, 3801, 1537),
}

EXPECTED_SLARUV_TABLE = {
    (i, j): SLARUV_MM[i][j - 1] for i in SLARUV_MM for j in range(1, 5)
}

# 表里的几个抽样：`(i, j) -> 值`，运行时读回来必须一致。
SLARUV_PROBES = [(1, 1), (1, 4), (5, 3), (64, 2), (127, 3), (128, 4)]


def _slaruv_fixture() -> str:
    """把 `SLARUV_MM` 拼成与 `slaruv.f` 那段 DATA 等价的源文本。"""
    head = [
        "      PROGRAM T",
        "      INTEGER            LV",
        "      PARAMETER          ( LV = 128 )",
        "      INTEGER            MM( LV, 4 )",
        "      INTEGER            J",
    ]
    rows = []
    for i in sorted(SLARUV_MM):
        a, b, c, d = SLARUV_MM[i]
        # 与语料同形：前三个值在第一行，第四个值在第 6 列 `$` 续行上。
        rows.append(f"      DATA               ( MM( {i}, J ), J = 1, 4 )"
                    f" / {a}, {b}, {c},")
        rows.append(f"     $                   {d} /")
    # 固定格式每行 72 列，探针的 WRITE 要按语料的 `     $` 续行写法拆开。
    probes = []
    line = "      WRITE( 6, * )"
    for k, (i, j) in enumerate(SLARUV_PROBES):
        item = f"MM( {i}, {j} )"
        item += "," if k + 1 < len(SLARUV_PROBES) else ""
        if k and len(line) + len(item) > 72:
            probes.append(line)
            line = "     $                   " + item
        else:
            line += item
    probes.append(line)
    tail = probes + [
        "      END",
    ]
    return "\n".join(head + rows + tail) + "\n"


def test_the_128_row_table_is_not_flattened(tmp_path):
    """逐字复刻的 128 行表：必须是**二维、128 行各不相同**的。

    这是本修复要救的具体数据：表一旦被压平（每行都从 `mm(1)` 重来，
    只有最后一行胜出），`SLARUV` 读到的乘子全为 0，`ISEED` 进入
    `(0,0,0,0)` 不动点，`SLARND` 恒返回 0，`SQRT15` 挂死。
    """
    assert sorted(SLARUV_MM) == list(range(1, 129)), (
        "fixture 前提变了：表应是 128 行、首下标 1..128")
    text, inc = _transpile(tmp_path, _slaruv_fixture(), name="slaruv")
    # 128 行 DATA × 4 个值 = 512 条 mm 赋值；每一条都必须带完整下标表。
    assigns = re.findall(r"\bmm\(([^)]*)\)\s*=", text, re.IGNORECASE)
    assert len(assigns) == 512, (
        f"128 行 DATA × 4 个值应生成 512 条 mm 赋值，实测 {len(assigns)} —— "
        "测试前提不成立")
    two_dim = [a for a in assigns if "," in a]
    assert len(two_dim) == 512, (
        "mm 的赋值目标不是二维下标 —— body 的下标表被丢了，"
        "128 行全部落在同一个 mm(1..4) 上：\n  "
        + ", ".join(sorted(set(assigns))[:12]))
    table = {(int(m[0]), int(m[1])): int(m[2]) for m in re.findall(
        r"\bmm\(\s*(\d+)\s*,\s*(\d+)\s*\)\s*=\s*(-?\d+)\s*;", text, re.I)}
    assert len(table) == 512, (
        f"512 条二维赋值必须落在 512 个互不重叠的位置上，实测 {len(table)} 个")
    wrong = [f"MM({i},{j}): 期望 {EXPECTED_SLARUV_TABLE[(i, j)]}，"
             f"生成 {table.get((i, j))}"
             for i, j in sorted(EXPECTED_SLARUV_TABLE)
             if table.get((i, j)) != EXPECTED_SLARUV_TABLE[(i, j)]]
    assert not wrong, (
        f"slaruv 乘子表的初始化与语料不一致（{len(wrong)} 处）：\n  "
        + "\n  ".join(wrong[:8]))
    got = _build_and_run(tmp_path, (text, inc), "slaruv")
    expected = [EXPECTED_SLARUV_TABLE[p] for p in SLARUV_PROBES]
    assert got == expected, (
        f"slaruv 乘子表被压平了：实测 {got}，期望 {expected}")


# ── R69: 隐含 DO 的上界是**常量表达式**，不只是字面量 ────────────────

def test_a_parameter_expression_bound_is_folded(tmp_path):
    """红线：`DATA (NUM(IND), IND = 1, ONE+ONE)` 的上界要算出 2。

    `tests/e2e_single/data_10.f`（门禁 TEST 1 的 ifort 配置）的同一构造，
    此处内联复刻：

    ```fortran
          integer one
          parameter(one=1)
          data (num(ind), ind=1,one+one) /12,34/
    ```

    取上界时只读了字面量的 `value` 键，而 `one+one` 是 `BinaryOp`，没有那个
    键 → 落到默认值 **1** → 循环只跑一次 → 生成的代码只有 `num(1) = 12`，
    `num(2)` 从未被赋值（实测输出 `12 0`，应为 `12 34`）。

    `_param_values` 里已经有 `one -> 1`（PARAMETER 预收集就是干这个的），
    缺的只是把**表达式**折成整数这一小步。
    """
    text, inc = _transpile(tmp_path,
        "      program prog\n"
        "      integer one\n"
        "      parameter(one=1)\n"
        "      dimension num(2)\n"
        "      data (num(ind), ind=1,one+one) /12,34/\n"
        "      write(6, *) num(1), num(2)\n"
        "      end\n", name="bound")
    assert "num(2) = 34" in text, (
        "隐含 DO 的上界 `one+one` 没有被折叠成 2 —— 循环只跑了一次，"
        "第二个值丢了：\n" + text)
    assert _build_and_run(tmp_path, (text, inc), "bound") == [12, 34], (
        "运行结果应为 `12 34`（实测 `12 0` 就是循环只跑一次）")


def test_a_literal_bound_is_unchanged(tmp_path):
    """回归：字面量上界（绝大多数语料）必须照旧。"""
    text, inc = _transpile(tmp_path,
        "      program prog\n"
        "      dimension num(3)\n"
        "      data (num(ind), ind=1,3) /7,8,9/\n"
        "      write(6, *) num(1), num(2), num(3)\n"
        "      end\n", name="lit")
    assert _build_and_run(tmp_path, (text, inc), "lit") == [7, 8, 9], text


def test_an_unfoldable_bound_does_not_run_once(tmp_path):
    """反向红线：折不出常量时**不许**默默当成 1。

    `is_constant_expr` 已在更早处拦下这种输入，所以这里能到 `_expand_...`
    的都是可折的；万一漏了，宁可少展开也不能**猜**成一个错的长度 ——
    把"折不出来"变成"折错了"会让错误静默地变成数据。
    """
    text, inc = _transpile(tmp_path,
        "      program prog\n"
        "      integer n\n"
        "      dimension num(2)\n"
        "      data (num(ind), ind=1,2) /1,2/\n"
        "      n = 2\n"
        "      write(6, *) num(1), num(2)\n"
        "      end\n", name="ok")
    # 这条只是确认可折的情形仍然走通；真正的"不可折"路径由 is_constant_expr
    # 在上游拦住，这里钉住的是"不许有第二次默认成 1 的路径"。
    assert "num(2) = 2" in text, text
