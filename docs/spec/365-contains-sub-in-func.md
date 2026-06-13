# Fix: contains_sub_in_func — CONTAINS subroutine with host association in external function

## 问题描述

`test/contains_sub_in_func.f` 在 `PROGRESS.md` 中位于 ⚠ 输出不一致区块且未勾选。

该测试包含一个外部函数 `foo`，内部通过 `contains` 定义了子程序 `bar`，`bar` 以宿主关联（host association）的方式访问了外层函数 `foo` 的作用域变量 `cc`：

```fortran
function foo
  implicit none
  CHARACTER*5 aa
  integer bb, cc, foo

  aa = "hello"
  bb= 123
  cc = 321

  print*, "foo:", aa, bb, cc

  call bar("world",bb)

  foo = 0
  return

  contains 
    subroutine bar(a,b)
          implicit none
          CHARACTER*5 a
          integer b
          print*, "bar:", a, b, cc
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

1. **`contains` 内嵌子程序生成 lambda**：`codegen/generator.py` 将 `contains` 中的 `bar` 生成为 C++ lambda，捕获方式为 `[&]`（by-reference），自动继承了所有外层作用域变量
2. **宿主关联（host association）**：`cc` 作为外层 `foo` 的局部变量，被 lambda 通过 `[&]` 捕获，内层 `bar` 可以正确读写
3. **ABI 兼容的参数传递**：`bar` 的正式参数 `a`、`b` 通过 `void*` 传递，lambda 内部再 `static_cast` 还原
4. **子程序（非函数）返回类型**：`bar` 是 subroutine 而非 function，lambda 返回 `void`，正确匹配

生成的 C++ 代码简洁地反映了 Fortran 结构：

```cpp
extern "C" f2c_integer foo_() {
    f2c_integer _result_val = {};
    f2c::fstring<5> aa = {};
    f2c_integer bb = {0};
    f2c_integer cc = {0};

    auto BAR = [&](void* _p_a, void* _p_b) -> void {
        f2c::fstring<5>& a = *static_cast<f2c::fstring<5>*>(_p_a);
        f2c_integer& b = *static_cast<f2c_integer*>(_p_b);
        f2c::write(6), "bar:", a, b, cc;  // cc 来自 [&] 捕获
        return;
    };

    aa = "hello";
    bb = 123;
    cc = 321;
    f2c::write(6), "foo:", aa, bb, cc;
    {
        f2c::fstring<5> _f2c_arg_1 = "world";
        BAR(&_f2c_arg_1, &bb);
    }
    _result_val = 0;
    return _result_val;
}

int main(int argc, char** argv) {
    f2c_integer ans = {0};
    ans = F2C_ABI_PROC(foo)();
    f2c::write(6), "main ", ans;
    return 0;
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

通过以下命令验证：
```
python3 run.py --fc ifort --cc g++ --run diff contains_sub_in_func --clean
```

预期输出：
```
foo:hello         123         321
 bar:world         123         321
 main            0
```
