! gap_derived_char_len_use_param — LINK4.f90 analogue: the native Fortran
! reader checks the derived-type member against 'LANCZOS' and reports the
! observed value.  Under the layout bug the member reads back 'LMDY...'
! instead of 'LANCZOS' → the two executables print different lines → DIFF.
program driver
  use gap_eig_params_mod, only: eig_params
  implicit none
  call set_eig_params()
  write(6, '(a,a,a)') 'METHOD=[', trim(eig_params(1)%method), ']'
  if (eig_params(1)%method == 'LANCZOS') then
     write(6, '(a)') 'PASS: method is LANCZOS'
  else
     write(6, '(a)') 'FAIL: method mismatch'
  endif
end program driver
