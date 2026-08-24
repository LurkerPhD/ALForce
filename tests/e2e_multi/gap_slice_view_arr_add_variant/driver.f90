! gap_slice_view_arr_add_variant — native driver.  Allocates the module
! arrays, calls the converted subroutine and prints self-checking output.
!
! Expected values (ke starts at 0, krot = 2, v1 = 3):
!   stmt1: ke_s = krot_s - ke_s  → ke = 2 - 0 = 2   (arr on operator LEFT)
!   stmt2: ke_s = ke_s   + krot_s → ke = 2 + 2 = 4
!   stmt3: ke_s = ke_s   * krot_s → ke = 4 * 2 = 8
!   stmt4: ke_s = ke_s   / krot_s → ke = 8 / 2 = 4
!   stmt5: kv_s = kv_s   + v1_s   → kv = 0 + 3 = 3
program gap_var_driver
  use gap_slice_var_mod, only: ke, kv
  implicit none
  allocate(ke(6,6))
  allocate(kv(6))
  ke = 0.0
  kv = 0.0
  call add_k(1)
  write(6, '(3f6.1)') ke(1,1), ke(3,3), ke(6,6)
  write(6, '(2f6.1)') kv(1), kv(6)
end program gap_var_driver
