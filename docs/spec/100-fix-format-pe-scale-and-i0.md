# fix: format_pe — 修复 P 缩放因子缺省值和 I0 格式宽度

## 问题描述

`test/format_pe.f` 使用 Fortran FORMAT 语句输出三个值，其中包含两个格式问题：

1. **P 缩放因子缺省值** — 格式字符串中 `PE12.5`（无前导数字的裸 P）在 ifort 中等价于 `1PE12.5`（缩放因子=1），但 `fortran_format_to_printf` 将其解析为缩放因子 0，导致输出值 B 异常：
   - ifort 输出：`9.87654E+08`
   - C++ 输出：`0.98765E+09`

2. **I0 格式宽度** — 格式字符串中的 `I0` 应输出最小宽度（无填充），但代码将宽度 0 默认改为 12，导致输出 `          42` 而非 `42`。

Fortran 源代码如下：
```fortran
       program custom_format_example
       implicit none
        real :: val1
        real :: val2
        integer :: count
        val1 = 123456.7890123456789
        val2 = 987654321.0123456789
        count = 42
        write(6, 100) val1, val2, count
100     format(13X, 'TEST 1234567890 ',/13x,35('-'),
     &           /14x, 'Value A:       ', 0pe12.5,
     &           /14x, 'Value B:       ', pe12.5
     &           /,/15x, 'Total counts:  ', i0,/)
       end program custom_format_example
```

错误输出对比（Phase 5 DIFF）：
```
Fortran                        │ C++
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
               Value B:        9.87654E+08   │ Value B:        0.98765E+09

               Total counts:  42            │ Total counts:            42
```

## 修改方案

### 1. 修复裸 P 缩放因子（`deepf2c/runtime/write.h`）

在 `fortran_format_to_printf()` 函数中，解析格式字符串时遇到 `P` 编辑描述符，若 `P` 前无数字（裸 P），设置 `current_scale = 1` 而非 `current_scale = 0`，以匹配 ifort 行为。

```cpp
// 原代码（错误）：
current_scale = repeat; // repeat=0，缩放因子设为0

// 修改为：
current_scale = (p == num_start) ? 1 : repeat;
// 若无前导数字（p == num_start），默认缩放因子为1
```

`p == num_start` 判断：若 `repeat` 循环未消耗任何字符（即 `P` 前无数字），使用默认值 1。

### 2. 修复 I0 格式宽度（`deepf2c/runtime/write.h`）

在 `fortran_format_to_printf()` 的 `I` 格式分支中，若宽度 `w == 0`（`I0` 格式），生成 `"%d"`（或 `"%.*d"` 若指定了最小数字个数），而非默认改为 `w = 12`。

```cpp
// 原代码：
if (w == 0) w = 12;
result += "%" + std::to_string(w) + "d";

// 修改为：
if (w == 0) {
    if (d >= 0) result += "%." + std::to_string(d) + "d";
    else result += "%d";
} else {
    // 原有宽度处理逻辑
}
```

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| `deepf2c/runtime/write.h` | 修复 `fortran_format_to_printf` 中裸 P 缩放因子和 I0 宽度 |
| `docs/spec/100-fix-format-pe-scale-and-i0.md` | 新增本文档 |
| `PROGRESS.md` | 将 `format_pe` 从 `⚠ 输出不一致` 移至 `✅ 已完成`，更新统计 |

## 测试结果

```bash
$ python3 run.py format_pe --int8 --real8 --clean
```

输出显示 Phase 5 全部 PASS，三个值与 ifort 基准一致：

```
Phase                Total    PASS    DIFF    FAIL    SKIP     Time
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
5 Compare                1       1       0       0       0     0.0s
```

回归验证 `transfer3`（使用 `I0` 格式）测试通过。
