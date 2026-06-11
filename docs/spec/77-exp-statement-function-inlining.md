# `exp.f` 语句函数内联参数替换修复

## 问题描述

`test/exp.f` 定义了一个 `tanh` 语句函数，其展开表达式中包含 `exp(x)` 调用：

```fortran
tanh(x)=(exp(x)-exp(-x))/(exp(x)+exp(-x))
write(*,*)tanh(x)
```

代码生成时语句函数内联采用 `str.replace(p, f"({arg_str})")` 做参数名替换。由于参数名 `x` 是 `exp` 的子字符串，替换后 `exp(x)` 被破坏为 `e(x)p((x))`，导致 C++ 编译失败。

## 修复方法

修改 `deepf2c/codegen/generator.py` 中 `_expr_str` 方法，将语句函数内联的参数替换从朴素的字符串替换改为正则表达式字边界匹配：

```python
# 修改前
result = result.replace(p, f"({arg_str})")

# 修改后
result = re.sub(
    r'(?<!\w)' + re.escape(p) + r'(?!\w)',
    f"({arg_str})",
    result
)
```

同时添加 `import re`。

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | 添加 `import re`；改写 `_expr_str` 内联替换逻辑 |

## 影响范围

- **修复成功**: 所有含语句函数且参数名可能为其他标识符子串的测试
- **回归风险**: 低 — 仅替换逻辑从 `str.replace` 改为 `re.sub` 字边界模式，语义更精确

## 测试结果

```
Phase 1: Configure ... ✓
Phase 2: Fortran Build ... ✓
Phase 3: Convert ... ✓
Phase 4: C++ Build ... ✓
Phase 5: Compare ... PASS
```
