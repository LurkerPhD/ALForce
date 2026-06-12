# goto_target_before_else: Label on CONTINUE before ELSE in IF block

## 问题描述

测试用例 `test/goto_target_before_else.f` 在 C++ 编译阶段失败。Fortran 代码如下：

```fortran
subroutine sub(i, j)
  if (i .lt. 2) then
    if (j .lt. 2) then
      write(6, '(a)') 'A'
      goto 10
    endif
    write(6, '(a)') 'B'
10  continue
  else
    write(6, '(a)') 'C'
  endif
end
```

其中 label `10` 位于 `CONTINUE` 语句上，且该语句位于外层 IF 块的 THEN 分支末尾、ELSE 分支之前。C++ 编译器报错：`error: label 'label_10' used but not defined`。

## 问题定位

两个问题：

1. **Parser 中 label 丢失**: `parser.py` 的 `parse_statement()` 方法在遇到 `LABEL` token 时正确解析了标签值（行 852-853），但在返回 `ASTNode(NodeType.CONTINUE)` 时没有将标签设置到节点上。当 `parse_statement()` 被 IF 块体解析器（行 2197-2198）调用时，调用方**不**处理标签（与主文体解析器行 708-716 不同），标签因此永久丢失。

2. **Codegen 缺少 CONTINUE 处理器**: `generator.py` 的 `_emit_statement()` 方法没有处理 `NodeType.CONTINUE`（node_type == 19），导致即使标签被正确解析，也无法为 `;`（空语句）生成对应的 C++ 代码。

## 修改内容

### `deepf2c/parser/parser.py`

`parse_statement()` 方法中，CONTINUE、CYCLE、EXIT 三个从关键字直接返回 `ASTNode` 的分支，在返回前将 `label` 赋值给节点的 `label` 字段：

```python
# 修改前 (line 955-962):
elif value == "CONTINUE":
    self.advance()
    return ASTNode(NodeType.CONTINUE)
elif value == "CYCLE":
    self.advance()
    return ASTNode(NodeType.CYCLE)
elif value == "EXIT":
    self.advance()
    return ASTNode(NodeType.EXIT)

# 修改后:
elif value == "CONTINUE":
    self.advance()
    stmt = ASTNode(NodeType.CONTINUE)
    if label:
        stmt.label = label
    return stmt
elif value == "CYCLE":
    self.advance()
    stmt = ASTNode(NodeType.CYCLE)
    if label:
        stmt.label = label
    return stmt
elif value == "EXIT":
    self.advance()
    stmt = ASTNode(NodeType.EXIT)
    if label:
        stmt.label = label
    return stmt
```

### `deepf2c/codegen/generator.py`

`_emit_statement()` 方法中添加对 `NodeType.CONTINUE`（node_type == 19）的处理，生成空语句 `;`：

```python
# 在 CYCLE/EXIT 之前添加:
elif stmt.get("node_type") == 19:  # NodeType.CONTINUE (no-op)
    self._emit(";")
```

## 生成代码效果

```cpp
if (f2c_logical(i < 2)) {
    if (f2c_logical(j < 2)) {
        f2c::write(6, "(a)"), 'A';
        goto label_10;
    }
    f2c::write(6, "(a)"), 'B';
    label_10:
    ;        // CONTINUE 对应空语句，标签位于此处
} else {
    f2c::write(6, "(a)"), 'C';
}
```

## 影响范围

- 仅影响包含 labeled CONTINUE/CYCLE/EXIT 语句且标签作为 GOTO 目标的测试用例
- 不会影响其他已有 PASS 测试

## 状态

- ✅ `goto_target_before_else` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
