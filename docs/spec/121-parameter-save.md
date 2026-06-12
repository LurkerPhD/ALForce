# 121 — `parameter_save`: PARAMETER + SAVE + DIMENSION 组合

## 问题描述

`test/parameter_save.f` 使用了 PARAMETER 常量 `size=2` 来声明两个数组
`nums_local(size)` 和 `nums_save(size)`，其中 `nums_save` 带有 SAVE 属性。
该测试在 PROGRESS.md 中标记为 `C++编译失败 (build)`，但实际上已经可以通过
完整的 5 阶段测试（配置、Fortran 构建、转换、C++ 构建、输出对比）。

## 修复方法

该案例实际上不需要任何代码修改就已经能够通过测试。生成器正确地处理了：
- `PARAMETER` 常量 → `constexpr` 变量
- 用参数常量作为数组维度的声明 → `f2c_integer arr[size]` 语法
- `SAVE` 语句 → 在生成 C++ 时被忽略（SAVE 在 C++ 中没有语义等价物，
  局部静态变量的生命周期已经是整个程序运行期）
- 数组元素赋值 → 正确的 1→0 索引转换 `nums_local[(1 - 1)]`
- 隐式 DO 循环输出 → `f2c::ido` 结合 lambda

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `PROGRESS.md` | `[ ]` → `[x]`，更新统计表格 |
| `docs/spec/121-parameter-save.md` | 新增 |

## 影响状态

- **parameter_save**: `C++编译失败 (build)` → **PASS** ✅
