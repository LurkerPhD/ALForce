! gap_contained_proc_address_drops_capture_variant.f90
!   判别性变体:同族形态中,【两个宿主各有一个同名内部过程 + 同名宿主局部】,
!   以及【同一次调用里交出两个不同内部过程的地址(两个绑定同时存活)】。
!
! 为什么要这个变体(它专门让"显然的代理修法"失败):
!   * 代理 ①「把回调读到的宿主局部提升为文件作用域 static,于是 lambda 可以
!     不捕获」。本案例两个宿主的过程都叫 add_up、局部都叫 acc —— 文件作用域下
!     它们必然相撞(这正是 016-json-fortran/json_value_module.F90 有五个同名
!     `create` 子程序的形状:P15 审计 W1)。static 提升后 `outer` 与 `other` 会
!     写同一份 acc,总和不可能是 3 与 300。
!   * 代理 ②「只维护一个绑定槽(bound closure)」。本案例 `pair` 一次交出
!     add_a / add_b 两个地址,两个绑定必须同时存活;单槽实现里后一个绑定会
!     覆盖前一个,于是 cb1 会调用到 add_b,`total` 不可能是 11。
!
! 语义:交出内部过程代码地址时,该地址必须绑定到**那一个**闭包,并且同一个
!   宿主过程的两个不同内部过程在同一激活里各自持有自己的绑定(F2018 15.5.2.4
!   + 19.5.4)。
!
! Fortran:   通过(gfortran 编译 + 运行 exit 0,stdout 三个 PASS 自检)
! alforce:   修复前 —— CPP_BUILD_FAIL('acc' is not captured,同 gap_contained_proc_address_drops_capture)

module gap_cpadcv_mod
  implicit none

  abstract interface
     subroutine cb_iface(i)
       implicit none
       integer, intent(in) :: i
     end subroutine cb_iface
  end interface

contains

  subroutine apply(cb, n)
    procedure(cb_iface) :: cb
    integer, intent(in) :: n
    call cb(n)
  end subroutine apply

  ! 一次调用交出【两个】过程地址:两个绑定必须同时有效。
  subroutine apply2(cb1, cb2, n)
    procedure(cb_iface) :: cb1, cb2
    integer, intent(in) :: n
    call cb1(n)
    call cb2(n)
  end subroutine apply2

  ! 宿主 A:局部名 acc,内部过程名 add_up。
  subroutine outer(n, total)
    integer, intent(in) :: n
    integer, intent(out) :: total
    integer :: acc

    acc = 0
    call apply(add_up, n)
    total = acc

  contains

    subroutine add_up(i)
      integer, intent(in) :: i
      acc = acc + i
    end subroutine add_up

  end subroutine outer

  ! 宿主 B:同名局部 acc,同名内部过程 add_up(不同宿主、不同过程)。
  subroutine other(n, total)
    integer, intent(in) :: n
    integer, intent(out) :: total
    integer :: acc

    acc = 0
    call apply(add_up, n)
    total = acc

  contains

    subroutine add_up(i)
      integer, intent(in) :: i
      acc = acc + i * 100
    end subroutine add_up

  end subroutine other

  ! 同一激活里两个不同内部过程的地址同时被交出。
  subroutine pair(n, total)
    integer, intent(in) :: n
    integer, intent(out) :: total
    integer :: a, b

    a = 0
    b = 0
    call apply2(add_a, add_b, n)
    total = a + b

  contains

    subroutine add_a(i)
      integer, intent(in) :: i
      a = a + i
    end subroutine add_a

    subroutine add_b(i)
      integer, intent(in) :: i
      b = b + i * 10
    end subroutine add_b

  end subroutine pair

end module gap_cpadcv_mod

program gap_cpadcv_prog
  use gap_cpadcv_mod
  implicit none
  integer :: t1, t2, t3

  call outer(3, t1)
  call other(3, t2)
  call pair(1, t3)

  if (t1 == 3) then
     print '(A)', 'PASS: host A kept its own local'
  else
     print '(A,I0)', 'FAIL: A total=', t1
  end if
  if (t2 == 300) then
     print '(A)', 'PASS: same-named child in another host kept its own local'
  else
     print '(A,I0)', 'FAIL: B total=', t2
  end if
  if (t3 == 11) then
     print '(A)', 'PASS: two handed-out addresses stayed bound at once'
  else
     print '(A,I0)', 'FAIL: pair total=', t3
  end if
end program gap_cpadcv_prog
