! gap_host_char_param_in_contains — a CONTAINS subprogram referencing a host
! unit's CHARACTER*(*) dummy through host association gets it implicitly typed
! as REAL (f2c_real), so the substring CHAR_STRING(I:I) lowers to
! f2c_real.slice(...) — a non-existent member — and the build fails.
!
! Source: MYSTRAN UTIL/PARSE_CHAR_STRING.f90 (DEBUG_PARSE_CHR_STRNG uses
! host dummies CHAR_STRING / STRING_LEN).
!
! Fortran:   PASS (prints H E L L O)
! alforce:   FAIL (f2c_real.slice / untyped expression)
subroutine host_sub(s, n)
  character(len=*) :: s
  integer :: n
  call dump_it(1)
contains
  subroutine dump_it(which)
    integer :: which
    integer :: i
    do i = 1, n
      write(*,'(A)', advance='no') s(i:i)
      if (i < n) write(*,'(A)', advance='no') ' '
    end do
    write(*,*)
  end subroutine dump_it
end subroutine host_sub

program main
  call host_sub('HELLO', 5)
end program
