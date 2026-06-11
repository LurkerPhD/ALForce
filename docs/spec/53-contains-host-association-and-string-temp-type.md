# Fix: CONTAINS host association and string literal temp type

## 问题

`contains_func_in_sub` 测试有两个编译错误：

1. **字符串临时变量类型错误**: 在`_expr_str`中，函数调用`bar("world", bb)`的字符串字面量参数被生成为`f2c_integer _f2c_tmp_0 = "world"`，应为`f2c::fstring<N>`。

2. **缺少宿主关联(Host association)**: 内嵌函数`bar`引用了父程序`foo`中的变量`test1`、`test2`、`cc`，但这些变量未传递到内嵌函数的作用域中。

## 修复

### 1. 字符串字面量临时变量类型 (`generator.py`)

新增`_get_arg_temp_decl()`方法，根据AST节点的`lit_type`返回正确类型的临时变量声明：

- `INTEGER` → `f2c_integer`
- `REAL`/`DOUBLE` → `f2c_real`
- `CHARACTER` → `f2c::fstring<N>`

替换`_expr_str`中两处硬编码`f2c_integer`的临时变量生成代码。

### 2. 宿主关联(Host association) (`generator.py`)

新增方法：

- `_get_parent_declared_vars()` — 收集父单元的变量声明信息
- `_get_parent_host_vars_for_contained()` — 分析内嵌子程序引用了哪些父变量
- `_collect_contained_refs()` / `_collect_expr_refs()` — 递归收集引用
- `_get_call_host_args()` — 生成调用处的宿主变量地址表达式

修改逻辑：

- `generate()` — 预处理所有单元的`contains`，计算宿主变量并存入`self._contained_parent_vars`
- 前向声明 — 为含有宿主变量的内嵌子程序添加`void* _p_host_xxx`参数
- `_emit_subroutine()` / `_emit_function()` — 接受`parent_host_vars`参数，生成额外的`void*`参数和转型语句
- `_emit_unit()` — 调用内嵌子程序发射时传入宿主变量信息
- `_expr_str` / `_emit_call` — 在调用内嵌子程序时传入宿主变量的地址
- `_generate_header()` — 同步更新头文件中的声明

### 3. 防止重复声明

在`_emit_subroutine()`和`_emit_function()`中，将宿主变量名加入`param_names`集合，避免后续隐式变量分析重复声明。

## 文件变更

- `deepf2c/codegen/generator.py`

## 影响

- fix: `contains_func_in_sub`（PASS）
