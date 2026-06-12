# IAND 内建函数与整数指数幂

## 问题描述

`test/iand.f` 测试用例在 Fortran→C++ 转换过程中遇到了编译失败。问题出在 `2**IPROC` 表达式中：代码生成器将 `**` 运算符映射为 `f2c::pow()`，但运行时 `pow()` 只有复数类型的重载，没有整数型的重载。

```fortran
program iand_example
    integer ICODE, IPROC, result
    ICODE = 13
    IPROC = 3
    result = IAND(ICODE, 2**IPROC)
    print *, 'IAND(ICODE,2**IPROC) =', result
end program iand_example
```

生成的 C++ 代码：
```cpp
result = f2c::bit_iand(icode, f2c::pow(2, iproc));  // 编译错误！
```

错误信息：
```
error: no matching function for call to 'pow(int, f2c_integer&)'
```

## 根因分析

代码生成器（`generator.py`）的 `**` 运算符处理逻辑只检查了右操作数是否为 `INTEGER` 字面量（`Literal` 节点），若是则使用 `f2c::pow_int()` 进行整数幂运算；否则退化为 `f2c::pow()`。

对于 `2**IPROC`，右操作数 `IPROC` 是一个 `Identifier` 节点（变量引用），不是 `Literal`，因此误用了 `f2c::pow()`，而 `pow()` 只有 `f2c_complex×f2c_real` 和 `f2c_dcomplex×f2c_double` 重载，导致整数参数组合无法编译。

## 修改方案

### 修改文件

- **`deepf2c/codegen/generator.py`**
  - 在 `**` 运算符处理中，扩展整数指数检测：对于 `Identifier` 类型的右操作数，查询 `_local_var_types` 字典判断变量是否为整数类型（`f2c_integer` 或 `int`），若是也使用 `pow_int`

- **`deepf2c/runtime/intrinsics.h`**
  - 新增 `pow(f2c_integer, f2c_integer)` 和 `pow(int, f2c_integer)` 重载，转发到 `pow_int`，作为兜底保障

### 改动细节

1. **`generator.py:7487-7497`** — 增强整数指数检测
   ```python
   if op == "**":
       right_node = node.get("right")
       is_int_exp = False
       if isinstance(right_node, dict):
           if right_node.get("__type__") == "Literal" and right_node.get("lit_type") == "INTEGER":
               is_int_exp = True
           elif right_node.get("__type__") == "Identifier":
               rname = right_node.get("name", "").lower()
               rtype = self._local_var_types.get(rname, "")
               if "f2c_integer" in rtype or rtype == "int":
                   is_int_exp = True
       if is_int_exp:
           return f"f2c::pow_int({left}, {right})"
       else:
           return f"f2c::pow({left}, {right})"
   ```

2. **`intrinsics.h`** — 新增整数 `pow` 重载
   ```cpp
   inline f2c_integer pow(f2c_integer x, f2c_integer m) {
       return pow_int(x, m);
   }
   inline f2c_integer pow(int x, f2c_integer m) {
       return pow_int(static_cast<f2c_integer>(x), m);
   }
   ```

## 影响范围

- **PASS**: `iand` — 从 convert失败 转为 PASS
- **无回归**: 其他涉及 `**` 运算的用例不受影响（`pow_int` 路径仅在整数指数时使用，与之前逻辑一致）
- **不涉及**: 实数/复数指数的 `**` 运算不受影响，仍走 `pow()` 路径

## 已验证

```
[1/1] PASS iand
```

## 状态

✅ 已完成
