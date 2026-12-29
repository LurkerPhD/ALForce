! gap_fstat_getcwd_return_kind.F90
! Issue #29 (P2-5a): Return-type kind alignment for FSTAT and GETCWD under
! -i4 and -i8 across GNU bare intrinsics and Intel IFPORT.
!
! Measured reference behavior:
!   - gfortran (-i4): bare FSTAT -> INTEGER(4), bare GETCWD -> INTEGER(4)
!   - gfortran (-i8): bare FSTAT -> INTEGER(8), bare GETCWD -> INTEGER(4)
!   - ifort (-i4/-i8): IFPORT FSTAT -> INTEGER(4), IFPORT GETCWD -> INTEGER(4)
!
! Verifies:
!   1. KIND(fstat(...)) and KIND(getcwd(...)) match the compiler's return kind.
!   2. Passing fstat(...)/getcwd(...) directly to external procedures with
!      exact dummy kinds succeeds without width mismatch.
!   3. Unformatted WRITE + READ back of fstat(...)/getcwd(...) writes the exact
!      byte width of each function's Fortran return type (catching C++ f2c_i4
!      vs f2c_i8 mismatches under -i8).
subroutine check_i4_val(tag, val)
  implicit none
  character(*), intent(in) :: tag
  integer(4), intent(in) :: val
  print '(a,i0)', tag, val
end subroutine check_i4_val

subroutine check_def_val(tag, val)
  implicit none
  character(*), intent(in) :: tag
  integer, intent(in) :: val
  print '(a,i0)', tag, val
end subroutine check_def_val

program gap_fstat_getcwd_return_kind
#if defined __INTEL_COMPILER || defined F2C_COMPILER_IFORT
  use ifport, only: fstat, getcwd
#endif
  implicit none
  integer :: u_data, u_unf
#if defined __INTEL_COMPILER || defined F2C_COMPILER_IFORT
  integer(4) :: u_stat, stat_arr(12), r_fstat
#else
  integer :: u_stat, stat_arr(13), r_fstat
#endif
  integer(4) :: r_getcwd
  character(len=256) :: cwd_buf

  open(newunit=u_data, status='scratch', access='stream', form='unformatted')
  write(u_data) '12345678'
  flush(u_data)
#if defined __INTEL_COMPILER || defined F2C_COMPILER_IFORT
  u_stat = int(u_data, 4)
#else
  u_stat = u_data
#endif

  print '(a,i0)', 'kind_fstat=', kind(fstat(u_stat, stat_arr))
  print '(a,i0)', 'kind_getcwd=', kind(getcwd(cwd_buf))

#if defined __INTEL_COMPILER || defined F2C_COMPILER_IFORT
  call check_i4_val('call_fstat=', fstat(u_stat, stat_arr))
#else
  call check_def_val('call_fstat=', fstat(u_stat, stat_arr))
#endif
  call check_i4_val('call_getcwd=', getcwd(cwd_buf))

  open(newunit=u_unf, status='scratch', form='unformatted')
  write(u_unf) fstat(u_stat, stat_arr), getcwd(cwd_buf)
  rewind(u_unf)
  r_fstat = -99
  r_getcwd = -99_4
  read(u_unf) r_fstat, r_getcwd
  print '(a,i0,a,i0)', 'unf=', r_fstat, ',', r_getcwd

  close(u_unf)
  close(u_data)
end program gap_fstat_getcwd_return_kind
