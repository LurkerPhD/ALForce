# Fix: `elemental_function` — ELEMENTAL 函数数组结果在 WRITE/PRINT 中的处理

## 问题描述

`test/elemental_function.f90` 包含一个 F90 模块 `elem_mod`，定义了三个 ELEMENTAL 函数：
`elem_square`、`elem_clamp` 和 `elem_weighted`。主程序调用这些函数时，既传标量也传数组参数。

转化后 C++ 编译失败：

```
error: cannot convert 'f2c_real*' {aka 'double*'} to 'f2c_real' {aka 'double'} in initialization
```

### 生成的问题代码

```cpp
f2c_real _f2c_el_3[5] = {0};
for (f2c_integer _f2c_i3 = 0; _f2c_i3 < 5; _f2c_i3++) {
    _f2c_el_3[_f2c_i3] = F2C_ABI_MODULE(elem_mod, elem_square)(&a[_f2c_i3]);
}
f2c_real _f2c_io_ret_4 = _f2c_el_3;  // ERROR: assigning array to scalar
f2c::write(6, "(5f6.1)"), _f2c_io_ret_4;
```

### 根因

Fortran 的 ELEMENTAL 函数在传数组参数时，会逐元素应用并返回同形状的数组。
代码生成器 `_emit_elemental_loop()` 正确创建了临时数组 `_f2c_el_N` 并用循环填充，
但在 WRITE/PRINT 的 IO 列表提取阶段（`_should_extract` 路径），将数组名 `_f2c_el_N` 
赋值给了标量临时变量 `_f2c_io_ret_N`，导致类型不匹配。

## 修改方案

在 `deepf2c/codegen/generator.py` 的 WRITE 和 PRINT 函数提取逻辑中，
检测当前函数是否为 ELEMENTAL 且实参包含数组。如果是，则跳过标量临时变量创建，
直接将数组结果通过 `f2c::ido` 包装传递给 WRITE/PRINT。

### WRITE 提取逻辑修改

```python
# 修改前
_call_expr = self._expr_str(_item)
self._tmp_counter += 1
_tmp_name = f"_f2c_io_ret_{self._tmp_counter}"
self._emit(f"{_ret_type} {_tmp_name} = {_call_expr};")
_extracted_items.append(_tmp_name)

# 修改后
# 检测 ELEMENTAL 函数数组参数
_is_el_arr = False
_el_arr_size = 0
if _n_lower in self._elemental_funcs:
    _el_args = _item.get("args", [])
    _el_arr_size = self._find_elemental_array_size(_el_args)
    if _el_arr_size > 0:
        _is_el_arr = True
_call_expr = self._expr_str(_item)
if _is_el_arr:
    # 直接使用 f2c::ido 包装数组结果
    _extracted_items.append(
        f"f2c::ido(1, {_el_arr_size}, "
        f"[&](f2c_integer _f2c_fi) {{ return {_call_expr}[(_f2c_fi - 1)]; }})"
    )
else:
    self._tmp_counter += 1
    _tmp_name = f"_f2c_io_ret_{self._tmp_counter}"
    self._emit(f"{_ret_type} {_tmp_name} = {_call_expr};")
    _extracted_items.append(_tmp_name)
```

### 修正后的生成代码

```cpp
f2c_real _f2c_el_3[5] = {0};
for (f2c_integer _f2c_i3 = 0; _f2c_i3 < 5; _f2c_i3++) {
    _f2c_el_3[_f2c_i3] = F2C_ABI_MODULE(elem_mod, elem_square)(&a[_f2c_i3]);
}
f2c::write(6, "(5f6.1)"), f2c::ido(1, 5, [&](f2c_integer _f2c_fi) { return _f2c_el_3[(_f2c_fi - 1)]; });
```

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/codegen/generator.py` | 修改 WRITE 和 PRINT 提取逻辑，共 3 处 |

## 涉及的 Fortran 特性

| 特性 | 说明 |
|------|------|
| `MODULE` | 模块定义和引用 |
| `ELEMENTAL` | 逐元素函数，对数组参数逐元素应用 |
| `CONTAINS` | 模块内包含函数 |
| `WRITE(6, fmt) func(arr)` | I/O 列表中 ELEMENTAL 函数返回数组 |

## 影响状态

- **PASS**: `test/elemental_function.f90`
- **回归检查**: 无。ELEMENTAL 检测仅在 `_n_lower in self._elemental_funcs` 且数组参数尺寸 > 0 时触发，不影响非 ELEMENTAL 函数调用或标量参数的代码路径。
