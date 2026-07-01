# Hollerith 常量在 INTEGER 声明初始化中的修复

## 问题描述

在 Fortran 中，`INTEGER CASE / 4HCASE /` 是一个合法的声明语法，将 Hollerith 常量 `4HCASE` 的位模式存储到 `INTEGER` 变量中。DeepF2C 在转换该语法时，生成的 C++ 代码会导致编译错误：

```cpp
static f2c_integer case_ = "CASE";  // error: const char* → f2c_integer
```

## 根因分析

1. **parser.py**: Hollerith 令牌在变量初始化中被标记为 `lit_type="CHARACTER"`，而非 `"HOLLERITH"`
2. **generator.py**: `inline_init` 处理路径在检测到类似 `4HCASE` 的模式时，提取字符文本并用双引号包裹（生成为字符串字面量），而非编码为整数值
3. **runtime/common.h**: `f2c::hollerith` 模板函数只填入提供的字符，剩余字节保留为零而非空格（Fortran 约定用空格填充剩余字节）

## 修改文件

| 文件 | 修改 |
|------|------|
| `src/parser/parser.py:2008` | Hollerith 初始化的 `lit_type` 从 `"CHARACTER"` 改为 `"HOLLERITH"` |
| `src/codegen/generator.py:12853-12856` | 将 Hollerith 内联初始化改为调用 `_hollerith_to_f2c_call` 生成 `f2c::hollerith<T>` 模板调用 |
| `src/runtime/common.h:437-449` | 积分类型 `f2c::hollerith` 模板增加剩余字节的空格填充（0x20）以匹配 Fortran 约定 |

## 测试用例

- `tests/hollerith_decl_init.f` — `INTEGER CASE / 4HCASE /` 模式的最小案例
