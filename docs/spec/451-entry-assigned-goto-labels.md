# Fix: assigned GOTO label tracking across ENTRY points

## 问题描述

`goto_label_across_entry.f` 在 `BASGLB` 子程序中有两个无参 ENTRY 点 `GBTRAN` 和 `GLBBAS`。ASSIGN-标号 GOTO (`GO TO IEXIT, (90,240,50)`) 在转为 C++ 后出现两个编译错误：

1. **GBTRAN 函数中 `label_90` / `label_240` 未定义**  
   ASSIGN GOTO 的 switch 语句生成这些 case，但标号 90/240 不在 entry 函数的作用域中。
2. **GLBBAS 函数中 `_f2c_entry_flag_basglb_glbbas` 未声明**  
   GLBBAS 需要 flag-based 分发（其 trailing body 引用了入口点之前的标号），但预扫描未正确检测到这一需求。

## 修改

### `src/codegen/generator.py`

**1. 入口预扫描修正**（`_emit_program` / `_emit_subroutine` 中的预扫描循环）

- 增加 `_pre_shift` 计数器，跟踪已处理的前置 ENTRY 数量，使 `parent_body` 切片位置与实际 `_emit_subroutine_entry` 中的 `entry_shift` 逻辑一致。
- 扩展 `_ref_labels` 收集，包含 ASSIGN GOTO 的 `allowed_labels` 列表。

**2. 无参入口函数 ASSIGN 标号跟踪**（`_emit_subroutine_entry` 无参分支）

- 添加 `_all_func_labels = _collect_assign_target_labels(entry_body)` 收集所有 ASSIGN 可用的标号。
- 若 entry body 包含 ASSIGN GOTO，将 `_all_func_labels` 合并到 `_goto_target_labels` 中，确保这些标号在生成的 C++ 代码中作为 `label_N:` 标签出现。

### `todo.md`

- 将 `goto_label_across_entry` 标记为 `[x]`
- 更新统计：FAIL(CPP) 从 1 降至 0，总计从 1 降至 0
