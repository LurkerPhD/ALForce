# fix: transfer_with_literal — TRANSFER intrinsic with literal mold already supported

## 问题描述

`test/transfer_with_literal.f` tests the `TRANSFER` intrinsic function with an array source and a scalar character literal as the mold argument:

```fortran
PROGRAM main
  character*30 b, a(4)
  character*4 c
  a(1) = "abcdefg"
  a(2) = "2"
  a(3) = "3"
  a(4) = "4"
  c="1234"
  b = transfer(a, c)
  print *, b
  print *,a
END
```

The generated C++ code needs to correctly call `f2c::transfer` so that the output matches ifort.

## 修改方案

No code changes needed. The existing `f2c::transfer` template in `deepf2c/runtime/common.h` already handles this case correctly:

```cpp
template<typename T, size_t N>
inline fstring<N> transfer(const T& src, const fstring<N>& /*mold*/) {
    fstring<N> result;
    size_t copy_n = sizeof(T) < N ? sizeof(T) : N;
    std::memcpy(&result[0], &src, copy_n);
    return result;
}
```

The pipeline already maps `TRANSFER` → `f2c::transfer` in `ast_nodes.py`.

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| (none) | No changes needed |

## 测试结果

```
$ python3 run.py transfer_with_literal --int8 --real8 --clean --fc ifort
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS transfer_with_literal
```

PASS confirmed.
