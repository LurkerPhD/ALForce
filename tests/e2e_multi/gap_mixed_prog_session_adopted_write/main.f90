! gap_mixed_prog_session_adopted_write — source: openfast/modules/beamdyn/src/Driver_Beam_Subs.f90
! (Dvr_InitializeOutputFile + Dvr_WriteOutputLine).
! Mixed build where PROGRAM unit is converted without F2C_MIXED_BUILD while
! native Fortran opens the sequential output file and interleaves ADVANCE='NO'
! writes with C++ formatted writes (both literal-only WRITE(u,'()') and
! data-carrying WRITE(u,'(A)')).
program main
  implicit none
  integer :: u, i
  character(len=2) :: tag
  character(len=16) :: row_lbl

  call open_out_file(u)

  ! First C++ WRITE adopts the Fortran-opened unit and establishes fmt_append_pos.
  write(u, '(/,A)') 'Header'

  ! Literal-only WRITEs before Fortran writes (mirrors Dvr_InitializeOutputFile).
  write(u, '()')
  write(u, '()')

  ! Native Fortran ADVANCE='NO' writes terminated by C++ literal WRITE(u, '()').
  call wr_file_nr(u, 'Time')
  call wr_file_nr(u, ' Col1')
  call wr_file_nr(u, ' Col2')
  write(u, '()')

  ! Repeated data rows (mirrors Dvr_WriteOutputLine calling WrFileNR + WRITE(u,'()')).
  do i = 1, 3
    write(row_lbl, '(I0)') i
    call wr_file_nr(u, 'Row' // trim(row_lbl))
    call wr_file_nr(u, ' 1.0')
    call wr_file_nr(u, ' 2.0')
    write(u, '()')
  end do

  ! Native Fortran ADVANCE='NO' followed by C++ data-carrying WRITE (write_builder).
  tag = 'OK'
  call wr_file_nr(u, 'End:')
  write(u, '(A)') tag

  call close_and_dump_out_file(u)
end program main
