# 修复 DIMENSION 声明中的复合表达式解析

## 问题描述

`test/dimensions.f` 测试包含多种 DIMENSION 声明方式：
- 一维动态数组：`dimension nums(sz)`
- 假设大小：`dimension nums(*)`
- 非标准下界：`dimension nums_0(0:*)`
- 复合表达式上界：`dimension nums_r(-1:sz-2)`
- 多维：`dimension nums(sz1, sz2, sz3)`

生成 C++ 后编译失败，原因是数组维度的步长计算错误。

### 根因分析

两处问题：

1. **Parser 层面**：`_parse_dim_bound()` 过于简单，只能解析单个标识符或整数字面量，无法处理复合表达式如 `sz-2`。解析时，把 `0:sz1-1` 中的 `-` 误判为维度分隔符，导致 AST 产生 4 个维度 `[[0, "sz1"], [-1], [0, ":"], ["*"]]` 而非正确的 2 个维度 `[[0, "sz1-1"], [0, "*"]]`。

2. **Codegen 层面**：`_dim_stride_str()` 等方法未处理 `*` 作为维度上界（如 `[0, "*"]`），导致生成 `"(* - 0 + 1)"` 等非法表达式。

### 涉及的 AST 描述

以 `sub2` 中的 `nums_0(0:sz1-1, 0:*)` 为例：
- 错误：`dims=[[0, "sz1"], [-1], [0, ":"], ["*"]]`（4 维）
- 正确：`dims=[[0, "sz1-1"], [0, "*"]]`（2 维）

## 修改方案

### Parser 修改 (`deepf2c/parser/parser.py`)

将 `_parse_dim_bound()` 替换为 `_read_dim_expr()`：

```python
def _read_dim_expr():
    """Read tokens of a dimension bound expression until a delimiter
    (',' ')' ':') is encountered. Returns int for integer values,
    str for compound expressions like 'sz-2'."""
    parts = []
    while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
        tok = self.peek()
        if tok.kind == TokenKind.DELIMITER and tok.value in (",", ")", ":"):
            break
        parts.append(self.advance().value)
    if not parts:
        return None
    combined = "".join(parts)
    try:
        return int(combined)
    except ValueError:
        return combined
```

同时简化了维度解析循环的 if/elif 分支结构，统一通过 `_read_dim_expr()` 读取所有类型的维度边界。

### Codegen 修改 (`deepf2c/codegen/generator.py`)

四个函数需要同步支持 `*` 作为上界的处理：

| 函数 | 修改内容 |
|------|---------|
| `_array_dim_size` | 增加 `hi in (":", "*", None)` 检查→返回 "1" |
| `_compute_total_size` | 增加 `d[1] not in (":", "*", None)` 检查 |
| `_dim_stride_str` | 增加 `hi in (":", "*", None)` 检查→返回 "1" |
| `_array_size_expr` | 增加 `d[1] not in (":", "*", None)` 检查 |
| `_is_ptr_based_array` | 增加 `hi in ("*", ":")` 检查以正确识别指针传递数组 |

## 影响评估

- 修复 `dimensions.f` 由 C++编译失败 → PASS
- 未引入回归（现有 PASS/DIFF/FAIL 状态不变）
- 依赖维度的其他案例不受影响

## 参考

- test: `test/dimensions.f`
- 修改文件: `deepf2c/parser/parser.py`, `deepf2c/codegen/generator.py`
