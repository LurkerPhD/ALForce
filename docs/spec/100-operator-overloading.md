# 100 — 支持派生类型算符重载 (operator overloading)

## 问题

`test/operator_overload.f90` 案例使用 Fortran 派生类型 (`TYPE :: vec2d`) 并定义了三种接口重载：
- `INTERFACE OPERATOR(+)` → `vec_add`（向量加法）
- `INTERFACE OPERATOR(*)` → `vec_dot`（点积）
- `INTERFACE ASSIGNMENT(=)` → `vec_assign_real`（real→vec2d赋值）

原有 Pipeline 处理该案例时遇到以下问题：

### 1. 解析器：`%` 成员访问在 `parse_expression()` 中缺失

`parse_expression()` 包含二元运算符优先级爬升逻辑，但 `%`（DELIMITER 类型）仅在 `parse_assignment_or_call()` 中的 LHS 侧处理。RHS 表达式如 `a%x + b%y` 中，`a%x` 被解析为 `Identifier("a")`，其后的 `+ b%y` 被丢弃。

**修复**: 将 `%` 处理与二元运算符循环交织在一起。

### 2. 解析器：`InterfaceBlock.name` 未捕获算符名

`INTERFACE OPERATOR(+)` 和 `INTERFACE ASSIGNMENT(=)` 中，`operator` 和 `assignment` 是 KEYWORD 类型（不是 IDENTIFIER），`parse_interface()` 仅检查 IDENTIFIER，导致 `name` 为空。

**修复**: 在 `parse_interface()` 中添加对 KEYWORD "OPERATOR" 或 "ASSIGNMENT" 的检查，解析完整算符名（如 `operator(+)`、`assignment(=)`）。

### 3. 生成器：派生类型未写入头文件

生成的 `.h` 文件中没有 `struct vec2d` 定义，但 `extern "C"` 块中使用了 `vec2d` 作为返回类型。

**修复**: `_generate_header()` 中检查 `_derived_type_defs` 并将结构体定义写入头文件。

### 4. 生成器：结构体构造函数未识别

`vec2d(1.0, 2.0)` 被当作普通函数调用处理，生成为 `F2C_ABI_PROC(vec2d)(&tmp0, &tmp1)`。

**修复**: 在 `_expr_str()` 的 FunctionCall 分支中，检测函数名是否匹配已知派生类型名，匹配时输出聚合初始化语法 `TypeName{arg1, arg2}`。

### 5. 生成器：BinaryOp 算符重载未解析

`v1 + v2` 和 `v1 * v2` 被生成为原生 C++ 二元运算，但 `vec2d` 没有对应运算符定义。

**修复**: 在 `_expr_str()` 的 BinaryOp 分支中，检查操作数是否属于派生类型变量。如果是，查找 `_interface_map` 获取具体过程名，生成 ABI 调用（如 `F2C_ABI_MODULE(vec_mod, vec_add)(&v1, &v2)`）。

### 6. 生成器：赋值重载未处理

`v3 = 5.0`（将 REAL 赋给 vec2d）被生成为普通赋值，但 C++ 没有 `operator=(double)`。

**修复**: 在 `_emit_assignment()` 中检查 `ASSIGNMENT(=)` 接口。当目标变量类型为派生类型且 RHS 为标量时，生成对应 ABI 调用。

### 7. 生成器：结构体重复定义

派生类型同时出现在 `.h` 和 `.cpp`（`extern "C"` 内）导致重定义编译错误。

**修复**: `_emit_type_declaration()` 中检查类型是否已在头文件中定义（存在于 `_derived_type_defs`），如果是则跳过 `.cpp` 中的定义。

### 8. 生成器：赋值重载 LHS 不应使用临时变量

赋值重载时 LHS 被复制到临时变量再传地址，导致修改未生效于原变量。

**修复**: 赋值重载中 LHS 直接传原变量地址，不经过 `_get_arg_temp_decl`。

## 涉及文件

| 文件 | 变更 |
|------|------|
| `deepf2c/parser/parser.py` | `parse_expression()` 中交织 `%` 处理与二元算子循环；`parse_interface()` 支持 `operator(+)/assignment(=)` 名称解析 |
| `deepf2c/codegen/generator.py` | 预扫描阶段收集派生类型名；头文件生成结构体定义；`_expr_str()` 中结构体构造函数识别和算符重载；`_emit_assignment()` 中赋值重载；`.cpp` 中结构体去重 |

## 影响

- **operator_overload**: `convert失败` → `PASS`
- 未发现回归问题

## 状态

- **operator_overload**: ✅ PASS
- **其它依赖**: `interface`、`interface_block`、`add_reals`、`common_1` 均 PASS
