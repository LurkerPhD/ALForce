      PROGRAM GAP_FMT_CHAIN_CONT_DOUBLE_AMP_VARIANT
! Discriminating variant of gap_fmt_chain_cont_double_amp: a genuine
! '&' INSIDE the character literal (NOT a line marker) coexists with
! the chain continuation.  A symptom fix that strips every '&' from the
! continued string (e.g. post-processing the string literal value) would
! wrongly delete this one; the correct lexer fix strips ONLY the leading
! (resume) and trailing (continue) markers of each physical line:
!   FORMAT('AB&
!   &  CD&EF'&
!     ,/)
! Fortran semantics: 'AB' + '  CD&EF' (leading & of the middle line is a
! continuation marker) prints 'AB  CD&EF'.
      WRITE(*,100)
  100 FORMAT('AB&
&  CD&EF'&
   ,/)
      WRITE(*,*) 'GAP_CHAIN_CONT_DOUBLE_AMP_VARIANT_OK'
      END PROGRAM
