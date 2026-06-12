# 208: Fix CONTAINS conflict name — subroutine call to lambda

## 问题描述

当多个父程序单元包含同名 CONTAINS 子程序（如 `foo` 和 `baz` 都包含 `bar`），
生成 C++ 代码时，`CALL bar` 被错误地生成为 `F2C_ABI_PROC(bar)()`（全局函数调用），
而非调用 `BAR()`（当前作用域的 lambda 变量）。

这是因为 `_emit_call()` 在发射 CALL 语句时（line 6448），
直接使用预先计算的 `sym_name`（即 `F2C_ABI_PROC(bar)`），
而没有检查 `_contained_lambda_names` 集合。

## 修复

`deepf2c/codegen/generator.py` `_emit_call()` 方法：

在发射调用语句前，检查 `name.lower()` 是否在 `_contained_lambda_names` 中。
若是，则使用 `_mangle_name(name)`（返回大写的 lambda 变量名）替代 `_abi_name(name)`。

```python
# 修复前
self._emit(f"{sym_name}({', '.join(all_arg_strs)});")

# 修复后
if name.lower() in self._contained_lambda_names:
    self._emit(f"{self._mangle_name(name)}({', '.join(all_arg_strs)});")
else:
    self._emit(f"{sym_name}({', '.join(all_arg_strs)});")
```

## 生成效果对比

修复前生成:
```cpp
void F2C_ABI_PROC(foo)() {
    auto BAR = [&]() -> void {
        f2c::write(6), "bar in foo";
    };
    F2C_ABI_PROC(bar)();  // error: bar_ not declared
}
```

修复后生成:
```cpp
void F2C_ABI_PROC(foo)() {
    auto BAR = [&]() -> void {
        f2c::write(6), "bar in foo";
    };
    BAR();  // calls lambda correctly
}
```

## 文件变更

- `deepf2c/codegen/generator.py` — line 6448: 添加 `_contained_lambda_names` 检查

## 影响

- fix: `contains_conflict_name` — 构建 + 运行 + 输出对比全部通过 ✓
- 无回归：`contains_sub_in_sub`、`contains_sub_in_sub2`、`contains_sub_in_if` 仍然 PASS ✓
