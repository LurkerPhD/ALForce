! gap_bound_call_pass_nopass_arg_classification
!
! A type-bound reference NEVER WRITES the passed-object dummy: F2018 R742
! makes the passed object the callee's first dummy (or the one named by
! ``PASS(arg-name)``) unless the binding is NOPASS, and R447 gives the
! binding but not the procedure its own name.  So the ABI classification of
! a type-bound reference's actuals must be read from the CALLEE's declared
! dummy list, reached THROUGH the binding -- both the key (the reference is
! spelled with the binding name, which for ``generic g => p`` or
! ``procedure :: b => p`` is not the procedure's name) and the position
! (written actual ``i`` binds declared dummy ``i`` + the passed-object
! count).
!
! Every callee below fills a deferred-length CHARACTER ALLOCATABLE dummy
! (``character(len=:), allocatable, intent(out)``), whose ABI form is fixed
! by the CALLEE's declaration: the compiler descriptor, not data+len.  The
! passed-object's own value is read into the result too, so a call that
! passes the object from the wrong slot is caught as well.
module gap_bound_call_mod
  implicit none
  type :: holder
     integer :: tag = 0
   contains
     procedure         :: pass_last              ! PASS: (self, iunit, line)
     procedure         :: pass_mid               ! PASS: (self, k, line, mode)
     procedure, nopass :: ctrl_last              ! NOPASS: (iunit, line)
     procedure, nopass :: ctrl_mid               ! NOPASS: (iunit, k, line)
     procedure, nopass :: alias_ctrl => ctrl_last   ! binding name /= procedure
     procedure         :: alias_pass => pass_mid    ! both at once
  end type holder
contains
  subroutine pass_last(self, iunit, line)
    class(holder), intent(in) :: self
    integer, intent(in) :: iunit
    character(len=:), allocatable, intent(out) :: line
    character(len=40) :: buf
    write(buf,'(A,I0,A,I0)') 'pass_last:', self%tag, '-', iunit
    line = trim(buf)
  end subroutine pass_last

  subroutine pass_mid(self, k, line, mode)
    class(holder), intent(in) :: self
    integer, intent(in) :: k
    character(len=:), allocatable, intent(out) :: line
    integer, intent(in) :: mode
    character(len=60) :: buf
    write(buf,'(A,I0,A,I0,A,I0)') 'pass_mid:', self%tag, '-', k, '-', mode
    line = trim(buf)
  end subroutine pass_mid

  subroutine ctrl_last(iunit, line)
    integer, intent(in) :: iunit
    character(len=:), allocatable, intent(out) :: line
    character(len=40) :: buf
    write(buf,'(A,I0)') 'ctrl_last:', iunit
    line = trim(buf)
  end subroutine ctrl_last

  subroutine ctrl_mid(iunit, k, line)
    integer, intent(in) :: iunit
    integer, intent(in) :: k
    character(len=:), allocatable, intent(out) :: line
    character(len=40) :: buf
    write(buf,'(A,I0,A,I0)') 'ctrl_mid:', iunit, '-', k
    line = trim(buf)
  end subroutine ctrl_mid
end module gap_bound_call_mod

program gap_bound_call_pass_nopass_arg_classification
  use gap_bound_call_mod
  implicit none
  type(holder) :: obj
  character(len=:), allocatable :: line
  integer :: nfail

  nfail = 0
  obj%tag = 7

  call obj%pass_last(5, line)
  call check('pass_last ', line, 'pass_last:7-5', nfail)

  call obj%pass_mid(3, line, 11)
  call check('pass_mid  ', line, 'pass_mid:7-3-11', nfail)

  call obj%ctrl_last(5, line)
  call check('ctrl_last ', line, 'ctrl_last:5', nfail)

  call obj%ctrl_mid(5, 3, line)
  call check('ctrl_mid  ', line, 'ctrl_mid:5-3', nfail)

  call obj%alias_ctrl(6, line)
  call check('alias_ctrl', line, 'ctrl_last:6', nfail)

  call obj%alias_pass(4, line, 12)
  call check('alias_pass', line, 'pass_mid:7-4-12', nfail)

  if (nfail == 0) then
     write(*,'(A)') 'ALL PASS'
  else
     write(*,'(A,I0)') 'FAILURES=', nfail
  end if
contains
  subroutine check(what, got, want, nfail)
    character(len=*), intent(in) :: what, got, want
    integer, intent(inout) :: nfail
    if (trim(got) == trim(want)) then
       write(*,'(A,A,A)') what, ' ok   ', trim(got)
    else
       nfail = nfail + 1
       write(*,'(A,A,A,A,A)') what, ' BAD got=[', trim(got), '] want=[', trim(want) // ']'
    end if
  end subroutine check
end program gap_bound_call_pass_nopass_arg_classification
