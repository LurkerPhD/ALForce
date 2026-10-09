! gap_rename_alias_kind_selector_host_variant.F90 — 判别变体
!
! 判别轴: KIND 选择子经【宿主关联】(host association, F2018 19.5.1.1) 解析 ——
!   内嵌 (CONTAINS) 子程序引用宿主单元的 PARAMETER, 这是编译器必须支持的名字
!   解析路径, 与 USE 重命名别名无关。
!
! 为什么需要这个变体: 别名解引用若用「先查本单元作用域、再查全局作用域」的
!   代理写法 (只 lookup_current + lookup_global), 就会丢掉
!   ScopedSymbolTable.lookup() 的中间一环 —— 宿主关联链。别名案例照样通过,
!   但宿主关联的 PARAMETER 选择子解析不出, 转换内建退化成
!   `static_cast<f2c_i4>(value, ik)` (C++ 逗号表达式: 结果 = ik, 且 ik 在子程序
!   里无存储) —— 宽度错 + 值错。权威写法 (gs.lookup, 与全流水线其余名字解析
!   同一条路) 发出 `static_cast<f2c_i8>(3000000000LL)`。
!
! 参考输出 (gfortran/ifort × i4/i8 一致): N=3000000000
!   ik = int64 ⇒ int(3000000000_8, ik) 结果是 8 字节整数, 打印 3000000000。
!   代理修法漏掉宿主关联 ⇒ 宽度/值都不对, 打印的不是 3000000000。
!
! Fortran: 通过 (stdout: N=3000000000)
! alforce: 通过 (修复后; 代理修法产出 static_cast<f2c_i4>(..., ik))

program gap_ras_host
  use, intrinsic :: iso_fortran_env, only: int64
  implicit none

  ! The host unit's PARAMETER: visible inside the CONTAINS child by host
  ! association and by nothing else.
  integer, parameter :: ik = int64

  call show()

contains

  subroutine show()
    integer(int64) :: y
    ! The selector's VALUE fixes the conversion's result type (16.9.100);
    ! 3e9 does not fit a 4-byte integer, so a lost host association changes
    ! both the width and the printed value.
    y = int(3000000000_8, ik)
    print '(A,I0)', 'N=', y
  end subroutine show

end program gap_ras_host
