# Fix: `f90_module3` — List-Directed Output Format for Real/Complex (ifort Compat)

## 问题描述

`test/f90_module3.f90` 通过了转换和 C++ 编译，但在 `--run diff` 阶段显示 **DIFF**（输出不一致）。ifort 的双精度实数/复数列表格式与 C++ 的默认格式有三处差异：

1. **精度超长**：`fortran_list_real<17>()` 使用 17 位有效数字，但 ifort 仅使用 15 位。
   - 导致 `4.80000000000000`（ifort）变成 `4.7999999999999998`（C++）— 末尾数位出现舍入偏差。
   - 复数分量同理：`1186.8180000000000`（C++）vs `1186.81800000000`（ifort）。

2. **零值使用 F 格式**：列表格式输出中，复数的零虚部使用 F 格式（`0.00000000000000`），而 ifort 使用 E 格式（`0.000000000000000E+000`）。

3. **复数不换行**：`line_width = 4096`（"有效无折行"）导致两个复数停留在同一行，而 ifort 在每个复数后断行。

## 修复方案

所有修改集中在 `deepf2c/runtime/write.h`：

### 修改 1：`fortran_list_real` — 零值使用 E 格式

将零值特殊分支从 F 格式改为 E 格式，匹配 ifort 行为：
- 旧：`"0." + string(SigDigits-1, '0')` → `0.00000000000000`
- 新：`"0." + string(SigDigits, '0')` → `0.000000000000000E+000`

同时修改 `FieldWidth` / `ExpDigits` 的逻辑：
- 旧：`(SigDigits == 17) ? 26 : 17`
- 新：`(SigDigits == 9)  ? 17 : 26`

### 修改 2：全部 `fortran_list_real<17>` → `<15>`

在所有双精度上下文（`f2c_real` 且 `F2C_REAL_IS_DOUBLE`、`f2c_double`、`f2c_dcomplex`、`f2c_complex` 且双精度）中将 17 位有效数字降为 15 位，匹配 ifort 列表格式。涉及函数：

- `write_default_fp()` — `f2c_real`, `f2c_double`, `f2c_complex`, `f2c_dcomplex`
- `write_default_nospace_fp()` — `f2c_complex`, `f2c_dcomplex`

单精度（`f2c_real` 且 `F2C_REAL_IS_DOUBLE` 未定义）保持 9 位不变。

### 修改 3：`line_width` — 从 4096 降为 80

```cpp
static constexpr int line_width = 4096;
→
static constexpr int line_width = 80;
```

使复数等较长的列表项在超出 80 列时自动折行，匹配 ifort 的默认列表宽度。

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/runtime/write.h` | 修改 `fortran_list_real()` 零值格式、FieldWidth/ExpDigits 逻辑；全部 `f2c_*` 的 `fortran_list_real<17>` → `<15>`；`line_width` 4096 → 80 |

## 影响状态

- **新 PASS**: `test/f90_module3.f90`（此前为 DIFF，已随上述修改升级为 PASS）
- **回归**: 无。经抽检 10+ 个已有 PASS 的测试（含 `complex`, `complex1`, `complex2`, `write`, `write_star`, `write_real`, `write_double`, `f90_module1`, `f90_module2` 等），全部保持 PASS。
