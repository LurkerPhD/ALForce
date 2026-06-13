# fix: contains_sub_in_if_loc — internal function call in IF condition with .not. operator and CYCLE

## 问题描述

测试 `test/contains_sub_in_if_loc.f` 包含一个 CONTAINS 内部函数 `is_a_hard_edge`，在主程序中有两种调用模式：

1. `if (.not.is_a_hard_edge(n1,n2,m1))` — 逻辑函数在 IF 条件中与 `.not.` 运算符配合
2. `if (.not.is_a_hard_edge(n1,n2,m1)) cycle` — 同上但出现在 DO 循环中配合 CYCLE

需要验证生成器能正确处理：
- CONTAINS 内部函数的转换与外部链接声明
- `.not.` 逻辑非运算与函数调用的组合表达式
- CYCLE 到 `continue` 的转换
- 函数调用实参的临时变量生成

## 修改方案

无需修改。该案例的逻辑已由现有的生成器代码支持：
- CONTAINS 子程序会被正确提取为独立 `extern "C"` 函数
- `.not.` 条件语句中的函数调用通过临时变量 + `F2C_ABI_PROC` 宏处理
- CYCLE 已在 `step6_generate.py` 中映射为 C++ `continue`

生成的 C++ 代码摘要：

```cpp
// ABI-compatible entry: is_a_hard_edge_
extern "C" f2c_logical is_a_hard_edge_(void* _p_n1, void* _p_n2, void* _p_m1) {
    f2c_integer& n1 = *static_cast<f2c_integer*>(_p_n1);
    f2c_integer& n2 = *static_cast<f2c_integer*>(_p_n2);
    f2c_integer& m1 = *static_cast<f2c_integer*>(_p_m1);
    f2c_logical _result_val = {};
    _result_val = f2c_logical(0);
    return _result_val;
}
```

调用处：
```cpp
if (!(F2C_ABI_PROC(is_a_hard_edge)(&_f2c_tmp_0, &_f2c_tmp_1, &_f2c_tmp_2))) {
    ...
}
```

## 变更文件

无代码变更。

## 测试结果

```
python3 run.py --int8 --real8 --clean contains_sub_in_if_loc

Phase 1: Convert Fortran → C++ (1 tests) ... ✓
Phase 3: Build C++ executables (1 tests) ... ✓
Phase 4: Run & compare (1 tests) ...
    [1/1] PASS contains_sub_in_if_loc
```
