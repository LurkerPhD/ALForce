# 修复 fixed-format 空行续行和列72截断问题

## 问题描述

`test/string_spanning_continuation_lines.f` 是一个 F77 fixed-format 程序，其字符串字面量跨多行续行，中间存在空白行（仅有空格），且字符串末尾有字符位于列73+：

```fortran
      write(6, *) 'some here                                            x
                    
                                                                         x
                    
     & and more'
```

转换后的 C++ 代码中，字符串字面量被截断（`'some here                                            x` 缺少闭合引号），后续文本被误解析为标识符，导致 C++ 编译失败。

## 根因分析

`deepf2c/steps/step2_preproc.py` 中 `_join_fixed_format()` 函数存在三个问题：

### Bug 1：未截断列73+内容

固定格式中列73+的字符被 Fortran 忽略，但 preprocessor 未做截断处理。行1末尾的 `x` 位于列73，被保留在字符串中，导致字符串字面量畸形。

### Bug 2：短行（len < 7）处理错误

`len(line) < 7` 的短行（例如纯空格行）被单独处理为新的逻辑行并填充6个空格前缀。这些行实际上应被视为空白续行 —— 不被处理，也不打断续行链。

### Bug 3：空白行打断续行链

两段续行之间的空白行（列1-72全为空格）在固定格式中通常被编译器忽略。但当前实现将空白行视为新的逻辑行，导致续行标记 `&`（列6）作用在空白行而非原始行上。

## 修复方案

**文件**: `deepf2c/steps/step2_preproc.py`

重写 `_join_fixed_format()` 的处理逻辑：

1. 将每行截断至72列（移除列73+的内容）
2. 空白行（列1-72全为空格）直接跳过，不产生新的逻辑行，不打断续行链
3. 短行自动填充至至少7列，使列分析和续行判定统一

关键代码变更：

```python
# Step 1: truncate to 72 columns
if len(stripped) > 72:
    stripped = stripped[:72]

# Step 3: join continuations
for line in processed:
    # Pad short lines
    if len(line) < 7:
        line = PAD + line
    # Skip blank lines (cols 1-72 all spaces)
    if line.rstrip(' ') == '':
        continue
    # Continuation logic ...
```

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/steps/step2_preproc.py` | `_join_fixed_format()` 加入列72截断、空白行跳过、短行填充 |

## 验证

- `test/string_spanning_continuation_lines.f`：从 ❌ C++编译失败 → ✅ PASS
- 已有 PASS 测试（`add_reals`、`write_star`、`write`）无回归
