"""L 编辑描述符必须真的读进 LOGICAL —— 否则 BLAS 测试器整片不跑。

### 语料事实（edd 门禁 TEST 5：BLAS `xblat2` 18 个例程 `WAS NOT TESTED`）

`benchmarks/lapack/BLAS/TESTING/sblat2.f:276` 用**一条**格式读两个变量：

```fortran
   50 READ( NIN, FMT = 9984, END = 80 )SNAMET, LTESTT
...
 9984 FORMAT( A10, L2 )
```

输入 `sblat2.in` 的第 11-12 列是例程开关：

```
SGEMV     T PUT F FOR NO TEST. SAME COLUMNS.
```

参考实现（`_origin_release_tmp/BLAS/TESTING/sblat2.out`）里 17 个例程都跑
出数值结果；生成代码跑出来是 **每行一个 `XXX WAS NOT TESTED`**（实测 17 行，
`SGEMV` 到 `SSKEWSYR2`），于是整个 Level-2 BLAS 的数值测试**一个都没有执行**。

### 根因：LOGICAL 在读侧根本没有分支

`fortran_format_to_scanf` 把 `L` 翻成 `int_fmt`（即 `%d`）：

```cpp
case 'L': case 'l':
    { p++; for (int r = 0; r < repeat; r++) result += int_fmt; }
```

`(A10,L2)` 于是变成 `%10c%d`。而**宽度被丢掉了**（`L2` 的 `2` 没被消费），
并且 `%d` 要 scanf 去念一个整数，而记录第 11 列是字母 `T` —— 转换失败。

到了消费端，`read_builder::operator,(T&)` 的格式化分派链只有
`is_integral_v<T>` 与 `is_floating_point_v<T>` 两支，而 `f2c_l4` 是包了
`int32_t` 的 **class**（`common.h`），两个 trait **都为 false** ——
两支都不进，`LTESTT` 一个字节都没被写过，停在初值 0 = `.FALSE.`。

物证（探针实测，改动前）：

```
scanf("(A10,L2)") = %10c%d
line1: name='SGEMV     ...' flag=0     <- 输入是 'T'，应为 -1
line2: name='SGBMV     ...' flag=0     <- 输入是 'F'，0 是巧合
```

`TSTERR` 用同一条 9984 读（`sblat2.f:250` 附近），所以 error-exit 测试
也一并被跳过 —— 这解释了 `sblat2.out` 里连 "ERROR-EXITS WILL NOT BE
TESTED" 都没有。

### 修法

1. `fortran_format_to_scanf` 的 `L` 分支带上宽度，产出 `%<w>lc`；
2. 消费端补 LOGICAL 分支：取域内**第一个非空白、非 `.`** 的字符，
   `T/t` → `.TRUE.`(-1)，`F/f` → `.FALSE.`(0)；空白域是 `.FALSE.` 而非错误；
3. 宽度补默认值 `w = 1`（`Lw` 不写宽度只能是一个字符）。

本文件钉住三件**各自独立可失败**的事：翻译结果、真的读到值、名字不受影响。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

# sblat2.f 的 9984 形态：一条记录里 A 后跟 L。
_PROBE = r"""
#include "runtime/common.h"
#include <cstdio>
int main() {
    std::printf("TRUE4=%d\n", (int)F2C_TRUE4.val);
    std::printf("scanf=%s\n",
                f2c::fortran_format_to_scanf("(A10,L2)").c_str());
    FILE* f = std::fopen("blat.in", "w");
    std::fputs("SGEMV     T PUT F FOR NO TEST. SAME COLUMNS.\n", f);
    std::fputs("SGBMV     F PUT F FOR NO TEST. SAME COLUMNS.\n", f);
    std::fputs(".TRUE.\n", f);
    std::fputs(".FALSE.\n", f);
    std::fclose(f);
    f2c::fstring<10> name;
    f2c_l4 flag{0};
    {
        f2c::open(5).file("blat.in");
        auto r = f2c::read(5, "(A10,L2)");
        r, name, flag;
        // 名字用方括号围住：'=' 是探针输出的分隔符，裸名字里的空白看不出来，
        // 而名字域读错（少读/多读一列）正是这条断言要抓的。
        std::printf("t_name=[%.10s]\n", name.data());
        std::printf("t_flag=%d\n", (int)flag.val);
        auto r2 = f2c::read(5, "(A10,L2)");
        // 读第二条前先把 flag 置成 .TRUE.：否则 `F` 读出的 0 和"根本没被写过"
        // 的初值 0 无法区分，断言就成了一条空样本。用运行库的规范 .TRUE.
        // 而不是字面量 -1（那是 ifort 的位模式，gfortran 是 1）。
        flag = F2C_TRUE4;
        r2, name, flag;
        std::printf("f_name=[%.10s]\n", name.data());
        std::printf("f_flag=%d\n", (int)flag.val);
    }
    // 列表制导（READ(u,*)）是**另一条**分派链，同一个缺陷类：
    // 落到末尾的 `fscanf("%s")` 会把 token 的原始字节写进 logical 对象。
    {
        f2c_l4 lg{0};
        auto r3 = f2c::read(5);
        lg = 0;
        r3, lg;
        std::printf("list_true=%d\n", (int)lg.val);
        auto r4 = f2c::read(5);
        lg = F2C_TRUE4;       // 同 test_a_false_flag 的理由：逼它真的覆写
        r4, lg;
        std::printf("list_false=%d\n", (int)lg.val);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    d = tmp_path_factory.mktemp("lread")
    cpp = d / "probe.cpp"
    cpp.write_text(_PROBE)
    exe = d / "probe"
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, "探针没编过：\n" + r.stderr[:2000]
    got = subprocess.run([str(exe)], cwd=d, capture_output=True, text=True,
                         timeout=60)
    assert got.returncode == 0, got.stderr[-2000:]
    return dict(ln.split("=", 1) for ln in got.stdout.splitlines()
                if "=" in ln)


def test_l_keeps_its_width(probe):
    """红线：`(A10,L2)` 必须把 `L2` 的宽度翻出来。

    翻成裸 `%d` 时宽度丢了，消费端也就无从知道该取哪几个字符。
    """
    assert probe["scanf"] == "%10c%2lc", (
        f"L 描述符没带宽度：{probe['scanf']!r}（期望 '%10c%2lc'）—— "
        "`L2` 的 2 被丢掉、且 %d 要求 scanf 念整数，第 11 列的 'T' 转换失败")


def test_a_true_flag_is_read_as_true(probe):
    """红线：`T` 要读成 `.TRUE.`（规范值），不是留在初值 0。

    停在 0 就是 `ltestt` 一个字节都没被写过 —— 于是 17 个例程全部
    "WAS NOT TESTED"，Level-2 BLAS 的数值测试一个都没跑。

    比对 `F2C_TRUE4` 而非字面量 `-1`：`.TRUE.` 的位模式按目标编译器不同
    （gfortran = 1 / ifort = -1，两者都实测过）。
    """
    assert probe["t_flag"] == probe["TRUE4"], (
        f"输入是 'T'，flag={probe['t_flag']}（期望 {probe['TRUE4']}）—— "
        "LOGICAL 在读侧没有分支，值根本没被写过")


def test_a_false_flag_is_read_as_false(probe):
    """反向红线：`F` 要把预置的 `.TRUE.` **覆写**成 0。

    探针在第二条记录前把 flag 置成 `.TRUE.`：`F` 读出 0 才说明真的写了值，
    否则 0 只是"从没被写过"的初值，测不出任何东西。
    """
    assert probe["f_flag"] == "0", (
        f"输入是 'F'，flag={probe['f_flag']}（期望 0）—— 预置的 .TRUE. 没被覆写")


def test_the_name_field_is_untouched(probe):
    """A10 仍要读满 10 个字符 —— 加了 L 分支不能把 A 的位置读错。"""
    assert probe["t_name"] == "[SGEMV     ]", (
        f"名字域读错：{probe['t_name']!r}")
    assert probe["f_name"] == "[SGBMV     ]", (
        f"第二条记录的名字域读错：{probe['f_name']!r}")


def test_list_directed_logical_reads_true(probe):
    """列表制导（`READ(u,*)`）是另一条分派链，同样必须认 `.TRUE.`。

    这条链末尾是 `n = fscanf(fp, "%s", (char*)&val)` —— LOGICAL 落到那里
    时，token 的原始字节（`'.'`=0x2E）会被当整数写进对象。
    """
    assert probe["list_true"] == probe["TRUE4"], (
        f"列表制导读 '.TRUE.' 得到 {probe['list_true']}"
        f"（期望 {probe['TRUE4']}）—— LOGICAL 落到了 fscanf(\"%s\") 分支")


def test_list_directed_logical_reads_false(probe):
    """反向红线：`.FALSE.` 要把预置的 `.TRUE.` 覆写成 0。"""
    assert probe["list_false"] == "0", (
        f"列表制导读 '.FALSE.' 得到 {probe['list_false']}（期望 0）")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
