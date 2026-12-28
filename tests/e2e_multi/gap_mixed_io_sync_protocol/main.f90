program main
  implicit none
  integer :: u, i
  character(len=2) :: tag
  character(len=16) :: row_lbl

  ! Case 1: Adopted ACTION='WRITE' unit with interleaved ADVANCE='NO' + C++ writes.
  call open_out_file(u, 'gap_mixed_io_sync_protocol_1.out')
  write(u, '(/,A)') 'Header'
  write(u, '()')
  write(u, '()')

  call wr_file_nr(u, 'Time')
  call wr_file_nr(u, ' Col1')
  call wr_file_nr(u, ' Col2')
  write(u, '()')

  do i = 1, 3
    write(row_lbl, '(I0)') i
    call wr_file_nr(u, 'Row' // trim(row_lbl))
    call wr_file_nr(u, ' 1.0')
    call wr_file_nr(u, ' 2.0')
    write(u, '()')
  end do

  tag = 'OK'
  call wr_file_nr(u, 'End:')
  write(u, '(A)') tag
  call close_and_dump_file(u, 'gap_mixed_io_sync_protocol_1.out', 'A')

  ! Case 2: Sequential REWIND + overwrite on adopted unit (F2018 truncation parity).
  call open_out_file(u, 'gap_mixed_io_sync_protocol_2.out')
  call wr_file_nr(u, 'line1_part')
  write(u, '(A)') '_end'
  write(u, '(A)') 'line2'
  write(u, '(A)') 'line3'
  rewind(u)
  write(u, '(A)') 'xxx'
  call close_and_dump_file(u, 'gap_mixed_io_sync_protocol_2.out', 'B')

  ! Case 3: Native Fortran NEWUNIT= (negative unit number) + ADVANCE='NO' + C++ write.
  call open_newunit_file(u, 'gap_mixed_io_sync_protocol_3.out')
  call wr_file_nr(u, 'NU_A')
  call wr_file_nr(u, ' NU_B')
  write(u, '()')
  call wr_file_nr(u, 'Tail:')
  write(u, '(A)') 'DONE'
  call close_and_dump_file(u, 'gap_mixed_io_sync_protocol_3.out', 'C')
end program main
