# CONJG 内建函数支持

## 问题描述

`test/conjg.f` 测试 Fortran `CONJG` 内建函数在 `COMPLEX` 和 `DOUBLE COMPLEX` 类型上的行为。该测试使用了标准的 `CONJG` 调用以及 `PRINT *` 和带格式的 `WRITE` 语句输出结果。

## 已有支持

该测试的通过主要依赖于已有的基础设施，无需新增代码修改：

### 1. 运行时支持 (`deepf2c/runtime/intrinsics.h`)

已提供 `conjg()` 和 `dconjg()` 两个重载函数：

```cpp
inline f2c_complex  conjg(const f2c_complex& z)  { return {z.r, -z.i}; }
inline f2c_dcomplex dconjg(const f2c_dcomplex& z) { return {z.r, -z.i}; }
```

### 2. 内建函数映射 (`deepf2c/ast_nodes.py`)

`CONJG` 和 `DCONJG` 已在 `FORTRAN_INTRINSIC_TO_C` 表中注册：

```python
"CONJG":  "f2c::conjg",
"DCONJG": "f2c::dconjg",
```

### 3. 代码生成器 (`deepf2c/codegen/generator.py`)

代码生成器能正确处理 `CONJG` 的两种场景：
- 单精度 `COMPLEX` → `f2c::conjg()`
- `DOUBLE COMPLEX` 参数 → 自动检测并切换到 `f2c::dconjg()`

### 4. 复数字面量支持

`(3.0, 4.0)` 和 `(5.0D0, 6.0D0)` 形式的复数常量能被正确解析为对应的 C++ aggregate initialization。

### 5. `AIMAG` 双精度重载

`AIMAG(result_double)` 在运行时中有双精度版本 `aimag(const f2c_dcomplex&)`。

## 涉及文件

| 文件 | 修改类型 | 说明 |
|------|----------|------|
| `docs/spec/254-conjg-pass.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | 更新统计和状态 |

## 影响与状态

- `test/conjg.f` — **PASS**
