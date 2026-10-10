program gap_reexp_var_main
  use gap_reexp_var_m3
  implicit none
  ! Read and write both go through the mangled reference; the write makes
  ! the storage identity unavoidable (a read could be folded).
  print '(A,I0)', 'x=', x
  x = 7
  print '(A,I0)', 'x=', x
end program gap_reexp_var_main
