! gap_fmt_percent_in_literal — FORMAT string literals containing the '%'
! character are copied verbatim into the printf format by
! fortran_format_to_printf() (src/runtime/write.h, string-literal branch
! does `result += *p` for every char including '%').  The runtime format
! parser (write_builder::parse, '%' branch) then treats '%' as the start
! of a printf conversion: 'Modes % of total mass*:' becomes '% o' → %o
! (octal, space flag), which consumes a data argument as an integer and
! scrambles the whole record.
!
! Source: MYSTRAN LK9/L91/WRITE_MEFFMASS.f90, format 9118
! ('Modes % of total mass*:',6(A14)) — benchmark EB-ALL-ELEM-TEST-GIV
! prints 'Modes          0.01%f total mass*:' instead of
! 'Modes % of total mass*:         0.01%'.
!
! Fortran:   PASS (prints literal '%' characters, self-check PASS)
! alforce:   FAIL (generated C++ scrambles '%' as a printf spec / DIFF)
program gap_fmt_percent_in_literal
  write(*,9118) '0.01%','0.07%','55.96%','0.00%','0.00%','0.00%'
  write(*,*) 'PASS'
  stop
9118 format(8x,'Modes % of total mass*:',6(a14))
end program
