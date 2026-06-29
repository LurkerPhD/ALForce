# fix: array_declaration_3 — Assumed-Size 二维数组虚参改用 f2c::arr view，替代 raw pointer

## 问题描述

`test/array_declaration_3.f` 中函数 `func1` 使用 assumed-size 数组 `integer a(2, *)` 作为虚参。
此前生成的 C++ 代码将参数 `a` 退化为 `f2c_integer*` 裸指针（因 `_arr_view_param_decl` 对多维 assumed-size 数组返回 None），
数组访问使用 `operator[]` 和手工 flat index 计算：
```cpp
f2c_integer* a = static_cast<f2c_integer*>(_p_a);
a[(i - 1) + (j - 1) * (2)] = ...;
```

这样生成的代码与 Fortran 原始写法差异较大，可读性差。

## 修改方案

在 `_arr_view_param_decl` 中，移除对多维 assumed-size 数组的全面退避限制。允许在第一维有已知常量尺寸的前提下，
生成 `f2c::arr<T, N>` 的 non-owning view 包裹：
```cpp
f2c::arr<f2c_integer, 2> a(static_cast<f2c_integer*>(_p_a), std::array<int, 2>{2, 0});
a(1, 1) = (-87);
```

**关键规则**：仅当第一维有已知常量尺寸（`dim_strs[0] != "0"`）时才生成 view，否则退避裸指针。
这是因为 `f2c::arr::operator()(i, j)` 的列主序公式 `_ptr[(j - 1) * _dims[0] + (i - 1)]` 需要 `_dims[0]`
作为列跨度。如果第一维也是 assumed (`:`, `*`)，`_dims[0] = 0` 会导致跨度归零、访问越界。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `src/codegen/generator.py` | `_arr_view_param_decl`: 移除多维 assumed-size 全面退避，改为仅在第一维 assumed 时退避 |

## 测试结果

```
$ pypy3 run.py --int8 array_declaration_3
  ...
  Test: 1 PASS 0 FAIL 0 DIFF

$ pypy3 run.py --int8
  724/724 tests passed, 0 FAIL, 0 DIFF

$ pypy3 run.py
  724/724 tests passed, 0 FAIL, 0 DIFF
```
