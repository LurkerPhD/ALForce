! ------------------------------------------------------------------------
! Source: openfast modules/beamdyn/src/Driver_Beam_Subs.f90 + NWTC_IO.f90
!   write(OutUnit, '(/,A)') ...
!   call WrFileNR(OutUnit, tmpStr)        ! WRITE(Unit,'(A)',ADVANCE='NO')
!   call WrR8AryFileNR(OutUnit, ...)      ! WRITE(Unit,Fmt2,ADVANCE='NO')
!   write(OutUnit, '()')                  ! lowered to f2c::write(u, "()", f2c::literal)
!   close(OutUnit)
!
! Failure: bd_5MW_dynamic fails because bd_driver.out has an extra blank
!   line at EOF (15011 lines instead of 15010), breaking readFASTOut().
!
! Root cause: The literal-direct fast path in
!   src/alforce/runtime/write.h (`write(int, const char*, literal_write_tag)`)
!   emits '\n' and updates fmt_append_pos/seq_trunc_end, but fails to clear
!   `_ip->record_open` (left true by the preceding ADVANCE='NO' write).
!   When CLOSE(unit) subsequently runs, UnitManager::close sees
!   `record_open == true` and emits a spurious trailing '\n'.
! ------------------------------------------------------------------------
program gap_literal_write_after_noadvance
  implicit none
  character(len=40) :: line
  integer :: n, ios

  ! Case 1: empty literal format '()' terminates an ADVANCE='NO' record
  open(unit=10, file='gap_lit_adv_1.tmp', status='replace', &
       form='formatted', action='write')
  write(10, '(A)') 'header'
  write(10, '(A)', advance='no') 'row1'
  write(10, '()')
  close(10)

  open(unit=10, file='gap_lit_adv_1.tmp', status='old', &
       form='formatted', action='read')
  n = 0
  do
    read(10, '(A)', iostat=ios) line
    if (ios /= 0) exit
    n = n + 1
    write(*, '(A,I0,A,A,A)') 'C1 ', n, ': [', trim(line), ']'
  end do
  close(10, status='delete')
  write(*, '(A,I0)') 'C1_COUNT=', n

  ! Case 2: non-empty literal format terminates an ADVANCE='NO' record
  open(unit=10, file='gap_lit_adv_2.tmp', status='replace', &
       form='formatted', action='write')
  write(10, '(A)') 'header2'
  write(10, '(A)', advance='no') 'row2'
  write(10, '("-end")')
  close(10)

  open(unit=10, file='gap_lit_adv_2.tmp', status='old', &
       form='formatted', action='read')
  n = 0
  do
    read(10, '(A)', iostat=ios) line
    if (ios /= 0) exit
    n = n + 1
    write(*, '(A,I0,A,A,A)') 'C2 ', n, ': [', trim(line), ']'
  end do
  close(10, status='delete')
  write(*, '(A,I0)') 'C2_COUNT=', n
end program gap_literal_write_after_noadvance
