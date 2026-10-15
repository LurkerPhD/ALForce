! gap_bound_call_pass_named_dummy_position
!
! F2018 R447 gives a type-bound binding its own pass-arg-spec:
!
!     procedure, pass(obj_last) :: via_last => rec_last
!
! names WHICH dummy of rec_last is the passed-object dummy, and the omitted
! spec (a bare PASS) means the FIRST one.  A reference never WRITES that
! dummy, so the association rule places the written actuals against the
! REMAINING dummies in order -- which is why the position of the
! passed-object dummy, not merely its presence, is what the ABI needs: the
! object is injected at THAT slot, and every written actual binds by its
! position in the list the spec leaves behind.
!
! The three bindings below differ in nothing but that position: the passed
! object is the LAST dummy, the MIDDLE dummy, and (the control that has
! always worked) the FIRST one.  Each callee reports the object's own tag
! and the value of the INTEGER actual it received, so a call that injects
! the object at the wrong slot -- or classifies an actual against its
! predecessor's dummy -- cannot pass: it either reads the wrong row or
! reads the object out of the wrong slot entirely.  A fourth binding takes a
! deferred-length CHARACTER ALLOCATABLE dummy, which crosses as the
! compiler's descriptor rather than as data+len, with the object MIDDLE: a
! call that decides that actual's ABI class from the wrong dummy hands the
! callee a descriptor it does not have.
module gap_bound_call_pass_named_dummy_mod
  implicit none
  type :: holder
     integer :: tag = 0
   contains
     procedure, pass(obj_last)  :: via_last  => rec_last
     procedure, pass(obj_mid)   :: via_mid   => rec_mid
     procedure, pass(obj_first) :: via_first => rec_first
     procedure, pass(obj_mid)   :: via_desc  => rec_desc
  end type holder
contains
  subroutine rec_last(iunit, line, obj_last)
    integer, intent(in) :: iunit
    character(len=*), intent(inout) :: line
    class(holder), intent(in) :: obj_last
    character(len=40) :: buf
    write(buf,'(A,I0,A,I0)') 'last:', obj_last%tag, '-', iunit
    line = trim(buf)
  end subroutine rec_last

  subroutine rec_mid(iunit, obj_mid, line)
    integer, intent(in) :: iunit
    class(holder), intent(in) :: obj_mid
    character(len=*), intent(inout) :: line
    character(len=40) :: buf
    write(buf,'(A,I0,A,I0)') 'mid:', obj_mid%tag, '-', iunit
    line = trim(buf)
  end subroutine rec_mid

  subroutine rec_first(obj_first, iunit, line)
    class(holder), intent(in) :: obj_first
    integer, intent(in) :: iunit
    character(len=*), intent(inout) :: line
    character(len=40) :: buf
    write(buf,'(A,I0,A,I0)') 'first:', obj_first%tag, '-', iunit
    line = trim(buf)
  end subroutine rec_first

  subroutine rec_desc(iunit, obj_mid, out)
    integer, intent(in) :: iunit
    class(holder), intent(in) :: obj_mid
    character(len=:), allocatable, intent(out) :: out
    character(len=40) :: buf
    write(buf,'(A,I0,A,I0)') 'desc:', obj_mid%tag, '-', iunit
    out = trim(buf)
  end subroutine rec_desc
end module gap_bound_call_pass_named_dummy_mod

program gap_bound_call_pass_named_dummy_position
  use gap_bound_call_pass_named_dummy_mod
  implicit none
  type(holder) :: obj
  character(len=40) :: line
  character(len=:), allocatable :: out
  integer :: nfail

  nfail = 0
  obj%tag = 7

  call obj%via_last(5, line)
  call check('via_last  ', line, 'last:7-5', nfail)

  call obj%via_mid(9, line)
  call check('via_mid   ', line, 'mid:7-9', nfail)

  call obj%via_first(3, line)
  call check('via_first ', line, 'first:7-3', nfail)

  call obj%via_desc(4, out)
  call check('via_desc  ', out, 'desc:7-4', nfail)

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
end program gap_bound_call_pass_named_dummy_position
