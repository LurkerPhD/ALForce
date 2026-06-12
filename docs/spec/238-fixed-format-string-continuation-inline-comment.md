# 修复 fixed-format 字符串续行中 `!` 被误认为行内注释问题

## 问题描述

`test/long_lines.f` 是一个 F77 fixed-format 程序，包含多种跨行续写场景：

1. 长字符串字面量跨行续写，其中续行片段包含 `!` 字符
2. 长 FORMAT 语句跨行续写
3. 长 WRITE 列表跨行续写
4. 长条件表达式跨行续写

转换生成的 C++ 代码中，字符串字面量被截断（`!` 之后的内容丢失且缺少闭合引号），导致 C++ 编译失败。

```fortran
      write(6, '(a)') '0123456789...hijklm
     &nopqrstuvwxyz)!@#$%^&*(`~-_+=[{]}\|;:''",<.>/?'
```

生成的错误 C++ 代码：
```cpp
f2c::write(6, "(a)"), '0123456789...wxyz);  // 截断且引号不匹配
```

## 根因分析

`deepf2c/steps/step2_preproc.py` 中 `_join_fixed_format()` 函数在处理续行片段时，无条件调用 `_strip_inline_comment()` 移除行内注释。该函数扫描到 `!` 字符后即截断，但未能识别 `!` 是否位于跨行字符串字面量内部 —— 因为字符串起始于上一行，单行扫描无法获知当前是否处于字符串上下文。

续行片段 `nopqrstuvwxyz)!@#$%^&*(`～-_\+\=\[\]\{\}\|;:''",<.>/?` 中的 `!` 位于字符串内部（在 `)...` 之后的 `!@#$%`），被错误地作为行内注释截断。

## 修复方案

**文件**: `deepf2c/steps/step2_preproc.py`

新增 `_is_inside_string()` 辅助函数，追踪跨行字符串状态。在拼接续行片段前，检查当前累积的逻辑行末尾是否处于字符串内部：

- 如果处于字符串内部：**不**调用 `_strip_inline_comment()`，保留 `!` 作为字符串内容
- 如果不在字符串内部：继续原有行为，移除行内注释

关键代码变更：

```python
def _is_inside_string(text: str) -> bool:
    """Check if text ends inside an open string literal."""
    in_string = False
    sq = ''
    i = 0
    while i < len(text):
        ch = text[i]
        if in_string:
            if ch == sq:
                # Check for escaped quote ('')
                if i + 1 < len(text) and text[i + 1] == sq:
                    i += 2
                    continue
                in_string = False
        elif ch in "'\"":
            in_string = True
            sq = ch
        i += 1
    return in_string
```

在 `_join_fixed_format()` 的续行处理逻辑中：

```python
cont_char = line[5]
if cont_char not in (' ', '0', '\t') and result:
    inside_string = _is_inside_string(result[-1])
    stmt = line[6:] if len(line) > 6 else ''
    if not inside_string:
        stmt = _strip_inline_comment(stmt)
    result[-1] = result[-1] + stmt
else:
    ...
```

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/steps/step2_preproc.py` | 新增 `_is_inside_string()` 函数；`_join_fixed_format()` 续行处理增加字符串状态追踪 |

## 验证

- `test/long_lines.f`：从 ❌ C++编译失败 → ✅ PASS
- 已有 PASS 测试无回归
