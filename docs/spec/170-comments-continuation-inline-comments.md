# Fix: Skip comment lines and strip inline comments when joining fixed-format continuation lines

## 问题

`test/comments.f` 输出不一致 (DIFF)。该测试文件大量使用固定格式中的注释行（`C` 开头的行）和内联注释（`!`），并混合了续行（column 6 的 `&` 标记）。

原有 `_join_fixed_format` 未处理以下情况：

1. **注释行不应参与续行连接**。原实现将 `C` 开头的注释行当作普通行处理，导致续行内容被附加到注释行，而非前一代码行。例如：

   ```fortran
   c5         ← 注释行
        &nums(2)  ← 续行
   ```

   原结果：`c5nums(2)`（错误）
   正确结果：`dimensionnums(2)`（续行应接在前一非注释行之后）

2. **内联注释不应混入连接结果**。续行上的 `!` 注释在连接后与前面代码行的 `!` 注释合并，导致第一个 `!` 吞掉后续所有代码内容。例如：

   ```fortran
           nums(i)!c10
   c12
   c
   c
        &! c13
        &=!c14
   c
   c
   c
        &i+47! c15
   ```

   原连接结果：`nums(i)!c10! c13=!c14i+47! c15`
   lexer 遇到第一个 `!` 即视为注释，导致赋值语句 `nums(i) = i + 47` 丢失。

3. **关键字-标识符粘连**。续行连接后关键字和标识符直接相邻（如 `dimensionnums(2)`），lexer 的贪婪读取将其视为一个整体标识符 `DIMENSIONNUMS`，无法识别 `DIMENSION` 关键字。

## 修复

### 1. `deepf2c/steps/step2_preproc.py`

- `_join_fixed_format`: 跳过 `C/c/*` 列1注释行（在填充前检测），使续行正确连接到前一非注释代码行
- 新增 `_strip_inline_comment` 辅助函数：删除行内 `!` 注释（考虑字符串保护），在连接续行前/后调用，确保只保留有效代码

### 2. `deepf2c/lexer/lexer.py`

- 新增 `_find_keyword_split` 静态方法：当一个完整词不在关键字表中时，尝试从词首开始查找最长匹配的关键字前缀，将余下部分作为标识符发出
- lexer 识别标识符时，若非关键字且能拆分为关键字+标识符，则拆分发出

## 影响

- C++ 编译通过: `comments`
- C++ 输出对比通过: `comments`
- 其他测试不受影响（续行连接的语义仅在 `C` 注释行和内联 `!` 注释混合使用时改变）
