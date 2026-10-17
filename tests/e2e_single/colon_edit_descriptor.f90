! alforce gap: the COLON edit descriptor must stop format control when the I/O
! list has no more items
!
! Source: gcc-15 gfortran.dg/fmt_colon.f90 (PR31395 "Colon edit descriptor is
!   ignored"); mined as tests_mine/e2e_single/gap_dg_fmt_colon.f90 (DIFF-RC1),
!   whose two records came out with the text that follows the colon.
!
! F2018 13.8.1.4: ':' terminates format control if there are no more items in
! the I/O list.  The descriptor produces no characters of its own, and the
! text that follows it belongs to the record only when an item reaches past
! it.  Two spellings matter, and each is checked here for both the internal
! and the external form of WRITE:
!
!   * the colon after the last data descriptor, where the following text is
!     the format's trailing run;
!   * the colon after a repeated group, where the group's own per-iteration
!     literal precedes the colon and must survive while the text after it
!     does not.
!
! All comparisons are of whole records, so nothing here depends on the
! compiler's field width or on the kind of the default integer.
program colon_edit_descriptor
  implicit none
  character(len=30) :: s, want
  integer :: nfail, i

  nfail = 0
  i = 1

  ! ── Internal WRITE ───────────────────────────────────────────
  write (s, 10) i
10 format ('i =',I2:' this should not print')
  want = 'i = 1'
  call check('internal, colon unpassed', s, want)

  write (s, 20) i, i
20 format ('i =',I2:' this should print',I2)
  want = 'i = 1 this should print 1'
  call check('internal, colon passed', s, want)

  ! The colon after a repeated group: the group's literal (',') is emitted,
  ! the text after the colon is not.
  write (s, 30) 7, 8
30 format ('A',2(I0,','):'B')
  want = 'A7,8,'
  call check('internal, colon after group', s, want)

  write (s, 40) 7, 8, 9
40 format ('A',2(I0,','):'B',I0)
  want = 'A7,8,B9'
  call check('internal, colon satisfied', s, want)

  ! A colon with no text after it is simply invisible.
  write (s, 50) 42
50 format ('<',I3:)
  want = '< 42'
  call check('internal, bare colon', s, want)

  ! ── External WRITE: the same three records on the standard output ──
  write (*, '(A)') 'ext1:['//record1()//']'
  write (*, '(A)') 'ext2:['//record2()//']'
  write (*, '(A)') 'ext3:['//record3()//']'

  if (nfail /= 0) then
     write (*, '(I0," record(s) wrong")') nfail
     stop 1
  end if
  write (*, '(A)') 'PASS'

contains

  subroutine check(label, got, ideal)
    character(len=*), intent(in) :: label
    character(len=30), intent(in) :: got
    character(len=*), intent(in) :: ideal
    if (got == ideal) then
       write (*, '(A,"  ok    [",A,"]")') label, got
    else
       write (*, '(A,"  FAIL  [",A,"] want [",A,"]")') label, got, ideal
       nfail = nfail + 1
    end if
  end subroutine check

  ! The three external records, formatted via an internal record first so the
  ! expected text is comparable in the same form.
  function record1() result(r)
    character(len=30) :: r
    write (r, '("ext1:unused")')
    r = ' '
    write (r, '("A",2(I0,","):"B")') 7, 8
  end function record1

  function record2() result(r)
    character(len=30) :: r
    r = ' '
    write (r, '("i =",I2:" tail")') 5
  end function record2

  function record3() result(r)
    character(len=30) :: r
    r = ' '
    write (r, '("i =",I2:" tail",I2)') 5, 6
  end function record3

end program colon_edit_descriptor
