# 修复 fixed-format 续行拼接问题

## 问题描述

`test/long_lines.f` 使用 F77 fixed-format 的列6续行标记（`&` 或数字），将长行（含超长字符串字面量、多行FORMAT等）拆成多个物理行。

转换后的 C++ 代码中，字符串字面量被截断，续行文字被误解析为标识符，导致 C++ 编译失败。例如：

```fortran
      write(6, '(a)') '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklm
     &nopqrstuvwxyz)!@#$%^&*(`~-_+=[{]}\|;:'",<.>/?'
```

被转换成：

```cpp
    f2c::write(6, "(a)"), '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklm, nopqrstuvwxyz;
```

## 根因分析

两个独立 bug 共同导致了失败：

### Bug 1: preprocessor 未拼接续行

`deepf2c/steps/step2_preproc.py` 中定义了 `_join_fixed_format()` 函数（用于拼接 fixed-format 续行：将列6有续行标记的行的列7+内容追加到前一行），但 `preprocess_file()` 中**从未调用**此函数。预处理后的文本仍保持原始物理行，续行标记（列6）未被处理。

### Bug 2: Lexer 截断超长行

`deepf2c/lexer/lexer.py` 的 `_tokenize_fixed_format()` 中，每行被截断至72列（标准F77卡片列宽）。即使 Bug 1 修复后逻辑行可长达200+字符，lexer 仍然截断至72列，丢失了续行拼接的全部内容。

## 修复方案

### 修改1：preprocessor 调用续行拼接

**文件**: `deepf2c/steps/step2_preproc.py`

在 `preprocess_file()` 中，对 fixed-format 文件（`.f`/`.for`/`.f77`）在标准化换行后调用 `_join_fixed_format()`：

```python
if _is_fixed_format(filepath):
    joined = _join_fixed_format(lines)
    text = "".join(joined)
```

加入位置在换行标准化之后、编码检测之前，确保后续流程接收到的是物理行已拼接的完整逻辑行文本。

### 修改2：Lexer 移除72列截断

**文件**: `deepf2c/lexer/lexer.py`

删除固定格式分词器中对 `line[:72]` 的截断。因为 preprocessor 已经拼接了续行，逻辑行可能超过72列，截断会丢失有效代码。

移除：
```python
# Trim to cols 1-72
if len(line) > 72:
    line = line[:72]
```

同时更新注释说明列7+取值的范围改为 `cols 7+` 而非 `cols 7-72`。

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/steps/step2_preproc.py` | `preprocess_file()` 中调用 `_join_fixed_format()` |
| `deepf2c/lexer/lexer.py` | 移除 `_tokenize_fixed_format()` 中72列截断 |

## 验证

- `test/long_lines.f`：从 ❌ C++编译失败 → ✅ PASS
- `test/string_compare.f`：从 ❌ C++编译失败 → ⚠ 输出不一致（build通过）
- `test/write_format.f`：从 ❌ C++编译失败 → ⚠ 输出不一致（build通过）
- 其他全部已 PASS 测试无回归
