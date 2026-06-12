# complex_example: COMPLEX-to-REAL assignment extracts real part

## 问题描述

测试用例 `test/complex_example.f` 在 C++ 编译阶段失败。Fortran 代码如下：

```fortran
PROGRAM ComplexRealExample
COMPLEX CWORK(100)
REAL test1
INTEGER MATA, I

DATA MATA /10/, I /5/
DATA test1 /1.0/

CWORK(10) = (2.0, 3.0)

! Fortran 自动取复数结果的实部赋给 REAL 变量
test1 = test1 + CWORK(MATA + I) * CWORK(MATA + I)

PRINT *, 'Result of test1: ', test1
END PROGRAM ComplexRealExample
```

生成的 C++ 代码中，`test1 = (test1 + (cwork[...] * cwork[...]))` 右侧是 `f2c_dcomplex` 类型，无法赋值给 `f2c_real`（`double`）类型的变量：

```
error: cannot convert 'f2c_dcomplex' to 'double' in assignment
```

## 问题定位

代码生成器 `_emit_assignment()` 已包含 `complex-valued expression assigned to a real variable → extract real part` 逻辑（`generator.py:4416`），该逻辑通过 `_has_complex_ref()` 函数检查赋值右侧是否引用了复数变量。

但解析器将 `CWORK(MATA + I)` 解析为 `FunctionCall` 节点（而非 `ArrayRef`），而 `_has_complex_ref()` 仅检查 `__type__ == "Identifier"` 的节点，导致未能检测到 `cwork` 作为复数引用，未添加 `.r` 提取实部。

## 修改内容

### `deepf2c/codegen/generator.py`

`_has_complex_ref()` 函数的 `__type__` 检查增加 `"FunctionCall"`，使得 `CWORK(...)` 形式的复数数组引用能被检测到：

```python
# 修改前
if n.get("__type__") == "Identifier":

# 修改后
if n.get("__type__") in ("Identifier", "FunctionCall"):
```

## 生成代码效果

```cpp
// 修改前（编译失败）
test1 = (test1 + (cwork[((mata + i) - 1)] * cwork[((mata + i) - 1)]));

// 修改后
test1 = ((test1 + (cwork[((mata + i) - 1)] * cwork[((mata + i) - 1)]))).r;
```

## 影响范围

- 仅影响 AST 中复数数组通过 `FunctionCall` 节点访问后再赋值给 REAL 变量的表达式
- 不会影响其他已有 PASS 测试

## 状态

- ✅ `complex_example` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
