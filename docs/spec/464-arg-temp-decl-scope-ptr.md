# 修复函数调用参数临时变量破坏引用语义的问题

## 问题描述

当函数（FunctionCall）在表达式上下文中调用时，生成器使用 `_get_arg_temp_decl` 为标量参数创建
临时变量副本。例如 `IABS(MYLOC(I))` 生成 `_f2c_tmp_0 = i; MYLOC(&_f2c_tmp_0)`，
而非 `MYLOC(&i)`。

这导致两个问题：

1. **`LOC()` 地址计算错误**：NASTRAN 的 `corwds` 函数调用 `LOCFX(I)` 来计算数据库偏移。
   `LOCFX` 内部使用 `LOC(I)` 获取参数地址。临时变量拥有不同的地址，导致 `CORWDS` 返回错误的
   块距离。这最终导致 NASTRAN 的 D02 系列基准测试（刚度矩阵计算）全部 FAIL（DIFF）。

2. **引用修改失效**：被调用函数若通过 `void*` 修改参数值，修改的是临时变量而非原始变量。

## 根因

`src/codegen/generator.py` 中 `_get_arg_temp_decl` 方法（line 13689）对标量 Identifier 
参数总是创建临时副本：
```python
expr_str = self._expr_str(arg_node)
return f"{vtype} {tmp_name}; {tmp_name} = {expr_str};", f"&{tmp_name}"
```

但在 C++ 中，标量变量（无论是引用参数 `f2c_integer& i` 还是局部变量）始终是左值（lvalue），
可以直接取地址。创建临时副本不仅不必要，而且会改变地址语义。

## 修改

**文件**: `src/codegen/generator.py`

**修改前**（`_get_arg_temp_decl` 标量 Identifier 分支）：
```python
expr_str = self._expr_str(arg_node)
return f"{vtype} {tmp_name}; {tmp_name} = {expr_str};", f"&{tmp_name}"
```

**修改后**：
```python
expr_str = self._expr_str(arg_node)
return ("", f"&({expr_str})")
```

直接传递 `&expr_str` 而非创建临时变量。对于常规变量 `n` 生成 `&n`，
对于指针变量 `*p` 生成 `&(*p)` = `p`（数据地址），均可正确获得实际存储地址。

## 影响

- **修复 NASTRAN `mds/corwds`**：D02 系列 11 个基准测试从 DIFF 变为 PASS
- **所有 738 个小案例回归正常**：i4 和 i8 模式均全部 PASS
- **新增测试**：`tests/gap_corwds.f` 验证引用修改语义在函数调用链中正确传递
