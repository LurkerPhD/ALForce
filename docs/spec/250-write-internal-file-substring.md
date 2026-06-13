# `write_internal_file_3.f` — 内部 WRITE 到字符串子串 PASS

## 问题描述

`test/write_internal_file_3.f` 测试内部 WRITE 语句写入字符变量的子串范围：

```fortran
character buf*6
num = -2
buf = 'AbCdEf'
write(buf(2:4), '(i3)') num
write(6, '(''num = ('',a,'')'')') buf
```

即将格式化后的 `num`（`-2`，通过 `(i3)` 格式化为长度为3的字符串）写入 `buf(2:4)` 子串，
再将整个 `buf` 输出为字符串。

## 失败原因

当 `internal_file` 为 `ArrayRef`（如 `buf(2:4)` 被解析为数组切片）时，
代码生成器在生成 `sprintf_sub` 调用时错误地处理了 `indices` 结构：

```python
start = self._expr_str(indices[0])
end = self._expr_str(indices[-1])
```

但 `indices` 在 AST 中的结构是 `[[Literal(2), Literal(4)]]`（外层列表包含一个子列表 `[start, end]`），
而非 `[Literal(2), Literal(4)]`。因此 `_expr_str` 收到的是列表对象而非 AST 节点，
触发 fallback 的 `str(node)` 路径，导致 Python 字典表示形式的原始 JSON 文本泄露到生成的 C++ 代码中：

```cpp
f2c::sprintf_sub(buf, [{'__type__': 'Literal', ...}], [{'__type__': 'Literal', ...}], "(i3)", num);
```

## 修改方案

### `deepf2c/codegen/generator.py` — 修复 ArrayRef 子串索引提取

修改 `_emit_io()` 方法中 `is_arrayslice` 分支的索引提取逻辑：

```python
# 修改前
start = self._expr_str(indices[0])
end = self._expr_str(indices[-1])

# 修改后
sub = indices[0] if indices else [1, 1]
start = self._expr_str(sub[0] if isinstance(sub, list) else sub)
end = self._expr_str(sub[1] if isinstance(sub, list) else sub)
```

修正后生成的 C++ 代码正确：

```cpp
f2c::sprintf_sub(buf, 2, 4, "(i3)", num);
```

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/codegen/generator.py` | 修改 |
| `PROGRESS.md` | 更新（`[x]` 标记 + 统计） |
| `docs/spec/250-write-internal-file-substring.md` | 新增 |

## 影响

- `write_internal_file_3.f`: **C++编译失败 → PASS**
- 其他涉及 `ArrayRef` 类型 internal_file 的测试不受负面影响
  （确认 `write_internal_file`, `write_internal_file_2`, `write_internal_file_4` 仍 PASS）
