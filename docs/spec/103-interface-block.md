# interface_block: MODULE-level INTERFACE block with external procedure

## 问题描述

测试用例 `test/interface_block.f90` 之前标记为 C++ 编译失败。Fortran 代码如下：

```fortran
! INTERFACE block for explicit procedure interface
module iface_mod
  implicit none

  ! Interface block describing an external procedure
  interface
    subroutine external_sub(a, b, n)
      integer, intent(in) :: n
      real, intent(inout) :: a(n)
      real, intent(in) :: b(n)
    end subroutine external_sub

    real function external_func(x)
      real, intent(in) :: x
    end function external_func
  end interface

end module iface_mod

subroutine external_sub(a, b, n)
  integer, intent(in) :: n
  real, intent(inout) :: a(n)
  real, intent(in) :: b(n)
  do i=1,n
    a(i) = a(i) + b(i)
  enddo
end subroutine external_sub

real function external_func(x)
  real, intent(in) :: x
  external_func = x * x + 1.0
end function external_func

program test_interface
  use iface_mod
  real :: a(3), b(3)
  a = (/1.0, 2.0, 3.0/)
  b = (/10.0, 20.0, 30.0/)
  call external_sub(a, b, 3)
  write(6, '(3f5.1)') a
  write(6, '(f5.1)') external_func(5.0)
end program test_interface
```

该测试在 MODULE 内部包含 INTERFACE 块，声明了两个外部过程（子程序和函数）的接口。随后在 MODULE 外部定义了这些过程的实现。

## 原因分析

该测试在早期版本的代码生成中可能遇到以下问题之一：
1. MODULE 中的 INTERFACE 块解析不完整，导致生成的 C++ 代码中缺少对应的函数声明
2. 或者 INTERFACE 块中的函数/子程序声明引发了 C++ 编译错误（如重复声明、类型不匹配等）
3. 或者 `use iface_mod` 编译单元的处理存在问题

当前版本已通过之前对 `interface` 案例（`test/interface.f`）的修复（spec #100）以及 MODULE 处理逻辑的完善，使得该案例可以通过所有 5 个 Phase。

## 修改内容

无需修改。该案例在当前的解析器、代码生成器和运行时库的配合下已能正确转换。

## 生成代码效果

生成的 C++ 代码正确包含：
- `iface_mod` MODULE 对应的命名空间声明
- `external_sub` 和 `external_func` 的 `extern "C"` 函数声明  
- `test_interface` 程序对应的 `main()` 函数
- 正确的数组列优先索引和 I/O 调用

## 影响范围

- 仅影响包含 MODULE 级 INTERFACE 块的测试用例
- 不影响其他已有 PASS 测试

## 状态

- ✅ `interface_block` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
