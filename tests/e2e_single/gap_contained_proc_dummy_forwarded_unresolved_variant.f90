! gap_contained_proc_dummy_forwarded_unresolved_variant.f90
!   判别变体：与基础案例同一机制，但宿主是【顶层外部 SUBROUTINE】（不是
!   MODULE、也不是 PROGRAM），且把两支【分给两个不同的 CONTAINS 子程序】：
!     * pass_cb — 被当作实参传给带过程哑元的过程 ⇒ 值必须是该闭包【对象自身】
!       的代码地址（`f2c::proc_address(...)`），因此该 lambda 必须【空捕获】；
!     * host_ref — 引用【宿主的过程哑元】⇒ 必须解析成宿主参数槽 `_p_cb`
!       （槽拼写），并且它只被调用，保持 `[&]` 捕获。
!
!   为什么必须两个子程序分开：一个既捕获宿主（要 `[&]`）又被当作代码地址传出
!   （要 `[]`）的内部过程在 C++ 里无解 —— 它需要静态链，而 ABI 的 `void*`
!   没地方带（gfortran 对这种形态会生成 trampoline 并要求可执行栈）。把两者
!   混在同一个子程序上是【另一个】问题，不能拿来当本条的判据。
!
!   判别轴（为什么需要这个变体）：
!     显而易见的代理修法有两条，本变体各挡一条：
!       ①「所有 CONTAINS 子程序一律空捕获」——host_ref 引用 `_p_cb` 会编译失败；
!       ②「所有 CONTAINS 子程序一律 `[&]`」——pass_cb 无法转成代码地址，编译失败；
!       ③「按宿主是不是 MODULE / PROGRAM 特判」——本变体的宿主是外部 SUBROUTINE，
!          两条支路都会退回旧的 `&pass_cb_`（未声明的过程符号）。
!
! 语义权威：F2018 15.5.2.4（实参↔哑元逐个关联）+ 19.5.4（宿主关联）。
!   宿主不是 MODULE 时，其 CONTAINS 子程序是【内部过程】，在本转译器里降为
!   闭包；它的代码地址就是闭包对象自身，而 C++ 只对【不捕获任何东西】的闭包
!   提供到函数指针的转换（实测：空捕获与非空捕获列表皆然）。
!
! Fortran: 通过（gfortran i4 / i8 / r8 编译 + 运行 exit 0，stdout 有 PASS 自检）
! alforce: 修复前失败（CPP_BUILD_FAIL: 'pass_cb_' / 'cb_' 未声明）

subroutine gap_cpdfu_v_outer(cb, n)
  implicit none

  interface
     subroutine iface(p)
       integer, intent(in) :: p
     end subroutine iface
  end interface

  procedure(iface) :: cb
  integer, intent(out) :: n

  n = 0
  ! 支路 1：把 CONTAINS 子程序名当作实参传给带过程哑元的过程。
  call gap_cpdfu_v_consume(pass_cb)
  ! 支路 2：CONTAINS 子程序引用【宿主的过程哑元】。
  call host_ref(6)
  n = 1

contains

  ! 只被【传出】：不引用宿主的任何东西，因此可以空捕获。
  subroutine pass_cb(p)
    integer, intent(in) :: p
    if (p == 5) then
       print '(A)', 'PASS: passed contained procedure'
    else
       print '(A,I0)', 'FAIL: ', p
    end if
  end subroutine pass_cb

  ! 只被【调用】：引用宿主哑元 cb（宿主参数槽 `_p_cb`），保持捕获。
  subroutine host_ref(p)
    integer, intent(in) :: p
    call cb(p)
  end subroutine host_ref

end subroutine gap_cpdfu_v_outer


! 带过程哑元的普通过程 —— pass_cb 作为实参传到这里。
subroutine gap_cpdfu_v_consume(f)
  implicit none
  interface
     subroutine f(p)
       integer, intent(in) :: p
     end subroutine f
  end interface
  call f(5)
end subroutine gap_cpdfu_v_consume


subroutine gap_cpdfu_v_host_cb(p)
  implicit none
  integer, intent(in) :: p
  if (p == 6) then
     print '(A)', 'PASS: host dummy reached from an internal procedure'
  else
     print '(A,I0)', 'FAIL: ', p
  end if
end subroutine gap_cpdfu_v_host_cb


program gap_cpdfu_v_prog
  implicit none
  integer :: n
  external :: gap_cpdfu_v_outer, gap_cpdfu_v_consume, gap_cpdfu_v_host_cb

  call gap_cpdfu_v_outer(gap_cpdfu_v_host_cb, n)
  if (n == 1) then
     print '(A)', 'PASS: variant completed'
  else
     print '(A)', 'FAIL: variant did not complete'
  end if
end program gap_cpdfu_v_prog
