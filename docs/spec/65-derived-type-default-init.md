# 65 - Derived Type Default Initialization Support

## 问题

`test/derived_type_default_init.f90` 定义了包含默认初始值的派生类型 (TYPE)，但该用例因 **C++编译失败** 被标记为未通过。

生成的 C++ 代码中：
- `TYPE(config)` 和 `TYPE(settings)` 作为未定义的函数调用处理，编译报错 `'TYPE' was not declared in this scope`
- 结构体成员访问 `cfg%mode` 等被忽略
- 结构体构造函数 `config(mode=2, ...)` 未被正确解析

## 修复方法

### 1. AST 节点扩展 (`ast_nodes.py`)

- 新增 `NodeType.TYPE_DECLARATION` 枚举值
- 新增 `TypeMember` 数据类，表示派生类型的成员字段
- 新增 `TypeDeclaration` 数据类，表示 `TYPE :: name ... END TYPE` 块
- 新增 `MemberAccess` 数据类（已有 `MEMBER_ACCESS` 节点类型，缺少对应数据类）

### 2. 解析器扩展 (`parser.py`)

- `parse_program_units()`: 处理顶层 `TYPE :: name` 块，调用 `parse_type_block()`
- `_parse_remaining_into_body()`: 在子程序/程序体内检测 `TYPE :: name` 块
- `parse_module()`: 在模块体内检测 `TYPE :: name` 块
- 新增 `parse_type_block()`: 解析 `TYPE :: name ... END TYPE`，提取成员声明
- `parse_statement()`: 将 `"TYPE"` 加入关键字分发列表
- `parse_declaration()`: 支持 `TYPE(name)` 语法，将 `var_type` 设为 `"TYPE(name)"`
- `parse_expression()`: 在二元运算符循环后添加 `%` 成员访问处理，创建 `MemberAccess` 节点
- 添加 `=` 到 `_PREC` 运算符优先级表（优先级 1），支持结构体构造函数中的关键字参数 `key=value`
- `_parse_variable_list()`: 支持 `=` 后跟表达式的 F90 风格初始化值
- `parse_assignment_or_call()`: 支持 `name%member(indices)` 语法

### 3. 序列化修复 (`step3_parse.py`)

- `ast_to_dict()`: 处理 dataclass 字段中的字典类型值，确保嵌套 `Literal` 等对象被递归序列化

### 4. 代码生成器扩展 (`generator.py`)

- `_c_type()`: 处理 `"TYPE(name)"` 格式，提取结构体名称
- 新增 `_emit_type_declaration()`: 为每个派生类型生成 C++ struct 定义，包含默认成员值
- `_emit_statement()`: 添加 `TypeDeclaration` 分发
- `_expr_str()`: 添加 `MemberAccess` (`target.member`)、`MemberArrayRef` (`target.member[idx]`) 处理
- `_emit_declaration()`: 处理结构体构造函数初始化（`config(mode=2, ...)` → `{2, ...}`）
- `_emit_declaration()`: 派生类型变量使用 `= {}` 而非 `= {0}`，保留 struct 默认值

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/ast_nodes.py` | 新增 `TypeMember`、`TypeDeclaration`、`MemberAccess` 数据类；新增 `TYPE_DECLARATION` 枚举 |
| `deepf2c/parser/parser.py` | 新增 `parse_type_block()`；修改 `parse_program_units()`、`parse_statement()`、`parse_declaration()`、`parse_expression()`、`_parse_variable_list()`、`parse_assignment_or_call()`、`_parse_remaining_into_body()`、`parse_module()` |
| `deepf2c/steps/step3_parse.py` | 修改 `ast_to_dict()` 递归处理字典值 |
| `deepf2c/codegen/generator.py` | 新增 `_emit_type_declaration()`；修改 `_c_type()`、`_emit_statement()`、`_expr_str()`、`_emit_declaration()` |

## 影响

- 新 PASS: `test/derived_type_default_init.f90`
- 对其他测试无回归影响
