! CODEGEN_CHECK
! 反向红线: 修「CHARACTER 不许发 switch」不许变成「一律改成 if 链」。
! INTEGER 的 SELECT 有 switch 等价物, 就该保留它。
!
! (并列的两条可运行用例已迁 e2e: character_select_is_not_a_switch.f90 与
!  two_if_chain_selects_keep_distinct_temporaries.f90。)
! CHECK: HAS switch
program p
  implicit none
  integer :: k
  k = 2
  select case (k)
  case (1)
     print *, 'one'
  case (2)
     print *, 'two'
  end select
end program p
