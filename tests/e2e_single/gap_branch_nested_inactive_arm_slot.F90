program branch_nested_inactive_arm_slot
  integer :: value
#if OUTER
#if OUTER
  value = 11
#else
  value = -100
#endif
#else
  value = 33
#endif
  write(*, '(I0)') value
end program branch_nested_inactive_arm_slot
