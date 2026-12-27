! Minimal reproducer from build_openfast (WaveTank transitive root blocker
! modules/version/src/VersionInfo.f90):
!   VersionInfo::DispCompileRuntimeInfo (lines 104, 123) imports and calls
!   Fortran 2008 intrinsic module function ISO_FORTRAN_ENV::COMPILER_VERSION():
!     USE iso_fortran_env, ONLY: compiler_version
!     compiler_version_str = compiler_version()
! Fails transpilation with:
!   error[E_UNSUP]: [R3] entity 'compiler_version' not found in intrinsic module 'iso_fortran_env'
!   error[E_UNBOUND]: function 'compiler_version' has no known result type
module m_compiler_ver_info
  implicit none
contains
  subroutine format_banner(msg, ok_prefix, ok_nonempty)
    character(*), intent(in) :: msg
    logical, intent(out) :: ok_prefix, ok_nonempty
    ok_prefix = (len(msg) >= 13 .and. msg(1:13) == ' - Compiler: ')
    ok_nonempty = (len_trim(msg) > 13)
  end subroutine format_banner

  subroutine get_compiler_version_str(out_str, direct_len)
    use iso_fortran_env, only: compiler_version
    character(*), intent(out) :: out_str
    integer, intent(out) :: direct_len
    out_str = compiler_version()
    direct_len = len_trim(compiler_version())
  end subroutine get_compiler_version_str
end module m_compiler_ver_info

program gap_iso_fortran_env_compiler_version
  use, intrinsic :: iso_fortran_env, only: compiler_version
  use m_compiler_ver_info
  implicit none
  character(len=256) :: ver1, ver2
  integer :: dlen
  logical :: ok_prefix, ok_nonempty

  ver1 = repeat('X', len(ver1))
  ver2 = repeat('Y', len(ver2))

  call get_compiler_version_str(ver1, dlen)
  ver2 = compiler_version()
  call format_banner(' - Compiler: '//trim(ver1), ok_prefix, ok_nonempty)

  print '(a,l1)', 'direct_nonempty=', (dlen > 0)
  print '(a,l1)', 'buf_nonempty=', (len_trim(ver1) > 0)
  print '(a,l1)', 'buf_blank_padded=', (len_trim(ver1) < len(ver1))
  print '(a,l1)', 'buf_no_nul=', (index(ver1, achar(0)) == 0)
  print '(a,l1)', 'same_value=', (trim(ver1) == trim(ver2))
  print '(a,l1)', 'banner_prefix=', ok_prefix
  print '(a,l1)', 'banner_nonempty=', ok_nonempty
end program gap_iso_fortran_env_compiler_version
