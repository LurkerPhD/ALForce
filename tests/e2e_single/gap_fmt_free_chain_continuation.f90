      PROGRAM GAP_FMT_FREE_CHAIN_CONT
! Free-format FORMAT statement whose continuation line is BOTH a
! continuation (leading &) and itself continued (trailing &).
! Mirrors LK4/EIG_SUMMARY.f90 FORMAT 94202 chain continuation:
!   FORMAT(3X,'...GENERALIZED&
!   &        ',/,3X,'...STIFFNESS'&
!             ,/)
! Fortran semantics: the leading & of the continuation line is a
! continuation marker, NOT part of the character literal, so the
! header prints '...GENERALIZED' followed by blanks.
! alforce lexer (_tokenize_free_format) uses if/elif: when a line has
! BOTH a leading and a trailing &, the leading & is kept in the
! string, so the generated C++ prints '...GENERALIZED&' (DIFF).
      WRITE(*,100)
  100 FORMAT(3X,' MODE  EXTRACTION      EIGENVALUE           RADIANS              CYCLES            GENERALIZED         GENERALIZED&
&        ',/,3X,'NUMBER   ORDER                                                                        MASS              STIFFNESS'&
          ,/)
      WRITE(*,*) 'GAP_CHAIN_CONT_OK'
      END PROGRAM
