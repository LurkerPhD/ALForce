# data_byte: EQUIVALENCE between BYTE and CHARACTER*1

## 问题描述

测试用例 `test/data_byte.f` 在 C++ 编译阶段失败。Fortran 代码如下：

```fortran
program prog
character*1 cx
byte bx
equivalence(bx, cx)
data bx /88/
write(6, '(a)') cx
end
```

程序将 `bx`（BYTE 类型）与 `cx`（CHARACTER*1 类型）通过 EQUIVALENCE 共享内存，
然后用 DATA 语句设置 `bx = 88`（ASCII 'X'），最后以 `'(A)'` 格式输出 `cx`。

生成的 C++ 代码为：

```cpp
static f2c::data_var<f2c_i1> bx = 88;
char& cx = bx[(1 - 1)];  // 编译错误
```

错误信息：

```
error: no match for 'operator[]' (operand types are 'f2c::data_var<signed char>' and 'int')
```

## 问题定位

`deepf2c/codegen/generator.py` 中 `_emit_equivalence_refs()` 方法处理局部变量间（非 COMMON）的 EQUIVALENCE 时，
`_collect_equivalence_info()` 对无下标的标量变量默认设置 `base_indices = [1]`。

随后在 emit 阶段（`else` 分支，第 2378 行），代码用 `indices = [1]` 生成下标 `(1 - 1)`，
导致对 `data_var<T>` 类型使用 `operator[]` —— 而 `data_var<T>` 是标量包装器，没有实现 `operator[]`。

## 修改内容

### `deepf2c/codegen/generator.py`

在 `_emit_equivalence_refs()` 的局部标量 EQUIVALENCE 分支中，增加对非 COMMON 标量的特殊处理：

当 base 变量是非 COMMON 标量（`base_dims` 为空且 `base_name not in common_names`）时，
使用 `reinterpret_cast` 进行类型别名引用，而不是生成数组下标：

```python
# 修改前
sub_strs = []
for i, idx in enumerate(indices):
    lb = self._dim_lower_bound(i, base_name) if i < len(base_dims) else 1
    sub_strs.append(f"({idx} - {lb})")
subscript = "][".join(sub_strs) if sub_strs else ""
if subscript:
    self._emit(f"{c_type}& {safe_name} = {safe_base}[{subscript}];")
else:
    self._emit(f"{c_type}& {safe_name} = {safe_base};")

# 修改后
if not base_dims and base_name not in common_names:
    # Base is a non-COMMON scalar — use reinterpret_cast for type aliasing
    self._emit(f"{c_type}& {safe_name} = *reinterpret_cast<{c_type}*>(&{safe_base});")
else:
    sub_strs = []
    ...
```

## 生成代码效果

```cpp
// 修改前（编译错误）
char& cx = bx[(1 - 1)];

// 修改后
char& cx = *reinterpret_cast<char*>(&bx);
```

## 影响范围

- 仅影响包含不同类型间标量 EQUIVALENCE 的测试用例（如 BYTE ↔ CHARACTER*1）
- 不影响已有的 COMMON 块 EQUIVALENCE 处理
- 不影响数组 EQUIVALENCE 的处理
- 不影响其他已有 PASS 测试

## 状态

- ✅ `data_byte` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
