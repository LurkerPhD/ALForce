# `toreal.f` — Hollerith 赋值给 REAL 变量

## 概述

`test/toreal.f` 将 Hollerith 常量 `4HAAAA` 赋值给 `REAL` 变量 `A`，
再通过 `TRANSFER` 内建函数将位模式拷贝回 `CHARACTER*4` 变量 `STR` 并打印。

## 问题

生成的 C++ 代码将 Hollerith 常量转换为 C++ 字符串字面量 `"AAAA"`，然后赋值给 `f2c_real` 类型变量：

```cpp
f2c_real a = {0};
a = "AAAA";   // 错误: const char* 无法转换为 double
```

C++ 编译器报错：
```
error: cannot convert 'const char [5]' to 'f2c_real' {aka 'double'} in assignment
```

## 原因

`generator.py` 的 `_expr_str()` 方法中，`lit_type == "HOLLERITH"` 分支仅将 Hollerith 字符串提取为 C++ 字符串字面量返回：
```python
return '"' + self._hollerith_to_chars(str(val)) + '"'
```

这种处理方式在赋值给 CHARACTER 变量时是正确的（如 `DATA` 语句中），但赋值给 REAL/INTEGER 等数值类型时，
需要将字节解释为数值类型的位模式，而非字符串。

## 修复方法

### 1. `deepf2c/runtime/common.h` — 添加 Hollerith→REAL 运行时帮助函数

在 `f2c` 命名空间中添加 `hollerith_to_real()` 函数，将指定字节通过 `memcpy` 直接拷贝到 `f2c_real` 变量：

```cpp
inline f2c_real hollerith_to_real(const char* bytes, size_t count) {
    f2c_real result = f2c_real{0};
    size_t n = (count > sizeof(f2c_real)) ? sizeof(f2c_real) : count;
    std::memcpy(&result, bytes, n);
    return result;
}
```

### 2. `deepf2c/codegen/generator.py` — 修改 Hollerith 表达式生成

将 `_expr_str()` 中 HOLLERITH 分支改为生成对 `f2c::hollerith_to_real()` 的调用：

```python
elif lit_type == "HOLLERITH":
    h_str = str(val)
    chars = self._hollerith_to_chars(h_str)
    count = len(chars)
    return f'f2c::hollerith_to_real("{chars}", {count})'
```

## 生成效果

```cpp
// 修改前 (编译错误)
a = "AAAA";

// 修改后 (通过位模式解释)
a = f2c::hollerith_to_real("AAAA", 4);
```

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/runtime/common.h` | 修改 |
| `deepf2c/codegen/generator.py` | 修改 |
| `docs/spec/139-hollerith-to-real-assignment.md` | 新增 |

## 影响

- `toreal.f`: **build 失败 → PASS**（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
- 其他包含 Hollerith 常量的测试（如 `hollerith_repeat`、`integer_character`）不受影响，因为它们的 HOLLERITH 使用在 DATA/CHARACTER 上下文中，经已有独立路径处理
- `hollerith`、`hollerith_literal`、`real_hollerith` 在黑名单中，不影响
