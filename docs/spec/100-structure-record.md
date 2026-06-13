# structure_record: DEC STRUCTURE/RECORD support

## 问题描述

测试用例 `test/structure_record.f90` 使用了 DEC STRUCTURE/RECORD 语言扩展。

Fortran 源码：

```fortran
! STRUCTURE/RECORD (DEC extension, similar to TYPE)
      program test_structure
      implicit none
      structure /point_st/
        real x
        real y
        integer id
      end structure

      record /point_st/ pt, pts(3)
      record /rect_st/ r

      pt.x = 1.0
      pt.y = 2.0
      pt.id = 42
      write(6, '(2f5.1, i3)') pt.x, pt.y, pt.id
      ...
      end
```

转换失败原因：

1. **格式检测错误**：该文件使用 `.f90` 扩展名但实际为 fixed-format 布局（`c` 在 column 1 作为注释行）。预处理阶段以 free-format 处理，导致 `c`  开头注释行被当作标识符解析。
2. **STRUCTURE/RECORD 语法未实现**：DEC STRUCTURE 和 RECORD 关键字未被解析器识别，导致结构体定义和类型声明失败。
3. **成员访问 `.` 操作符缺失**：DEC STRUCTURE 使用 `.` 访问成员（如 `pt.x`），但解析器只支持 `%` 访问。
4. **词法分析 `.xxx.` 误识别**：`r.top_left.x` 中的 `.top_left.` 被词法分析器错误地识别为未知点操作符。

## 修改方案

### 1. 格式检测增强 (`step2_preproc.py`)

对于 `.f90` 扩展名的文件，增加 heuristic 检测：若某行以 `c`/`C` 开头且不是 Fortran 关键字（如 `CONTAINS`、`CALL` 等），则判定为 fixed-format。同时将 format 信息存入 preproc 输出，传递到 parse 阶段。

### 2. 词法分析修复 (`lexer.py`)

将点操作符识别限制为已知的 Fortran 授权操作符（`.EQ.`、`.NE.`、`.AND.`、`.OR.`、`.NOT.`、`.EQV.`、`.NEQV.`、`.LT.`、`.LE.`、`.GT.`、`.GE.`、`.TRUE.`、`.FALSE.`），防止误将 `.top_left.` 识别为操作符。

### 3. AST 节点扩展 (`ast_nodes.py`)

新增 `StructureDeclaration` 节点类型（`NodeType.STRUCTURE_DECLARATION`），复用 `TypeMember` 表示成员。

### 4. 解析器扩展 (`parser.py`)

- 新增 `parse_structure_block()`：解析 `STRUCTURE /name/ ... END STRUCTURE` 块
- 新增 `parse_record_declaration()`：解析 `RECORD /type/ var1, var2, ...` 声明
- 扩展 `parse_assignment_or_call()`：支持 `.` 成员访问（如 `pt.x`、`r.top_left.x`）
- 扩展表达式解析器 `parse_expression()`：支持 `.` 成员访问链

### 5. 代码生成扩展 (`generator.py`)

- 将 `StructureDeclaration` 收集到 `_derived_type_defs` 中
- 在头文件中生成 struct 定义
- 修复数组维度处理：支持纯整数维度（如 `dimension=[3]`）
- `StructureDeclaration` 在程序体中跳过不做代码生成

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/steps/step2_preproc.py` | 增强 fixed-format 检测 heuristic；增加 `!` 在 column 1 的注释识别；存储 format 到输出 |
| `deepf2c/steps/step3_parse.py` | 读取 preproc 的 format 信息而非重新从扩展名推导；导入 `StructureDeclaration` |
| `deepf2c/lexer/lexer.py` | 限制点操作符识别为已知操作符集合 |
| `deepf2c/ast_nodes.py` | 新增 `StructureDeclaration` 节点和 `STRUCTURE_DECLARATION` 枚举 |
| `deepf2c/parser/parser.py` | 新增 STRUCTURE/RECORD 解析；扩展 `.` 成员访问支持 |
| `deepf2c/codegen/generator.py` | STRUCTURE → struct 代码生成；数组维度处理修复 |

## 测试结果

```bash
$ python3 run.py --fc ifort --int8 --real8 --clean structure_record
...
[1/1] PASS structure_record
...
Overall                  1       1       0       0       0
```

回归测试（受影响案例全部 PASS）：

```bash
$ python3 run.py --fc ifort --int8 --real8 --clean add_reals write_star array_ops structure_record derived_type derived_type_nested
...
Overall                  6       6       0       0       0
```
