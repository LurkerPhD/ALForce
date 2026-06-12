# interface: INTERFACE block inside subroutine with internal procedure

## 问题描述

测试用例 `test/interface.f` 在 C++ 编译阶段失败。Fortran 代码如下：

```fortran
      subroutine foo
        interface bar
        subroutine baz bind(c)
        end
        end interface
        print*, "foo"
        end

        program main
            call foo
        end
```

生成的 C++ 代码包含两个 `main()` 函数：一个来自 `implied_program`（错误地将 `print*, "foo"` 解析为独立程序），另一个来自正确的 `PROGRAM main`。两个 `main()` 导致 C++ 编译失败：

```
error: redefinition of 'int main(int, char**)'
```

## 问题定位

问题的根本原因在 `parser/parser.py` 的 `parse_interface()` 方法中。当解析 INTERFACE 块体时，遇到内部子程序（`subroutine baz bind(c)`）的 `END` 语句（第5行），`parse_interface()` 将其误判为 `END INTERFACE` 并退出循环。

具体流程：
1. `parse_interface()` 在 INTERFACE 块内部遇到 `END`（第5行，即子程序 `baz` 的结束）
2. 当前代码只检查 `END` 后是否紧跟 `INTERFACE` 关键字，若不是则直接 `break`
3. 由于第5行 `END` 后是换行符（不是 `INTERFACE`），代码执行 `skip_to_eol()` 后 `break`
4. `parse_interface()` 返回后，光标停留在第6行 `END INTERFACE` 前
5. `_parse_remaining_into_body()` 看到 `END`，将其视为子程序 `foo` 的结束，退出循环
6. 剩下的 `print*, "foo"` 和 `END` 被顶层解析器误认为一个 `implied_program`

## 修改内容

### `deepf2c/parser/parser.py`

`parse_interface()` 方法中，修改 `END` 的处理逻辑（第817-825行）：

```python
# 修改前：遇到任意 END 就 break
if self.match(TokenKind.KEYWORD, "END"):
    self.advance()
    if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "INTERFACE":
        self.advance()
    if self.peek().kind == TokenKind.IDENTIFIER:
        self.advance()
    self.skip_to_eol()
    break

# 修改后：只有 END INTERFACE 才 break，否则跳过内部子程序的 END 继续
if self.match(TokenKind.KEYWORD, "END"):
    self.advance()
    if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "INTERFACE":
        self.advance()
        if self.peek().kind == TokenKind.IDENTIFIER:
            self.advance()
        self.skip_to_eol()
        break
    # 否则是内部子程序/函数的 END — 跳过并继续
    if self.peek().kind == TokenKind.KEYWORD:
        self.advance()
    if self.peek().kind == TokenKind.IDENTIFIER:
        self.advance()
    self.skip_to_eol()
    continue
```

## 生成代码效果

```cpp
// 修改前（含错误的 implied_program）
void FOO() {
    // Local variables
    // Local variables  ← 没有 PRINT 语句
}

// PROGRAM implied_program
int main(int argc, char** argv) {
    f2c::write(6), "foo";    ← PRINT 在错误的位置
    return 0;
}

// PROGRAM main
int main(int argc, char** argv) {
    FOO();
    return 0;
}

// 修改后（正确）
void FOO() {
    f2c::write(6), "foo";    ← PRINT 正确在子程序内
}

// PROGRAM main
int main(int argc, char** argv) {
    FOO();
    return 0;
}
```

## 影响范围

- 仅影响在子程序/函数内部包含 INTERFACE 块、且块内有子程序声明的测试用例
- 不会影响其他已有 PASS 测试
- 纯解析器层面的修改，不影响代码生成、运行时和语义分析

## 状态

- ✅ `interface` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
