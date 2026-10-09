! gap_preproc_inactive_branch_unit_directives.F90
!
! 守卫 (regression guard) for the fix of gap_preproc_inactive_branch_procedure,
! at the shape the ORIGINAL gap does not exercise: a **top-level** program unit
! inside a non-active `#ifdef` branch, followed by a live one.
!
! 非活动分支里的单元不属于本次构建, 于是不进入 HIR、不被发射 —— 与
! dead-branch COMMON 不参与布局同一条规则。但该单元体里带着的 cpp 指令是
! **结构**而不是代码: 它们维持生成文件 `#ifdef`/`#endif` 流的配平, C++
! 编译器需要它们, 哪怕单元本身已经不存在。
!
! 判别轴 = 死单元携带的 `#ifdef` 是否与随后的 `#endif` 一起落到活动单元上。
! 只按"死单元不进 HIR"丢弃、却不搬运其指令的修法, 会让活动单元只剩下孤立的
! `#endif` —— 生成的 .cpp **编译不过** (`error: '#endif' without '#if'`),
! 而这在门引入之前是能编过的:
!
!     void F2C_ABI_PROC(live_one)() {
!     #endif              <- 孤立, 没有配对的 #ifdef
!         ...
!
! 因此本算例的判据是两半: 生成代码能编过, 且印出的值与 gfortran 相同。
!
! Fortran:   通过 (gfortran 只编活的那一支, 输出 "...: ok", exit 0)
! alforce:   通过 (死单元被丢弃, 其 #ifdef 与活的 #endif 一起落到活动单元)

#ifdef GAP_UNUSED_MACRO
subroutine dead_two()
  write(*, '(A)') 'dead_two should not run'
end subroutine dead_two
#endif

program gap_preproc_inactive_branch_unit_directives
  implicit none
  call live_one()
end program gap_preproc_inactive_branch_unit_directives

subroutine live_one()
  write(*, '(A)') 'gap_preproc_inactive_branch_unit_directives: ok'
end subroutine live_one
