# `external_arg_non_const.f` 外部子例程参数链式传递

## 问题描述

`test/external_arg_non_const.f` 包含一个外部子例程作为参数在多个子例程间链式传递并最终调用的模式：

```fortran
program prog
  external exch_imp
  call sub(exch_imp)
end

subroutine sub(exch)
  external exch
  dimension nc(2), nm(2)
  do i=1,2
    nc(i) = 13*i
  enddo
  call sub2(nc, nm, exch)
  write(6, *) nm
end

subroutine sub2(nc, nm, exch)
  dimension nc(2), nm(2)
  call exch(nc, nm)
end

subroutine exch_imp(nc, nm)
  dimension nc(2), nm(2)
  write(6, *) nc
  do i=1,2
    nm(i) = nc(i) + 19
  enddo
end
```

生成的 C++ 代码存在四个问题：

1. **Parser** `parse_external` 仅 `skip_to_eol()`，未提取外部子例程名称。
2. **`_collect_func_call_names`** 只检测 `FunctionCall` 类型，不检测 `Call` 类型（子例程调用用 `Call`）。
3. **子例程参数链式传递**：SUB 中 `exch` 作为参数传递给 SUB2（而非直接调用），未被识别为外部函数参数，导致生成错误的实参引用类型转换。
4. **数组写操作**：指针型数组参数（如 `nc`, `nm`）在 `write` 语句中无对应运行时重载，导致模板编译错误。

## 修复方法

修改 `deepf2c/parser/parser.py` 和 `deepf2c/codegen/generator.py`，共涉及 7 处改动：

### 1. `parser.py` — `parse_external` 提取外部名称

修改前仅跳过行尾，修改后使用 `_parse_variable_list` 风格提取逗号分隔的外部子例程/函数名：

```python
# 修改前
def parse_external(self) -> ASTNode:
    self.advance()
    self.skip_to_eol()
    return ASTNode(NodeType.DECLARATION)

# 修改后
def parse_external(self) -> ASTNode:
    self.advance()
    decl = Declaration(var_type="EXTERNAL")
    while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
        if self.match(TokenKind.DELIMITER, ","):
            self.advance()
            continue
        tok = self.peek()
        if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name_tok = self.advance()
            name = ...
            decl.variables.append(VariableInfo(name=name))
    return decl
```

### 2. `generator.py` — `_collect_func_call_names` 支持 `Call` 类型

```python
# 修改前
if tt == "FunctionCall":
# 修改后
if tt in ("FunctionCall", "Call"):
```

### 3. `generator.py` — `_scan_func_args` 支持 `Call` 类型

```python
# 修改前
if s.get("__type__") == "FunctionCall"
# 修改后
if s.get("__type__") in ("FunctionCall", "Call")
```

### 4. `generator.py` — 新增外部函数参数转发检测

在 `_emit_subroutine` 中，除检测直接调用的参数外，还检测传递给其他调用的参数：

```python
# 收集作为调用参数的参数名（链式传递）
call_arg_names: set = set()
for stmt in sub.get("body", []):
    if isinstance(stmt, dict) and stmt.get("__type__") == "Call":
        for a in stmt.get("args", []):
            if isinstance(a, dict) and a.get("__type__") == "Identifier":
                call_arg_names.add(a["name"].lower())

# 若非数组非 CHARACTER 的参数出现在调用参数中，视为外部函数引用
if pname_low in call_arg_names and pname_low not in param_dims \
   and param_types.get(pname_low) != "CHARACTER":
    external_param_names.add(pname_low)
```

### 5. `generator.py` — EXTERNAL 声明处理

在 `_emit_declaration` 中添加 EXTERNAL 处理分支，收集外部名称到 `_external_names`：

```python
if var_type == "EXTERNAL":
    for vi in stmt.get("variables", []):
        self._external_names.add(vi.get("name", "").lower())
    return
```

### 6. `generator.py` — `_emit_call` 参数处理

在参数处理中添加三个入口：
- **转发检测**：先检查参数是否为当前作用域的外部函数参数，若是则直接传递 `_p_xxx` void指针
- **外部名称**：检查是否为 `EXTERNAL` 声明的全局子例程名（非参数），使用 mangled 名
- **回调调用**：处理 `call exch(nc, nm)` 中 `exch` 为外部函数参数的情况，通过函数指针调用

### 7. `generator.py` — `_write_item_expr` 扩大数组检测

修改前只对指针基数组（ptr-based）生成 `f2c::ido` 展开，修改后对所有声明了维度的数组变量生成 ido：

```python
def _write_item_expr(self, node) -> str:
    expr = self._expr_str(node)
    if isinstance(node, dict) and node.get("__type__") == "Identifier":
        iname = node.get("name", "").lower()
        dims = self._get_var_dim(iname)
        if dims:
            size_expr = self._array_size_expr(dims)
            return f"f2c::ido(1, {size_expr}, [&](...) {{ return {iname}[...]; }})"
    return expr
```

## 涉及文件

- `deepf2c/parser/parser.py` — `parse_external` 修改
- `deepf2c/codegen/generator.py` — 上述 6 处改动

## 影响

- ✅ `external_arg_non_const` — 从 C++编译失败转为 PASS
- ✅ `add_reals` — 回归测试通过
- ✅ `common_equivalence_simple_1` — 回归测试通过
- 对其他测试无影响（改动针对特定模式，不会误触发）
