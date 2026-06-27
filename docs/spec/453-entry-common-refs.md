# ENTRY 函数 COMMON 块引用修正

## 问题描述

deepf2c 在处理 Fortran ENTRY 点时存在两个问题：

1. **PARSER**: 解析器在提取 ENTRY 函数体时遇到 FORMAT 标签会提前停止提取，导致 ENTRY 函数体不完整（缺少 `CHECK = 123456789`、`TONLY = .TRUE.` 等关键语句）。

2. **GENERATOR (no-param 路径)**: 没有参数的 ENTRY 函数在生成 C++ 代码时没有发出 COMMON 块绑定（`F2C_COMMON`），导致 COMMON 变量在 ENTRY 函数中作为普通局部变量而非 COMMON 引用。

## 解决方案

### 1. PARSER: FORMAT 标签不再中断 ENTRY 函数体提取

`src/parser/parser.py`:
- FORMAT 语句虽然带有标签，但它不是分支目标，不应该中断 ENTRY 函数体的提取。
- 修改 `_extract_entry_bodies` 方法：当遇到带标签的语句时，如果是 FORMAT 则包含并继续，否则才中断。
- 同时为带参数的 ENTRY 设置 `body_pos` 字段，用于代码生成器的位置计算。

### 2. GENERATOR: no-param ENTRY 函数发出 COMMON 块引用

`src/codegen/generator.py`:
- 在 no-param ENTRY 函数的生成路径中，添加 COMMON 变量名称收集和 `_emit_common_refs` 调用。
- 修复 `_compute_entry_positions` 使用 `body_pos` 直接计算位置（代替原先会失败的双匹配算法）。

## 修改文件

| 文件 | 修改内容 |
|------|---------|
| `src/parser/parser.py` | ENTRY body 提取时跳过 FORMAT 标签；为带参数 ENTRY 设置 body_pos |
| `src/codegen/generator.py` | 无参数 ENTRY 函数添加 COMMON 引用；位置计算改用 body_pos 直接计算 |

## 影响

- **gap_basglb**: COMMON 变量（nsys, tysys）现在正确共享，仅局部数组 tl 因未做文件级静态提升仍存在差异（预期行为，缺口测试）
- **NASTRAN basglb**: BUILD_FAIL 修复为 BENCHMARK_FAIL（仍有 2 个测试输出差异，但 C++ 编译和链接正常）
- **回归测试**: 51 个 common 相关测试全部 PASS，无回归
