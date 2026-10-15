! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg -- cluster char-string-runtime
!   Constructed minimal reproduction (not a verbatim dg file): the cluster's
!   fix built this case to isolate the mechanism.  Recorded in
!   docs/reference/dg-red-landed.tsv as this cluster's landed representative.
! Red (before the fix): CPP_BUILD_FAIL -- a CHARACTER unit written with the
!   keyword spelling emitted f2c::write(u, "(I6)"), for which no
!   CHARACTER-unit overload exists; the internal-file path (f2c::sprintf)
!   was selected only for the positional spelling WRITE(u,fmt).
! Green (after the fix): f2c::sprintf(u, "(I6)") is emitted for the
!   CHARACTER unit, and stdout is byte-identical to gfortran/ifort.
! Pins: F2018 R1201 (io-unit ::= file-unit-number | * |
!   internal-file-variable) with R1202/R1203 -- file-unit-number is a
!   scalar-int-expr and internal-file-variable is a char-variable, so the
!   io-unit of a READ/WRITE is an internal file if and only if it is a
!   CHARACTER variable; WRITE(u,fmt) and WRITE(UNIT=u,FMT=fmt) are the same
!   statement, and a bare UNIT= name must not lose that type information.
! Control arm: an INTEGER unit with the same UNIT= spelling must stay on
!   the external-file path (f2c::write) -- the reclassification is a TYPE
!   question, not a spelling one.
! ------------------------------------------------------------------------

program p
  implicit none
  integer :: n
  integer :: iu
  character(len=6) :: u

  ! Internal file: the unit is a CHARACTER variable, so this must write into
  ! u and read back out of it.
  write (unit=u, fmt='(I6)') 42
  print '(A)', '[' // u // ']'
  read (unit=u, fmt='(I6)') n
  print '(A,I0)', 'parsed=', n

  ! Control: an INTEGER unit is never an internal file.  Unit 6 is
  ! preconnected to output, so this must reach stdout through the ordinary
  ! external-file path.
  iu = 6
  write (unit=iu, fmt='(A,I0)') 'control=', n
end program p
