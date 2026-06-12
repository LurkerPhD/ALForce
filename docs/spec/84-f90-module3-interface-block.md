# Fix: `f90_module3` — Module with Generic Interface (F90)

## 问题描述

`test/f90_module3.f90` 包含一个 Fortran 90 模块，其中定义了：
- 模块变量 `cnt`（有 DATA 初始化）
- 4 个 contained 子程序：`count1`, `count2`, `get_cnt`
- 通用接口 `interface adder` 搭配 `module procedure addint, addreal, adddouble`

转化时出现三个问题：
1. **`end interface` 导致模块解析提前退出**：模块体解析将 `end interface` 误认为 `end module`，导致 CONTAINS 段及所有 contained 子程序被跳过，`Program main` 单元也未生成。
2. **模块变量被局部变量遮盖**：contained 子程序中引用模块变量 `cnt` 时，代码生成器将其当作隐式变量就地声明（`f2c_real cnt = {0}`），遮盖了文件作用域的模块变量。
3. **通用接口未解析**：主程序中的 `call adder(ia, ib)` 等调用未注册到 `_known_subroutines` 中，被跳过生成注释 `// call to undefined subroutine: adder — skipped`。

## 修复方案

### 修改 1：`deepf2c/ast_nodes.py` — 新增 InterfaceBlock 节点类型

新增 `NodeType.INTERFACE` 枚举值和 `InterfaceBlock` 数据类，用于解析和序列化 Fortran `INTERFACE` 块。

### 修改 2：`deepf2c/parser/parser.py` — 处理 INTERFACE 块

1. **`parse_module()` 中**：`END INTERFACE` 不再触发模块体解析退出。修改 `end` 判断，仅检查 `end` 后是否为非块结束关键字（`INTERFACE`, `TYPE`, `IF`, `SELECT`, `DO`, `WHERE`, `FORALL`, `BLOCK`），如果是则跳过不退出。
2. **新增 `parse_interface()` 方法**：解析 `INTERFACE [name] ... MODULE PROCEDURE name ... END INTERFACE` 结构，生成 `InterfaceBlock` 节点。
3. **`parse_statement()` 中**：识别 `INTERFACE` 关键字并调用 `parse_interface()`。

### 修改 3：`deepf2c/codegen/generator.py` — 处理模块变量和通用接口

1. **模块变量识别**：
   - `_emit_subroutine()`：在 `declared` 集合初始化时加入模块变量名，避免 contained 子程序将其作为隐式变量重新声明。
   - `_emit_function()`：同样在隐式变量收集中跳过模块变量名。
2. **通用接口解析**：
   - `generate()` 预扫描中从 Module body 提取 `InterfaceBlock` 节点，构建 `_interface_map`（generic name → specific procedure list）。
   - 新增 `_resolve_generic_call()` 方法：根据 Call 语句的参数类型匹配具体的子程序，并生成对应的 ABI 调用。
   - `_emit_call()` 中：遇到未注册的子程序名时检查是否在 `_interface_map` 中，若是则调用 `_resolve_generic_call()` 解析。
3. **PRINT 语句函数调用修复**：在 WRITE/PRINT Item 处理中，对 `FunctionCall` 节点检查其是否有返回值类型（`_func_ret_types`），若有则直接使用 `_expr_str` 生成表达式调用而非子程序 ABI 调用模式。

### 修改 4：`deepf2c/steps/step3_parse.py` — 导入 InterfaceBlock

新增 `InterfaceBlock` 导入，确保序列化正常。

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/ast_nodes.py` | 新增 `NodeType.INTERFACE`, `InterfaceBlock` 类 |
| `deepf2c/parser/parser.py` | 新增 `parse_interface()`, 修改 `parse_module()` 和 `parse_statement()` |
| `deepf2c/codegen/generator.py` | 新增 `_resolve_generic_call()`, 修改预扫描和调用生成 |
| `deepf2c/steps/step3_parse.py` | 添加 `InterfaceBlock` 导入 |

## 影响状态

- **PASS (c)**: `test/f90_module3.f90`（解析/转换/编译通过，但 DIFF 阶段失败，见 85 号文档）
- **回归**: 无。模块解析改动增加了 `end interface` 检查，对其他测试没有影响。
- **注**: 完整的 PASS（包含输出比对）在 85 号文档 `fortran_list_real` 精度修复后才实现。
