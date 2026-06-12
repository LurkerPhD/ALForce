# DO标签 + WHILE 组合解析 fix: `do_while`

## 问题描述

`test/do_while.f` 包含两个 DO WHILE 循环：

```fortran
do while (i .lt. 169)
  write(6, *) i
  i = i + 45
enddo
do 10 while (i .lt. 281)
  write(6, *) i
  i = i + 67
10 enddo
```

第一个 `DO WHILE`（无标签）被正确解析为 `while` 循环。但第二个 `DO 10 WHILE`（带标签 `10` 的 DO WHILE）被错误地解析为无限循环（`for (;;) {}`），因为：

1. 解析器读取 `DO` 后，检查下一个 token 是否 `WHILE`——但 `10`（INTEGER_LIT）在前，匹配失败
2. 解析器将 `10` 作为标签读取后，检查下一个 token 是否 `IDENTIFIER`——但 `WHILE` 是 KEYWORD，匹配失败
3. 最终落入"无变量 DO"分支，生成 `for (;;) {}`（无限循环），导致 C++ 运行时超时

## 修复方案

### 修改: `deepf2c/parser/parser.py` — `parse_do()` 方法（第 2731 行附近）

在"DO WHILE"（无标签）和"DO label var = start, end"之间插入新的分支，处理 `DO label WHILE (condition)` 语法：

```python
# DO label WHILE (condition)
if self.peek().kind == TokenKind.INTEGER_LIT:
    label = int(self.advance().value)
    if self.match(TokenKind.KEYWORD, "WHILE"):
        self.advance()
        self.expect(TokenKind.DELIMITER, "(")
        condition = self.parse_expression()
        self.expect(TokenKind.DELIMITER, ")")
        loop = DoLoop(is_do_while=True, while_condition=condition, label=label)
        self._parse_do_body(loop.body, label)
        return loop
else:
    label = 0
```

**关键逻辑**：
1. 若 `DO` 后的 token 是 INTEGER_LIT（如 `10`），先读取标签号
2. 接着检查下一个 token 是否 `WHILE`：若是，则解析为带标签的 DO WHILE；若不是，则回退到普通的带标签 DO 循环处理（原分支）

`else: label = 0` 处理无标签的情况（无标签 DO WHILE 已在前面分支处理完毕，此处仅覆盖无标签、无 WHILE 的常规 DO 循环路径）。

## 影响范围

- **新增 PASS**: `do_while`
- **无回归风险**: 仅当 `DO label WHILE` 出现时进入新分支；原有 `DO variable`、`DO WHILE`、`DO label variable` 路径均不受影响
