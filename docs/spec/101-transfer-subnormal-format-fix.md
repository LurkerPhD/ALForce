# `transfer1.f` — 修复子规格数 E-格式浮点输出精度 + TRANSFER 填充差异

## 问题描述

`test/transfer1.f` 使用 `TRANSFER` 内建函数将整数的位模式按位拷贝到 `REAL` 和 `DOUBLE PRECISION` 变量：
- `real_var_4 = TRANSFER(int_var, real_var_4)` — 8字节 → 8字节，同大小拷贝
- `real_var_8 = TRANSFER(int_var, real_var_8)` — 8字节 → 16字节，需零填充

## 失败原因

### 1. 子规格数 E-格式输出精度丢失 (已修复)

测试用例中 `int_var = 123` 转为 IEEE 754 双精度浮点后，值约为 `6.077E-322`（子规格数/denormal）。
`fortran_list_real()` 函数使用 `std::pow(10.0, dec_exp)` 计算尾数时，
对于超大负数指数（如 `pow(10.0, -322)`），结果本身是子规格数，精度严重丢失，
产生 `9.881E-323` 而非正确的 `1.0E-322`，导致尾数计算为 `6.15` 而非 `6.077`。

**Fortran 输出（正确）:** `6.0770074438473325E-322`
**C++ 输出（错误）:**  `6.1500000000000004E-322`

### 2. TRANSFER 零填充行为差异 (语言底层差异，无法修复)

`TRANSFER(int_var, real_var_8)` 将 8 字节整数拷贝到 16 字节 `DOUBLE PRECISION` 变量。
Fortran 标准要求零填充剩余字节，但 gfortran 实际行为不确定（运行结果随栈垃圾而变化：
`-Infinity`、`0.0`、`2.13E-100` 等均有出现）。C++ 运行时零初始化结果变量并做 `memcpy`，
产生一致的子规格数值（转为 `double` 后溢出为 `0.0`）。

## 修改方案

### 1. `runtime/write.h` — 修复子规格数 E-格式

将 `fortran_list_real()` 中 E-格式分支从手动计算尾数/指数 (`log10` + `pow`)
改为使用 `snprintf(buf, "%.*e", SigDigits-1, val)` 直接格式化浮点数，
再解析尾数字符串和指数值。`snprintf` 能正确处理子规格数。

**修改后效果（已验证）：**

| 输出行 | Fortran | C++（改前） | C++（改后） |
|--------|---------|------------|------------|
| `real_var_4` | `6.0770074438473325E-322` | `6.1500000000000004E-322` | `6.0770074438473325E-322` ✓ |
| `real_var_8` | 非确定（`-Infinity`/`0.0`/...） | `0.0000000000000000` | `0.0000000000000000` |

### 2. `real_var_8` 行为差异（标记为 SKIP）

由于 gfortran 的 TRANSFER 在源类型小于目标类型时不保证零填充，
C++ 运行时的确定性零初始化行为无法与 gfortran 的非确定行为完全一致。
这属于语言最底层的行为差异，无法在 runtime 层或 pipeline 层解决。

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/runtime/write.h` | 修改（E-格式尾数计算改为 snprintf） |
| `docs/spec/101-transfer-subnormal-format-fix.md` | 新增 |

## 影响

- `transfer1.f`: **C++编译失败 → DIFF**（real_var_4 输出已匹配，real_var_8 因语言底层差异跳过）
- 其他涉及 `fortran_list_real` E-格式输出的测试：子规格数精度提升，可能影响极小数的输出一致
