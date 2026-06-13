# fix: compexOP — 复数值表达式赋给实变量时需取实部

## 问题描述

`test/compexOP.f` 的 Fortran 代码：

```fortran
subroutine tqlxc(n,d)
    real*8 p1
    integer n
    complex*16 d,done
    dimension d(n)
    p1=done/abs(d(1))
    write(*,*),p1
    end
```

生成的 C++ 代码：

```cpp
p1 = (done / f2c::abs(d[(1 - 1)]));
```

`done` 是 `f2c_dcomplex`（complex*16），`f2c::abs(d[0])` 返回 `f2c_r8`（real*8 模长），
`f2c_dcomplex / f2c_r8` → `f2c_dcomplex`，赋值给 `f2c_r8` 类型 `p1` 时，
C++ 没有隐式类型转换（Fortran 自动取实部），编译报错：

```
error: cannot convert 'f2c_dcomplex' to 'f2c_r8' {aka 'double'} in assignment
```

## 修改方案

`deepf2c/codegen/generator.py` 中已有 `7821-7845` 行的逻辑：
复数值表达式赋值给实变量时自动添加 `.r`（取实部）。

但条件中的字符串检查 `'f2c::abs(' not in val_str` 过于宽泛：
当 `abs()` 嵌套在更大的表达式中时（如 `done / abs(d(1))`），
整体结果仍然是复数，但字符串检查阻止了 `.r` 的添加。

将字符串检查改为 AST 级别的检查：仅当顶层表达式本身就是
`abs()`/`real()`/`dble()`/`dreal()`/`aimag()`/`dimag()`
这些返回实数的函数调用时，才跳过 `.r` 的添加。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | 将 `'f2c::abs(' not in val_str` 等字符串检查改为 AST 级别 `_top_is_safe_call` 检查 |
| `PROGRESS.md` | `compexOP` 从 `[ ]` 改为 `[x]`，统计更新 |

## 测试结果

```
$ python3 run.py --fc ifort --run diff --int8 --real8 --clean compexOP
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS compexOP
```

确认 PASS。
