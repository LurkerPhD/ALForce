# Fix: Named EXIT/CYCLE and construct labels (Fortran 90)

## 问题

`exit_cycle_named.f90` 使用了 F90 命名构造（construct name）语法：
- `outer: do i=1,5` — 命名 DO 循环
- `exit outer` — 退出指定外层循环
- `cycle outer2` — 跳过指定外层循环的本次迭代

转换 C++ 时出现两个问题：

1. **Parser 不识别构造标签**：`outer: do ...` 中的 `outer:` 被当作普通标识符处理，
   紧跟的 `:` (DELIMITER) 导致 `parse_statement()` 返回 `None`，触发 `skip_to_eol()`，
   将整个 `DO i=1,5` 循环吞掉。

2. **Parser 不捕获 EXIT/CYCLE 的循环名**：`exit outer` 中的 `outer` 未被消耗，
   留作后续的 `Identifier` 节点。EXIT/CYCLE 节点缺少 `loop_name` 属性。

3. **ast_to_dict 丢弃动态属性**：EXIT/CYCLE 使用 `ASTNode` 基类（有 `__dataclass_fields__`），
   `ast_to_dict` 只序列化声明字段，动态添加的 `loop_name` 被丢弃。

4. **Generator 不支持命名 EXIT/CYCLE**：始终生成 `break;`/`continue;`，
   无法跳出/跳过指定循环。

## 修复

### 1. `deepf2c/ast_nodes.py` — DoLoop 添加 construct_name 字段

```python
class DoLoop(ASTNode):
    ...
    construct_name: str = ""  # F90 construct name: "outer" in "outer: do i=1,5"
```

### 2. `deepf2c/parser/parser.py` — 三处修改

a) 新增 `_try_parse_construct_name()` 方法，识别 `IDENTIFIER :` 模式：

```python
def _try_parse_construct_name(self) -> str:
    if self.peek().kind == TokenKind.IDENTIFIER:
        saved = self.pos
        name = self.advance().value
        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
            self.advance()  # consume ':'
            return name
        self.pos = saved
    return ""
```

b) `_parse_remaining_into_body()` 和 `_parse_do_body()` — 在调用
`parse_statement()` 前检查构造标签，解析后设置 `construct_name`：

```python
construct_name = self._try_parse_construct_name()
stmt = self.parse_statement()
if construct_name and isinstance(stmt, DoLoop):
    stmt.construct_name = construct_name
```

c) `parse_statement()` 中 EXIT/CYCLE 处理 — 消耗可选的循环名：

```python
elif value == "CYCLE":
    self.advance()
    stmt = ASTNode(NodeType.CYCLE)
    if self.peek().kind == TokenKind.IDENTIFIER:
        stmt.loop_name = self.advance().value
    return stmt
# 同样处理 EXIT
```

### 3. `deepf2c/steps/step3_parse.py` — ast_to_dict 保留动态属性

在 dataclass 序列化分支末尾，添加 `__dict__` 中非声明字段的序列化：

```python
for key, value in node.__dict__.items():
    if key in node.__dataclass_fields__ or key in result:
        continue
    # 序列化 loop_name 等动态属性
```

### 4. `deepf2c/codegen/generator.py` — 生成命名循环标签和 goto

a) `_emit_do()` — 命名循环包装额外作用域：

```cpp
{  // construct outer
    for (...) {
        // body
    f2c_continue_outer: ;
    }
f2c_exit_outer: ;
}
```

b) EXIT/CYCLE 语句 — 有 `loop_name` 时生成 `goto`：

```python
if loop_name:
    self._emit(f"goto f2c_exit_{loop_name};")  # 或 f2c_continue_
else:
    self._emit("break;")  # 或 "continue;"
```

## 文件变更

- `deepf2c/ast_nodes.py`
- `deepf2c/parser/parser.py`
- `deepf2c/steps/step3_parse.py`
- `deepf2c/codegen/generator.py`

## 影响

- PASS: `exit_cycle_named`, `loop_do1`, `loop_do2`
