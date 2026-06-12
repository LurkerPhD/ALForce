# fix: call_no_var_func — Cray pointer in COMMON with no-arg subroutine call

## 问题描述

`test/call_no_var_func.f` 中，Cray POINTER 变量 `p` 位于 COMMON 块 `/marc/` 中，主程序通过 `call s` 调用无参子程序后，子程序修改了 `p` 的值（`p = loc(sa)`），返回后主程序读取 `p` 的 pointee `a` 的值。

生成 C++ 代码有三个问题：

1. **COMMON 变量类型推断错误**：Cray POINTER 变量 `p` 按隐式规则被推断为 `REAL`（首字母 `p`），生成 `f2c_real&`，但实际应作为指针变量存储地址值，需要 `f2c_integer` 才能正确存储 `loc()` 返回的地址。

2. **Pointee 更新使用直接转换**：当 `p` 被赋值后，更新 pointee 的代码 `sb = (f2c_integer*)p` 在 `p` 是 COMMON 引用时非法（不能将 double 直接转型为指针）。

3. **子程序调用后不更新 COMMON pointee**：`call s` 后，main 中的 pointee `a` 未随 `p` 的变化而更新，因为 COMMON 变量不在参数列表中。

## 修改方案

### 1. `_emit_common_refs` — 修复 COMMON 变量类型推断

在 `deepf2c/codegen/generator.py` 中，`_emit_common_refs` 在推断 COMMON 变量类型时，检查变量是否是 Cray POINTER 变量（出现在 `_pointee_map.values()` 中），如果是，则强制使用 `INTEGER` 类型而非隐式规则。

```python
# Cray pointer COMMON variables store addresses — always integer
ptr_vals = getattr(self, '_pointee_map', {})
is_cray_ptr = vn in ptr_vals.values()
if is_cray_ptr:
    vt_name = "INTEGER"
```

### 2. `_emit_assignment` — 修复 COMMON pointee 更新

在 pointee 更新代码中，当 `tgt_key` 是 COMMON 变量时，使用 `reinterpret_cast` 从引用中提取指针位，而非直接转型：

```python
if tgt_key in self._common_var_names:
    self._emit(f"{pointee_name} = reinterpret_cast<{pointee_type}*>(*reinterpret_cast<f2c_ptr_int*>(&{tgt_key}));")
else:
    self._emit(f"{pointee_name} = ({pointee_type}*){tgt_key};")
```

### 3. `_emit_call` — 子程序调用后更新 COMMON pointee

在 `_emit_call` 子程序调用后，增加对 COMMON 中 Cray POINTER 变量的 pointee 更新：

```python
for pn, pv in list(self._pointee_map.items()):
    if pv in self._common_var_names:
        pt = self._local_var_types.get(pn, "f2c_integer")
        self._emit(f"{pn} = reinterpret_cast<{pt}*>(*reinterpret_cast<f2c_ptr_int*>(&{pv}));")
```

### 4. `_emit_assignment` — HOLLERITH 赋值给 INTEGER 目标

当 HOLLERITH 字面量赋值给 INTEGER 类型变量时，直接计算整数位模式值作为字面量，而非通过 `hollerith_to_real` 再隐式转换：

```python
if (isinstance(value, dict) and value.get("lit_type") == "HOLLERITH" and tgt_key):
    tgt_ctype = self._local_var_types.get(tgt_key, "")
    if tgt_ctype and "integer" in tgt_ctype.lower():
        h_str = str(value.get("value", "0"))
        val_str = CppGenerator._hollerith_to_int_str(h_str)
```

### 5. `_hollerith_to_int_str` — 修复空间填充迭代次数

`_hollerith_to_int_str` 中迭代 `range(min(count, int_size))` 只覆盖了原始字符数，缺少高位空间填充字节。改为 `range(int_size)` 使得填充的空间字符也能被正确编码：

```python
for i in range(int_size):
    val |= ord(chars[i]) << (i * 8)
```

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 5 处修改 |

## 测试结果

```bash
$ python3 run.py --int8 --real8 --clean call_no_var_func
```

```
Phase 4: Run & compare (1 tests)
    [1/1] PASS call_no_var_func
```

**无回归**：已有 PASS 的 cray_pointer 和 common 相关测试全部通过。
