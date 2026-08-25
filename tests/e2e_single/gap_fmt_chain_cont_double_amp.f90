      PROGRAM GAP_FMT_CHAIN_CONT_DOUBLE_AMP
! Free-format FORMAT whose continuation line has BOTH a leading &
! (string-continuation marker) and a trailing & (line-continuation
! marker).  Mirrors LK4/EIG_SUMMARY.f90 FORMAT 94202 with minimal text:
!   FORMAT('AB&
!   &  CD'&
!     ,/)
! Fortran semantics: the leading & of the middle line is a continuation
! marker, NOT part of the character literal, so 'AB' + '  CD' prints
! 'AB  CD'.  deepf2c lexer (_tokenize_free_format) uses if/elif -- when a
! line has BOTH ampersands only the trailing one is stripped, so the
! leading & lands inside the string and the generated C++ prints
! 'AB&  CD' (DIFF).
      WRITE(*,100)
  100 FORMAT('AB&
&  CD'&
   ,/)
      WRITE(*,*) 'GAP_CHAIN_CONT_DOUBLE_AMP_OK'
      END PROGRAM
