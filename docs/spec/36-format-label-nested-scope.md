# FORMAT 标签的递归收集支持

## 问题描述

当 FORMAT 语句嵌套在 `DoLoop`、`IfBlock` 等复合语句体内部时，代码生成器未能正确收集其格式字符串。导致 `WRITE` 语句引用这些 FORMAT 标签时无法找到对应的格式字符串，进而使用 `.unformatted()`（无格式写入）代替格式化写入。

## 根因

`CppGenerator._format_labels` 通过列表推导式仅从程序单元（子程序/函数/主程序）的顶层 `body` 中收集 `Format` 节点，未递归进入 `DoLoop`、`IfBlock`、`SelectCase`、`WhereConstruct`、`ForallConstruct` 等嵌套的作用域。

## 修复方案

1. 在 `CppGenerator` 类中添加 `_collect_format_labels(self, body)` 方法，递归遍历：
   - `DoLoop.body`
   - `IfBlock.then_body` / `else_body` / `else_if_blocks`
   - `SelectCase.cases` / `default_body`
   - `WhereConstruct.body` / `elsewhere_body`
   - `ForallConstruct.body`

2. 替换三处原先的扁平列表推导式：
   - 主程序（`_visit_program_unit`）
   - 子程序/函数的 local vars 初始化阶段
   - 另一个子程序/函数的 local vars 初始化阶段（模块相关）

## 涉及文件

- `src/codegen/generator.py` — 新增 `_collect_format_labels()` 递归方法，替换三处 `_format_labels` 赋值
- `tests/format_nested.f` — 新增测试案例，其中 FORMAT 标签 100 和 200 分别位于程序顶层和 DO 循环体内
