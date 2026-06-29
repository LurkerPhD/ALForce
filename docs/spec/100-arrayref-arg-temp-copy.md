# arrayref_arg: Temp copy created for ArrayRef arguments loses reference semantics

## 问题描述

当数组元素引用（如 `Z(1)`）作为函数调用的实参时，生成器会创建一个临时变量保存该元素的值，并将临时变量的地址传递给被调用函数。这导致被调用函数修改的是临时变量，而不是原始数组元素，破坏了引用语义。

### NASTRAN 中表现

`mis/comb1` 在 D02 子结构组合测试中崩溃（SIGSEGV）。根本原因是：

1. `COMB1` 调用 `KORSZ(Z(1))` 获取可用内存大小
2. 生成的 C++ 代码创建了临时变量 `_f2c_tmp_0 = z(1)`，将 `&_f2c_tmp_0` 传给 `KORSZ`
3. `KORSZ` 使用 `LASTAD - LOCFX(I) + 1` 计算可用内存，其中 `LOCFX(I)` 获取参数的内存地址
4. 临时变量在栈上，其地址与空白 COMMON（/ZZZZZZ/）无关
5. `LASTAD` 默认初始化为 0，因此 `KORSZ` 返回负数
6. `LCORE = NZ - 6*IBUF - 3` 为负数，不满足 `LCORE > 0`
7. 触发 `CALL MESAGE(8, 0, AAA)` → "INSUFFICIENT CORE AVAILABLE FOR SUBROUTINE COMB1"

## 问题定位

`_get_arg_temp_decl()` 方法在 `generator.py` 中对 `ArrayRef` 和伪装成 `FunctionCall` 的数组引用做了统一处理——创建临时副本。

### ArrayRef 分支（原有代码）

```python
if isinstance(arg_node, dict) and arg_node.get("__type__") == "ArrayRef":
    ...
    expr_str = self._expr_str(arg_node)
    return f"{vtype} {tmp_name}; {tmp_name} = {expr_str};", f"&{tmp_name}"
```

### FunctionCall 伪装数组引用分支

`A(5)` 在某些上下文中由解析器生成为 `FunctionCall` 节点（name="A"）而非 `ArrayRef`，同样进入了创建临时副本的代码路径。

## 修改内容

### `src/codegen/generator.py`

两处修改：

**1. ArrayRef 分支** — 不再创建临时副本，直接传地址：

```python
if isinstance(arg_node, dict) and arg_node.get("__type__") == "ArrayRef":
    # 数组元素有稳定地址（local、COMMON、static），无需临时副本
    expr_str = self._expr_str(arg_node)
    return "", f"&{expr_str}"
```

**2. FunctionCall 伪装数组引用分支** — 检查是否具有数组维度，若有则直接传地址：

```python
if isinstance(arg_node, dict) and arg_node.get("__type__") == "FunctionCall":
    aname = arg_node.get("name", "").lower()
    arr_dims = self._get_var_dim(aname)
    if arr_dims:
        # 伪装成函数调用的数组引用，直接传地址
        expr_str = self._expr_str(arg_node)
        return "", f"&{expr_str}"
    # 真实函数调用：创建临时变量保存返回值地址
    ...
```

## 生成代码效果

### `comb1.cpp`

```cpp
// 修改前
f2c_real _f2c_tmp_0; _f2c_tmp_0 = z(1);
nz = F2C_ABI_PROC(korsz)(&_f2c_tmp_0);  // 栈上临时变量地址 → KORSZ 返回负数

// 修改后
nz = F2C_ABI_PROC(korsz)(&z(1));  // blank COMMON 地址 → KORSZ 返回正确大小
```

## 影响范围

- 所有涉及数组元素作为函数调用的实参时，不再创建临时副本
- 不影响标量变量作为实参（标量仍然使用临时副本，这是安全的）
- 不影响 `CALL` 语句中的数组引用（该路径已经正确处理）

## 测试验证

- `mis/comb1` NASTRAN C++ benchmark: 132/132 PASS（原 8 FAIL → 全部 PASS）
- 全量回归测试（i4 + i8）：726/726 PASS, 0 FAIL, 0 DIFF

## 状态

- ✅ `mis/comb1` — 基准测试 132 案例全部 PASS
- ✅ 全量回归（i8）— 726 PASS, 0 FAIL, 0 DIFF
- ✅ 全量回归（i4）— 726 PASS, 0 FAIL, 0 DIFF
