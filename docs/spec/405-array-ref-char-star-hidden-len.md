# fix: string_sub_array_passing — 数组元素传递CHARACTER*(*)形参时缺少隐式长度参数

## 问题描述

**Fortran 源码** (`test/string_sub_array_passing.f`):

```fortran
      subroutine sub1(strs1)
      character*(*) strs1(*)
      do i=1,2
        write(6, '(a)') strs1(i)
      enddo
      end

      subroutine sub2(strs1)
      character*(*) strs1(*)
      do i=1,2
        strs1(i) = 'AbCd'
      enddo
      end

      program prog
      character strs2*4(2, 3)
      strs2(1,1) = 'A012'
      ...
      do j=1,3
        call sub1(strs2(1,j))
      enddo
      do j=1,3
        call sub2(strs2(1,j))
      enddo
      ...
      end
```

**问题**: 当 `call sub1(strs2(1,j))` 将字符数组元素作为参数传递给期待 `CHARACTER*(*)` 的子程序时，生成的 C++ 代码缺少隐式长度参数。

**生成的错误代码**:
```cpp
F2C_ABI_PROC(sub1)(&strs2[(1 - 1) + (j - 1) * (2)]);  // 缺少隐式长度参数
```

**正确形式**:
```cpp
F2C_ABI_PROC(sub1)(&strs2[(1 - 1) + (j - 1) * (2)], 4);  // 应同时传递元素容量
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_emit_call` 方法中，当 `ArrayRef` 类型参数（或伪装成 `FunctionCall` 的数组引用）传递给期待 `CHARACTER*(*)` 的形参时，追加隐式长度参数 `.capacity()`。

### 修改逻辑

1. **`ArrayRef` 分支** (line 8361): 检查 `a_idx in char_star_param_indices`，若是则追加 `({expr_str}).capacity()`
2. **`FunctionCall`-as-array 分支** (line 8368-8372): 同理追加

`f2c::fstring<N>::capacity()` 返回编译期常量 `N`，即 Fortran 侧 `CHARACTER*N` 的长度。

### 代码变更

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | `_emit_call` 中 `ArrayRef` 和 `FunctionCall`-as-array 分支添加隐式长度传递 |

## 测试结果

```
$ python3 run.py --run diff --int8 --real8 --clean string_sub_array_passing

Phase 4: Run & compare (1 tests)
    [1/1] PASS string_sub_array_passing
```

存量用例回归测试均通过 (character_1_array_passing, passing_strings, add_strings 等)。
