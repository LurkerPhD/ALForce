# fix: PARAMETER with CHARACTER value crashes _build_common_block_info

## 问题描述

`test/SizeAndSize.f` 的 `program main` 中声明了 `CHARACTER*8 Name` 和 `parameter(Name='dsad')`。
`_build_common_block_info()` 在遍历所有 PARAMETER 语句时，对每个参数调用 `_eval_param_expr()`，
该函数试图将 Literal 节点的 `value` 字段转换为 `int()`。当值为 CHARACTER 字符串 `'dsad'` 时，
`int("'dsad'")` 抛出 `ValueError`，导致 generate 步骤崩溃。

## 修复方案

### 修改 `deepf2c/codegen/generator.py`

1. **`_eval_param_expr()` 增加 CHARACTER/STRING 类型保护** — 当 `lit_type` 为
   `CHARACTER` 或 `STRING` 时直接返回 `0`，因为这些类型不能用于维度计算。

2. **`_build_common_block_info()` 跳过 CHARACTER 参数** — 在将 PARAMETER 值加入
   `param_map`（用于维度解析）之前，检查 `initial_value` 的 `lit_type` 是否为
   `CHARACTER` 或 `STRING`，若是则跳过。字符参数不能作为数组维度边界，不应放入
   `param_map`。

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | `_eval_param_expr()` 增加 CHARACTER/STRING 类型返回 `0`；`_build_common_block_info()` 跳过 CHARACTER 参数 |

## 影响

- 仅影响包含 CHARACTER PARAMETER 的测试用例
- INTEGER/REAL/COMPLEX 等数值 PARAMETER 不受影响
- `param_map` 中不再包含字符参数值，避免下游维度解析异常
- `test/SizeAndSize.f` 从 convert 失败转为 PASS
