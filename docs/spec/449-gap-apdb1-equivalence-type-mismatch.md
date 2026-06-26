# 修复 EQUIVALENCE 链中指针基变量的类型转换

## 问题描述

`gap_apdb1` 测试（BUILD 失败）有三层 EQUIVALENCE：

```
INTEGER  CORE
DIMENSION IZ(1), Z(1)
COMMON /ZZZZZZ/ CORE(1)
EQUIVALENCE (Z(1), CORE(1))    ! Z 为 REAL（隐式类型），CORE 为 INTEGER
EQUIVALENCE (IZ(1), Z(1))      ! IZ 为 INTEGER，Z 为 REAL
```

生成的 C++ 代码中：
- `z` 声明为 `f2c_real*`（指向 COMMON 缓冲区）
- `iz` 尝试直接赋值 `f2c_integer* iz = z;` → 类型不匹配编译错误

## 根因

`src/codegen/generator.py` 的 `_emit_equivalence_refs` 中，本地数组 EQUIVALENCE 别名（`alias_dims and base_dims` 分支）的类型兼容性检查仅处理了 `arr<` 和 `arr_view<` 类型的基变量，但未处理基变量为指针类型（`*` 后缀）的情况。当基变量本身是 EQUIVALENCE 别名且类型为指针时，别名之间如果类型不同也需要 `reinterpret_cast`。

## 修改

文件：`src/codegen/generator.py`（`_emit_equivalence_refs` 方法）

在类型兼容性检查中增加对指针基变量的处理：
- 如果 `_base_type` 以 `*` 结尾，提取元素类型并与 `c_type` 比较
- 类型不匹配时设置 `_needs_cast = True`

## 测试

- `pypy3 run.py gap_apdb1 --int8` → PASS
- `pypy3 run.py --int8` 全量回归：707 PASS，1 DIFF（`format_nested`，预存），0 FAIL
- `pypy3 run.py`（i4）全量回归：707 PASS，1 DIFF（`format_nested`，预存），0 FAIL
