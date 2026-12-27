! Minimal reproducer from build_openfast (WaveTank transitive root blocker
! modules/nwtc-library/src/SysGnuLinux.f90):
!   SysSubs::FileSize calls GNU/IFPORT intrinsic function FSTAT(Unit, StatArray)
!   SysSubs::Get_CWD  calls GNU/IFPORT intrinsic function GETCWD(DirName)
! Both fail transpilation with:
!   error[E_UNBOUND]: function 'FSTAT' has no known result type
!   error[E_UNBOUND]: function 'GETCWD' has no known result type
module m_fstat_getcwd_sys
#if defined __INTEL_COMPILER
  use ifport, only: fstat, getcwd
#endif
  implicit none
contains
  function file_size(unit_num) result(sz)
    integer, intent(in) :: unit_num
    integer(8) :: sz
#if defined __INTEL_COMPILER
    integer(4) :: stat_arr(12)
    integer(4) :: u_arg, st
    u_arg = int(unit_num, 4)
#else
    integer :: stat_arr(13)
    integer :: u_arg, st
    u_arg = unit_num
#endif
    stat_arr = -1
    st = fstat(u_arg, stat_arr)
    if (st /= 0) then
      sz = -1_8
    else
      sz = int(stat_arr(8), 8)
    end if
  end function file_size

  subroutine get_cwd(dir_name, status)
    character(*), intent(out) :: dir_name
    integer, intent(out) :: status
    status = getcwd(dir_name)
  end subroutine get_cwd
end module m_fstat_getcwd_sys

program gap_fstat_getcwd_intrinsics
  use m_fstat_getcwd_sys
  implicit none
  integer :: u, st_cwd
  integer(8) :: sz1, sz2
  character(len=512) :: cwd_buf
  character(len=32), parameter :: fname = 'tmp_gap_fstat_cwd.dat'
  logical :: ex

  open(newunit=u, file=fname, status='replace', access='stream', form='unformatted')
  write(u) '0123456789ABCDEF'
  flush(u)
  sz1 = file_size(u)

  write(u) '0123456789AB'
  flush(u)
  sz2 = file_size(u)

  cwd_buf = repeat('X', len(cwd_buf))
  call get_cwd(cwd_buf, st_cwd)

  inquire(file=trim(cwd_buf)//'/'//trim(fname), exist=ex)
  close(u, status='delete')

  print '(a,i0)', 'sz1=', sz1
  print '(a,i0)', 'sz2=', sz2
  print '(a,i0)', 'st_cwd=', st_cwd
  print '(a,l1)', 'cwd_abs=', (len_trim(cwd_buf) > 0 .and. cwd_buf(1:1) == '/')
  print '(a,l1)', 'cwd_blank_padded=', (len_trim(cwd_buf) < len(cwd_buf))
  print '(a,l1)', 'cwd_no_nul=', (index(cwd_buf, achar(0)) == 0)
  print '(a,l1)', 'cwd_file_exists=', ex
end program gap_fstat_getcwd_intrinsics
