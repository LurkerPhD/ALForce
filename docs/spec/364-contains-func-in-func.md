# Fix: contains_func_in_func — CONTAINS function with host association in external function

## 问题描述

`test/contains_func_in_func.f` 在 `PROGRESS.md` 中位于黑名单区块且未勾选。

该测试包含一个外部函数 `foo`，内部通过 `contains` 定义了函数 `bar`，`bar` 访问了外层函数 `foo` 的作用域变量 `cc`（宿主关联，host association）：

```fortran
function foo
  implicit none
  CHARACTER*5 aa
  integer bb, cc, foo
  real ans
  aa = "hello"
  bb= 123
  cc = 321
  print*, "foo:", aa, bb, cc
  ans =  bar("world",bb)
  print*, "foo:", ans
  foo = 0
  return

  contains 
  real function bar(a,b)
    implicit none
    CHARACTER*5 a
    integer b
    print*, "ba1:", a, b, cc      ! cc 来自外层 foo
    bar = 1
    return
  end
end

program main
  implicit none
  integer ans, foo
  ans = foo()
  print*, "main ", ans
end
```

## 修改方案

无需修改任何代码。现有 pipeline 已正确支持：

1. **`contains` 内嵌函数生成 lambda**：`codegen/generator.py` 将 `contains` 中的 `bar` 生成为 C++ lambda，捕获方式为 `[&]`（by-reference），自动继承了所有外层作用域变量
2. **宿主关联（host association）**：`cc` 作为外层 `foo` 的局部变量，被 lambda 通过 `[&]` 捕获，内层 `bar` 可以正确读写
3. **ABI 兼容的参数传递**：`bar` 的正式参数 `a`、`b` 通过 `void*` 传递，lambda 内部再 `static_cast` 还原

生成的 C++ 代码简洁地反映了 Fortran 结构：

```cpp
extern "C" f2c_integer foo_() {
    f2c::fstring<5> aa = {};
    f2c_integer bb = {0};
    f2c_integer cc = {0};
    f2c_real ans = {0};

    auto BAR = [&](void* _p_a, void* _p_b) -> f2c_real {
        f2c::fstring<5>& a = *static_cast<f2c::fstring<5>*>(_p_a);
        f2c_integer& b = *static_cast<f2c_integer*>(_p_b);
        f2c::write(6), "ba1:", a, b, cc;  // cc 来自 [&] 捕获
        return 1;
    };

    aa = "hello";
    bb = 123;
    cc = 321;
    f2c::write(6), "foo:", aa, bb, cc;

    f2c::fstring<7> _f2c_tmp_0 = "world";
    f2c_integer _f2c_tmp_1 = bb;
    ans = BAR(&_f2c_tmp_0, &_f2c_tmp_1);
    // ...
}
```

## 编译器说明

- **ifort（参考编译器）**：正常编译运行，输出正确
- **gfortran**：该测试使用固定格式（`.f`）且外部函数 `function foo` 中包含 `contains`，gfortran 要求在 `program`/`subroutine`/`function` 内才能使用 `contains`，外部函数 `function foo` 默认被视为 `statement function` 而不是 `external function` 定义，因此 gfortran 编译失败
  - 这是 gfortran 的编译器限制，不是转换程序的问题
  - 该项目以 ifort 为参考编译器，gfortran 作为次要验证

## 变更文件

无需修改代码。该案例已由现有 pipeline 正确支持。

## 验证

**ifort**: ✅ PASS

预期输出：
```
foo:hello                   123                   321
 ba1:world                   123                   321
 foo:   1.00000000000000     
 main                      0
```
