# fix: conv_recipe — DATA .true./.false. parsing for LOGICAL variables

## 问题描述

`test/conv_recipe.f` 包含一个 `DATA first /.true./` 语句，用于初始化 SAVE 变量 `first`。

在生成 C++ 代码时：
1. `.TRUE.` 在 DATA 语句中作为逻辑常量未被正确解析。词法分析将其识别为 OPERATOR，但 `parse_data()` 的值解析分支中没有处理 OPERATOR 类型的分支，导致 DATA 语句的 values 列表为空。
2. 由于 DATA 值缺失，`first` 被初始化为 `{0}`（false），导致第一次调用 `show_resolution` 时 `if (first)` 条件不成立，内部的 SAVE 变量初始化逻辑永远不执行。
3. 当 `h=1, k=2, l=3` 时，由于 `ass/bss/css` 未被初始化（仍为0），`dss = 0` 被误判为「无穷大」，输出为 `infinity` 而非正确的 `3.346435`。

## 修改方案

### 1. 解析器（`deepf2c/parser/parser.py`）

在 `parse_data()` 函数的值列表解析中，新增对 OPERATOR 类型的 `.true.` / `.false.`（及其短格式 `.t.` / `.f.`）的处理分支：

```python
elif self.peek().kind == TokenKind.OPERATOR and self.peek().value.upper() in (".TRUE.", ".FALSE.", ".T.", ".F."):
    tok = self.advance()
    val = 1 if tok.value.upper() in (".TRUE.", ".T.") else 0
    for _ in range(repeat_count):
        ds.values.append(Literal(value=val, lit_type="LOGICAL"))
```

### 2. 运行时（`deepf2c/runtime/f2c_data.h`）

为 `data_var<T>` 模板类新增两个修复：
- **模板构造函数**：`data_var(U&& v)` 接受任意可转换为 T 的类型。当 T 为 `f2c_logical`（struct 类型）且初始值为 `int` 字面量时，避免因两层用户定义类型转换而编译失败。
- **explicit operator bool()**：使 `data_var<f2c_logical>` 可以在 `if (var)` 条件下直接使用。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/parser/parser.py` | `parse_data()` 新增 `.true.`/`.false.` 逻辑常量处理分支 |
| `deepf2c/runtime/f2c_data.h` | `data_var` 模板新增模板构造函数和 `explicit operator bool()` |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean conv_recipe
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] conv_recipe ... ✓
Phase 2: CMake configure ...
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_conv_recipe_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS conv_recipe
```

回归测试验证已通过：`add_reals`, `array_ops`, `logical_a_or_b`, `logical_ops`, `and`, `not`, `or`, `save_0~3`, `if_endif`, `if_elseif_else_endif`, `data_01/02/08/10` 等已有 PASS 未受影响。
