# 141 - TRANSPOSE intrinsic + implied-DO variable naming fix

## 问题描述

`test/transpose.f` 使用 Fortran 内置函数 `TRANSPOSE` 对一个 2×3 矩阵进行转置。原测试状态为 "C++编译失败"，有两个问题：

1. **编译期错误**: DATA 初始化的数组 `a`（类型 `f2c::data_var<f2c_integer>[6]`）无法传递给 `f2c::arr2d` 构造函数。`arr2d` 只接受 `T*` 类型的指针，但 `data_var<T>[]` 数组退化为 `data_var<T>*`，缺少隐式转换。

2. **运行时错误**: 隐含 DO 循环 `(A(I,J), J=1,3)` 生成的 lambda 参数名为大写 `J`，但 `_expr_str()` 将所有标识符生成小写 `j`，导致 body 中引用的 `j` 指向外层变量而非 lambda 参数，输出全零。

## 修改内容

### 1. `deepf2c/runtime/array.h`

- 添加 `data_var<T>` 前向声明
- `arr1d`: 新增 `data_var<T>*` 构造函数重载
- `arr2d`: 新增 `data_var<T>*` 构造函数重载
- 通过 `&(*p)` 利用 `data_var<T>::operator&()` 的隐式 `T*` 转换

### 2. `deepf2c/codegen/generator.py`

- `_emit_implied_do()`: `do_var = item.get("var", "i")` → `.lower()`
- `_ido_expr()`: `do_var = item.get("var", "i")` → `.lower()`
- 确保 lambda 参数名与 `_expr_str()` 生成的标识符大小写一致

## 影响范围

- 所有包含 DATA 初始化数组 + `arr2d`/`arr1d` 构造的测试受益
- 所有使用隐含 DO 的测试中，DO 变量名大写时 lambda 参数名与 body 引用一致

## 测试状态

- `test/transpose.f`: BUILD → PASS
- `python3 run.py --int8 --real8 --clean transpose`: 全部 5 阶段通过
