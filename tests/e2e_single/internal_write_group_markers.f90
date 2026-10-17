! alforce gap: a repeated format GROUP in an internal WRITE must not put its
! own markers in the record
!
! Source: gcc-15 gfortran.dg/pr114618.f90, whose format
!   '(19("."),t1,g0,1x,t21,g0)' opens with a top-level repeated group; mined
!   as tests_mine/e2e_single/gap_dg_pr114618.f90 (DIFF).
!
! The format parser bakes its group bookkeeping into the same character
! stream as the literal text: \x02/\x03/\x06/\x07 open a group, \x04 marks an
! iteration boundary and \x05 is the colon.  They tell the external-WRITE
! path where a group restarts on a wrapped record and produce no characters
! of their own — no_data_literal_bytes strips exactly this set — but the
! internal-WRITE text emitter wrote them into the record, so
! `write(b,'(19("."),"X")')` produced 0x02 and 0x04 bytes between the dots
! instead of nineteen dots.  The emitted record must hold the literal text
! only.
program internal_write_group_markers
  implicit none
  character(len=24) :: b, want
  integer :: nfail

  nfail = 0

  ! A top-level group with repeat > 1 over data-edit descriptors.
  write (b, '(3(2(I2,",")))') 1, 2, 3, 4, 5, 6
  want = ' 1, 2, 3, 4, 5, 6,'
  call check('3(2(I2,","))', b, want)

  ! A top-level group of literal text, with no data items at all.
  write (b, '(19("."),"X")')
  want = '...................X'
  call check('19(".") literal group', b, want)

  ! A nested group, and a group whose body mixes text and an item.
  write (b, '(2(2(I1,"-")),">")') 1, 2, 3, 4
  want = '1-2-3-4->'
  call check('2(2(I1,"-"))', b, want)
  write (b, '(4("ab",I1))') 1, 2, 3, 4
  want = 'ab1ab2ab3ab4'
  call check('4("ab",I1)', b, want)

  if (nfail /= 0) then
     write (*, '(I0," record(s) wrong")') nfail
     stop 1
  end if
  write (*, '(A)') 'PASS'

contains

  subroutine check(label, got, ideal)
    character(len=*), intent(in) :: label
    character(len=24), intent(in) :: got
    character(len=24), intent(in) :: ideal
    if (got == ideal) then
       write (*, '(A,"  ok    [",A,"]")') label, got
    else
       write (*, '(A,"  FAIL  [",A,"] want [",A,"]")') label, got, ideal
       nfail = nfail + 1
    end if
  end subroutine check

end program internal_write_group_markers
