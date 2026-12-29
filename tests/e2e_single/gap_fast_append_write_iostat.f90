! ------------------------------------------------------------------------
! E1 (W3 first gap): Consecutive successful fast-path formatted WRITEs
! with IOSTAT= leave the caller's pre-existing IOSTAT value untouched on
! the 2nd+ write.
!
! Root cause: write_builder::~write_builder() in src/alforce/runtime/write.h
! takes the pure-append fast path once UnitInfo::fmt_append_pos >= 0 and
! skips iostat_ptr.assign(0), returning 0, 99, 99 instead of 0, 0, 0.
! ------------------------------------------------------------------------
program gap_fast_append_write_iostat
  implicit none
  integer :: i, ios
  character(len=16) :: line

  open(41, status='scratch', form='formatted', access='sequential')
  do i = 1, 3
    ios = 99
    write(41, '(A)', iostat=ios) 'ABC'
    write(*, '(A,I0,A,I0)') 'W', i, '=', ios
  end do

  ! Verify actual written records are intact after rewind
  rewind(41)
  do i = 1, 3
    line = ''
    ios = 99
    read(41, '(A)', iostat=ios) line
    write(*, '(A,I0,A,I0,1X,A)') 'R', i, '=', ios, trim(line)
  end do
  close(41)
end program gap_fast_append_write_iostat
