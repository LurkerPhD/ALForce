# fix: hollerith_repeat — 修复 COMMON 变量 DATA 中 Hollerith 重复值的初始化

## 问题描述

`test/hollerith_repeat.f` 测试案例中，COMMON 变量 `IBD8` 通过 Hollerith 重复值初始化：

```fortran
COMMON /IFPX1 / IBD8(100)
character*4 IBD8
DATA IBD8 /100*4H****    /
```

C++ 输出为 `|*   |`（仅第一个字符正确），而 Fortran 输出为 `|****|`。

根本原因：在 `_build_data_map()` 中，Hollerith 值以元组 `("HOLLERITH", "4H****")` 形式存储到 `_file_data_map`。但在生成 COMMON 变量 DATA 初始化代码时，`_hollerith_or_char_str()` 仅检查 `dict` 格式的 AST `Literal` 节点（含 `__type__`、`lit_type` 字段），无法识别元组格式，导致回退到 `_expr_str()`，生成的 C++ 代码为 `('HOLLERITH', '4H****')` —— C++ 逗号表达式，实际只赋了多字符字面量。

## 修改方案

在 `_hollerith_or_char_str()` 中增加对元组格式 `("HOLLERITH", raw_str)` 的分支处理。当 `is_char_context=True` 时，检测 `val_node` 是否为形如 `("HOLLERITH", ...)` 的元组，若是则提取字符串内容并返回正确的 C++ 字符串字面量。

## 变更文件

| 文件 | 说明 |
|------|------|
| `deepf2c/codegen/generator.py` | 在 `_hollerith_or_char_str` 中增加元组格式处理分支 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean hollerith_repeat
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS hollerith_repeat
```

回归测试：所有 `hollerith*` 测试（共 9 个）中 8 个 PASS，`real_hollerith` 为预存构建失败（`data_var<double>` 与字符串字面量的比较问题，与本修改无关）。
