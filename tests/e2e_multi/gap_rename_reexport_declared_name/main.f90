program gap_reexp_main
  use gap_reexp_m2
  implicit none
  ! Read and write both go through the mangled reference; the write makes
  ! the storage identity unavoidable (a read could be folded).
  print '(A,I0)', 'w=', w
  w = 7
  print '(A,I0)', 'w=', w
end program gap_reexp_main
