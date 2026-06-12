# `complex_basic` 修复：COMPLEX(kind=8) 类型映射、运算符重载与格式化输出

## 问题描述

`test/complex_basic.f90` 测试 Fortran COMPLEX 类型的基本操作（算术运算、内联函数、比较），使用 `--int8 --real8` 编译选项时，C++ 生成代码存在三个问题：

1. **类型映射错误**：Fortran `complex(kind=8)` 被映射为 `COMPLEX*8` → `f2c_complex`，而正确映射应为 `COMPLEX*16` → `f2c_dcomplex`（kind=8 表示每分量 8 字节，总计 16 字节）
2. **运算符重载歧义**：`f2c_dcomplex + 10.0` 中 `10.0`（C++ `double`）在 `--real8` 下与 `f2c_double`（`long double`）和 `int` 两个重载均匹配，导致歧义
3. **格式化输出缺失**：写入 `f2c_complex`/`f2c_dcomplex` 值时，`write_one_fmt` 无对应处理分支，导致未定义行为（仅输出实部）

## 修改内容

### 1. `deepf2c/codegen/generator.py` — 修正 COMPLEX kind 映射

**所有 11 处** `_kind_map` 中的 COMPLEX 映射从：
```python
"COMPLEX": {8: "COMPLEX*8", 16: "COMPLEX*16"}
```
改为：
```python
"COMPLEX": {4: "COMPLEX*8", 8: "COMPLEX*16"}
```

**原因**：Fortran `complex(kind=8)` 中 kind=8 表示每个分量为 8 字节（double），复数总大小为 16 字节，对应 `COMPLEX*16`。原映射错误地将 kind=8 映射为 `COMPLEX*8`（8 字节）。

### 2. `deepf2c/runtime/common.h` — 添加 `double` 运算符重载

在 `F2C_REAL_IS_DOUBLE`（`--real8`）条件下，为 `f2c_dcomplex` 添加 C++ `double` 类型的运算符重载：

- `operator+(f2c_dcomplex, double)`、`operator-(f2c_dcomplex, double)`
- `operator*(f2c_dcomplex, double)`、`operator/(f2c_dcomplex, double)`
- 以及逆序版本（`double, f2c_dcomplex`）

**原因**：`--real8` 时 `f2c_double = long double`，C++ `double` 字面量 `10.0` 同时匹配 `long double`（浮点转换）和 `int`（浮点-整型转换），导致歧义。添加 `double` 精确匹配重载解决歧义。

### 3. `deepf2c/runtime/intrinsics.h` — 添加 `aimag` 的 `f2c_dcomplex` 重载

```cpp
inline f2c_double aimag(const f2c_dcomplex& z) { return z.i; }
```

**原因**：Fortran `aimag(c1)` 在 `c1` 为 `complex(kind=8)` 时需返回 `f2c_double`，但原仅存在 `f2c_complex` 版本。

### 4. `deepf2c/runtime/write.h` — 格式化输出处理复数类型

在 `write_one_fmt` 的两个分支（正常索引和折行回绕）中添加 `f2c_complex` 和 `f2c_dcomplex` 的处理：

```cpp
else if constexpr (std::is_same_v<std::decay_t<T>, f2c_complex>) {
    write_one_fmt(val.r);  // 写实部，消耗一个格式描述符
    write_one_fmt(val.i);  // 写虚部，消耗下一个格式描述符
    return;  // 跳过末尾的 item_index++
}
```

**原因**：Fortran 格式如 `(2f6.1)` 包含两个格式描述符，复数写入时实部和虚部各消耗一个。原代码无复数分支导致只写实部。

## 受影响文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/codegen/generator.py` | 修正（11 处 kind 映射） |
| `deepf2c/runtime/common.h` | 新增（8 个 double 运算符重载） |
| `deepf2c/runtime/intrinsics.h` | 新增（1 个 aimag 重载） |
| `deepf2c/runtime/write.h` | 新增（4 个复数格式化分支） |

## 测试结果

- `complex_basic`：从 **convert失败** → **PASS**
- `csqrt`：仍为 PASS（回归测试通过）
- `ccos`：从 convert失败 → DIFF（输出不一致，有改善但未完全通过）
