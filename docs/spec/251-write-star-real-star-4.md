# fix: REAL*4 list-directed output for f2c_r4 with `--real8` flag

## 问题描述

`test/write_star_real_star_4.f` 使用 `real(kind=4)` 声明的变量通过 `write(6, *) val` 输出。
当使用 `--real8` 编译时，`f2c_real` 变为 `double`，但 `f2c_r4`（`real(kind=4)` → `float`）
类型与 `f2c_real` 不同。在 `write_default_fp()` 中，`f2c_r4` 没有专门的处理，
导致其落入泛型 `std::is_floating_point_v<T>` 分支，使用 `F2C_FMT_DOUBLE`（`" %#.17g"`）
格式化输出，而非 REAL*4 应有的列表格式。

## 修复方案

### 修改 `deepf2c/runtime/write.h`

1. **新增 `fortran_list_real_r4()` 函数** — 针对 ifort REAL*4 列表格式：
   - 字段宽度 15 字符（含 2 个前导空格）
   - F 格式：7 位有效数字
   - E 格式：1P 标度（1 位小数点前 + 7 位小数点后），与 `%.7e` 一致
   - E/F 切换阈值：|val| < 0.1 或 |val| ≥ 10⁷ 用 E 格式
   - 零值使用 `0.0000000E+00` 格式

2. **在 `write_default_fp()` 添加 `f2c_r4` 处理分支** — 在 `f2c_double` 之后：
   调用 `fortran_list_real_r4()` 格式化 REAL*4 值

3. **在 `write_default_nospace_fp()` 添加 `f2c_r4` 处理分支** — 同上

4. **在 `write_one_default()` 添加列位置跟踪** — `f2c_r4` 列宽度为 17
   （包括行首分隔符），并在行包装估计中添加 `f2c_r4` 分支

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/runtime/write.h` | 新增 `fortran_list_real_r4()`；`write_default_fp()` 增加 `f2c_r4` 分支；`write_default_nospace_fp()` 增加 `f2c_r4` 分支；`write_one_default()` 增加列跟踪和行包装估计 |

## 影响

- 只有 `f2c_r4`（REAL*4）类型的列表输出受影响
- 不启用 `--real8` 时，`f2c_real = float = f2c_r4`，`f2c_real` 分支先匹配，不受影响
- 启用 `--real8` 时，`f2c_real = double`，此时 `f2c_r4` 值使用新的 ifort 兼容格式
- `f2c_real` 和 `f2c_double` 的格式完全不受影响
