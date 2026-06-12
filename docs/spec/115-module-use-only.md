# module_use_only: USE with ONLY clause module import

## 问题描述

测试用例 `test/module_use_only.f90` 在旧版本中为 C++ 编译失败（`C++编译失败`），当前已可正常通过全部 5 个 Phase。

该测试用例验证带 `ONLY` 子句的 `USE` 语句：从模块中选择性导入部分符号（变量和子程序）。

## Fortran 源代码

```fortran
module my_lib
  implicit none
  integer, parameter :: a = 1, b = 2, c = 3
  real, parameter :: x = 1.0, y = 2.0, z = 3.0
contains
  subroutine show_all()
    write(6, '(3i2)') a, b, c
  end subroutine show_all
end module my_lib

program test_use_only
  use my_lib, only: a, c, show_all
  write(6, '(2i2)') a, c
  call show_all()
end program test_use_only
```

## 原因分析

该测试在早期版本中可能因模块处理不完整导致 C++ 编译失败。当前代码生成系统对 `USE ... ONLY:` 语法的支持已完善：
- 模块内变量被正确地生成为 `static` 全局变量
- 模块内子程序被正确生成可调用函数
- `ONLY` 子句的过滤语义由 Fortran 编译器在编译阶段保证，转换管道不做额外过滤（仅将模块所有符号按需暴露）

## 生成 C++ 代码效果

```cpp
static f2c_integer a = 1;
static f2c_integer b = 2;
static f2c_integer c = 3;
static f2c_real x = 1.0;
static f2c_real y = 2.0;
static f2c_real z = 3.0;

void SHOW_ALL() {
    f2c::write(6, "(3i2)"), a, b, c;
}

int main(int argc, char** argv) {
    f2c::write(6, "(2i2)"), a, c;
    SHOW_ALL();
    return 0;
}
```

输出:
```
 1 2
 1 2 3
```

## 影响范围

- 仅影响 `module_use_only` 这一个测试用例
- 不涉及 parser / codegen 修改，仅为 PROGRESS.md 状态更新

## 状态

- ✅ `module_use_only` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
