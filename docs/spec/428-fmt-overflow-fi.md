# fix: format overflow detection for F/I descriptors

## 问题描述

Fortran Fw.d / Iw 格式在值超出字段宽度时需要输出 `*`（星号填充），但原先的 C++ runtime 使用 `fprintf` 直接格式化，不检测溢出。这导致 arg_mismatch_kind.f 的第 5 个 WRITE 语句（格式 `(a,2f10.4,i5)`）中，第二个 f10.4 和 i5 溢出时未输出星号。

同时，`f2c_r4`（`float`）和 `f2c_i4`（`int32_t`）类型未被 `write_one_fmt` 的特定分支处理，落入泛型 `else` 分支，无法利用已有的整数溢出检测逻辑。

**影响范围**：所有使用 Fw.d 或 Iw 格式且值接近字段宽度边界的 WRITE 语句。

**Fortran 原始输出**：
```
Mixed wrong types:
MIX:    -0.0000***************
```

**修复前 C++ 输出**：
```
Mixed wrong types:
MIX:    -0.0000252831.98441000042
```

## 修改方案

### 1. `deepf2c/runtime/write.h` — 添加 Fortran 兼容的溢出检测

**新增 `_write_fortran_real()` 静态方法**

Fortran 的 Fw.d 格式在字段宽度不足时输出 `*`，计算方法：
- 格式化为 `%.*f`（不含 printf 宽度前缀），得到数字字符串
- 如果字符串长度 > w，输出 w 个 `*`
- 否则右对齐：输出 (w - n) 个空格，然后输出数字字符串
- 不添加正号前导空格（与 ifort 行为一致）

**新增 `_write_fortran_int()` 静态方法**

Fortran 的 Iw 格式溢出检测：
- 使用 `std::to_string` 获得数字字符串（含可能的 `-` 号）
- 如果 `strlen > w`，输出 w 个 `*`
- 否则右对齐输出

### 2. `deepf2c/runtime/write.h` — 修改类型分发

修改 `write_one_fmt()` 中的类型匹配链：
- `f2c_real` / `f2c_double` / `f2c_r4` → `_write_fortran_real()`（之前只对 `f2c_real`/`f2c_double` 走 `fprintf`，`f2c_r4` 未被捕获）
- `f2c_integer` / `f2c_i4` / `f2c_i8` → `_write_fortran_int()`（之前只有 `f2c_integer` 有溢出检测）

### 3. 不变之处

- `f2c_i4` → `f2c_i8` 的小→大类型不匹配仍传递原始地址（读取相邻内存），因栈布局差异产生的输出差异属于编译器特定行为，不做修复
- 控制流结构、AST 节点均未修改

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/write.h` | 新增 `_write_fortran_real()` 和 `_write_fortran_int()`；修改类型分发分支 |

## 测试结果

```bash
$ python3 run.py arg_mismatch_kind --int8 --real8 --run diff --fc ifort
# Mixed 类型不匹配案例: PASS
# I4→I8 案例: DIFF（栈布局差异，无法修复）
# 其余 4 个 WRITE: PASS

$ python3 run.py --int8 --real8 --run diff --fc ifort
# POWER: PASS
# SF: PASS
# WRITE_FORMAT: PASS
# FORMATS: DIFF（D→E 指数符号，与本次修改无关）
# 全量回归：619 PASS, 10 DIFF, 18 SKIP（无新增回归）
```
