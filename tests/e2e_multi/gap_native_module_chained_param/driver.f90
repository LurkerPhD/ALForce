! gap_native_module_chained_param — native Fortran entry point.  Checks the
! values the converted unit reports, and (independently of deepf2c) that the
! two chained constants are DISTINCT — 42 and 21 — so a derivation that
! collapsed both to the same default cannot pass by luck.
program driver
  use gap_chain_mod, only: total, half
  implicit none
  integer :: k_total, k_half

  call show_params(k_total, k_half)
  write(6, '(a,i0)') 'TOTAL=', k_total
  write(6, '(a,i0)') 'HALF=', k_half
  write(6, '(a,i0)') 'REF_TOTAL=', total
  write(6, '(a,i0)') 'REF_HALF=', half
  if (k_total == total .and. k_half == half .and. total /= half) then
    write(6, '(a)') 'SELF-CHECK PASS'
  else
    write(6, '(a)') 'SELF-CHECK FAIL'
  end if
end program driver
