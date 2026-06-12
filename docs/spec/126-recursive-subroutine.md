# Fix: Recursive subroutine code generation

## 问题

`test/recursive_subroutine.f` 包含一个 `recursive subroutine`，Fortran `recursive` 关键字允许子程序递归调用自身。
生成的 C++ 代码需要正确处理递归调用——即函数在定义体内调用自身。

## 分析

现有代码生成器已经正确处理了递归子程序：

1. **Parser** 正确解析 `recursive subroutine sub(i)`，将 `sub` 识别为子程序名
2. **Codegen** 将子程序生成为普通 C++ 函数 `void SUB(void* _p_i)`，递归调用 `SUB(&_f2c_arg_1)` 在函数体内自然合法（C++ 函数自身调用自身总是允许的）
3. **递归参数传递**：递归调用使用临时变量 `f2c_integer _f2c_arg_1 = (i - 1)` 并通过 `&` 传地址，与普通调用一致

## 生成的 C++ 代码

```fortran
! Fortran 源码
recursive subroutine sub(i)
  write(6,*) i
  if (i .ne. 0) then
    call sub(i-1)
  endif
end
```

```cpp
// 生成的 C++ 代码
void SUB(void* _p_i) {
    f2c_integer& i = *static_cast<f2c_integer*>(_p_i);
    f2c::write(6), i;
    if (f2c_logical(i != 0)) {
        {
            f2c_integer _f2c_arg_1 = (i - 1);
            SUB(&_f2c_arg_1);
        }
    }
}
```

## 关键点

- `recursive` 关键字对代码生成无影响——C++ 函数天然支持递归
- `void*` 参数策略在递归调用中同样适用：每次调用创建临时变量，传其地址
- 不需要特殊的 runtime 辅助类或额外处理

## 文件变更

无代码变更——功能已经正确实现。

## 影响

- New PASS: `recursive_subroutine`
