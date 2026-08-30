      PROGRAM MAIN

! Fortran consumer of GAP_MOD (variant of gap_module_stub_char_len_inquiry).
! The variant adds a second length flavor that a proxy fix would break:
! a USE-imported INTEGER named constant used as a plain CHARACTER length
! (CHARACTER(len=NCHARS)) must keep `len=NCHARS` — wrapping it in LEN() is
! a gfortran compile error ("The argument to the LEN intrinsic must be a
! CHARACTER"), so a fix that unconditionally wraps every length_name in
! LEN() fails here even though it passes the base case.

      USE GAP_MOD, ONLY: TSET, TITL
      IMPLICIT NONE
      ALLOCATE(TSET(2,2))
      TSET = 'OK'
      ALLOCATE(TITL(2))
      TITL = 'ABCD'
      WRITE(*, '(A)') 'gap_module_stub_char_len_inquiry_variant_ok'
      WRITE(*, '(A)') TSET(1,1)
      WRITE(*, '(A)') TITL(1)
      DEALLOCATE(TSET)
      DEALLOCATE(TITL)
      END PROGRAM MAIN
