# Fix: Fortran `sizeof` intrinsic mapped to C++ `sizeof` keyword (cray_pointer4)

## 问题

`cray_pointer4.f` 使用 Fortran intrinsic `sizeof(i)` 获取整型变量 `i` 的字节大小。解析器将其解析为 `FunctionCall` 节点（name="sizeof"），但代码生成器在 `FORTRAN_INTRINSIC_TO_C` 映射表中没有找到 `SIZEOF`，将其当作普通用户函数处理，经过 `_mangle_name()`（`name.upper()`）生成为大写 `SIZEOF(...)`，导致 C++ 编译报错：

```
error: 'SIZEOF' was not declared in this scope
    ib = (ia + (2 * SIZEOF(&_f2c_tmp_0)));
```

此外，由于走的是用户函数 ABI 路径，还额外生成了临时变量 `_f2c_tmp_0 = i` 并取地址传参，使生成的代码变得复杂。

## 修复

### `ast_nodes.py` — 添加 `SIZEOF` → `sizeof` 映射

在 `FORTRAN_INTRINSIC_TO_C` 字典中添加一行：

```python
"SIZEOF": "sizeof",
```

映射后，`_expr_str()` 中的 `FunctionCall` 处理路径：
1. `FORTRAN_INTRINSIC_TO_C.get("SIZEOF")` 返回 `"sizeof"` — 进入已知 intrinsic 路径
2. 生成 `sizeof(i)` — 直接使用 C++ 的 `sizeof` 关键字，无需临时变量和取地址

## 文件变更

- `deepf2c/ast_nodes.py` — FORTRAN_INTRINSIC_TO_C 添加 `"SIZEOF": "sizeof"`

## 影响

- fix: `cray_pointer4`（C++编译失败 → PASS）
- 其他使用 `sizeof` 表达式的测试自动受益（若有）
