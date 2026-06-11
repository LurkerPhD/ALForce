# EQUIVALENCE 语句支持 — 变量与COMMON数组元素关联

## 问题描述

在 Fortran 中，`EQUIVALENCE` 语句可以让不同的变量共享同一段内存。当等价变量之一是 COMMON 块中的数组元素时（例如 `equivalence (ISYS(1), OUT)`），OUT 和 ISYS(1) 指向同一内存位置。

原先的 parser 只是跳过 EQUIVALENCE 语句（`skip_to_eol()`），导致等价关系完全丢失。生成的 C++ 代码将 OUT、NLPP 等变量声明为独立的局部变量，与 COMMON 块数组分离，造成输出不一致（DIFF）或编译失败。

**影响算例**:
- `equivalence.f` — 原为 C++编译失败，实为编译通过但输出不一致
- `common_equivalence_simple_1.f`, `common_equivalence_simple_2.f` — 输出不一致

## 修改方案

### 1. 解析器：正确解析 EQUIVALENCE 语句 (`parser.py`)

将 `parse_equivalence()` 从直接跳过改为解析等价组。每个 `(var1, var2, ...)` 为一个组，组内变量支持简单名称和数组元素引用（如 `ISYS(1)`）。

输出 AST 节点格式：
```json
{
  "__type__": "Equivalence",
  "groups": [
    [{"name": "ISYS", "indices": [1]}, {"name": "OUT", "indices": []}]
  ]
}
```

### 2. 代码生成器：为等价变量生成 C++ 引用 (`generator.py`)

新增两个辅助方法：

- **`_collect_equivalence_info(body, common_names)`**: 扫描 body 中的 Equivalence 节点，将非 COMMON 变量映射到 COMMON 数组元素。返回 `{alias_var: (array_name, indices)}`。

- **`_emit_equivalence_refs(equiv_map, scope_unit)`**: 生成 C++ 引用声明。例如将 `OUT` 生成为 `f2c_integer& out = isys[0];`（Fortran 1-based → C 0-based 转换）。

修改四个入口点使其支持等价信息:
- `_emit_program`
- `_emit_subroutine`（两处）
- `_emit_function_body_entries`

每处修改包含：
1. 在 `common_names` 收集后立即收集 `equiv_map` 和 `equiv_names`
2. 将 `equiv_names` 加入 `skip_names` 以跳过局部变量声明
3. 在 COMMON refs 后调用 `_emit_equivalence_refs`
4. 在隐式变量注入点跳过 `equiv_names`

### 3. 隐式变量注入保护

在多个隐式变量处理路径（`_pending_merge_decls`、first-use 注入、尾部注入）中添加 `equiv_names` 检查，防止等价别名变量被二次声明为局部变量。

## 影响

### 已修复
- `equivalence` — C++编译失败 → PASS
- `common_equivalence_simple_1` — 输出不一致 → PASS
- `common_equivalence_simple_2` — 输出不一致 → PASS

### 仍存在问题（待后续处理）
- `common_equivalence_simple_3~6` — 数组↔数组等价，或字符串等价，输出不一致
- `common_equivalence_1~5` — 数组↔数组等价，输出不一致
- `equivalence_01~12` — 多种等价场景，输出不一致
- `cray_pointer_equivalence` — 结合Cray指针的等价，convert失败

## 文件变更
- `deepf2c/parser/parser.py` — `parse_equivalence()` 重写
- `deepf2c/codegen/generator.py` — 添加 `_collect_equivalence_info` 和 `_emit_equivalence_refs`，修改 `_emit_program`、`_emit_subroutine`（两处）和 `_emit_function_body_entries`
- `PROGRESS.md` — 更新 3 个算例状态及统计表
