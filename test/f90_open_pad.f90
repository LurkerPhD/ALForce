program test_pad
  implicit none
  character(5) :: line
  integer ierr

  ! 使用 PAD='YES' 打开文件，短行会被空格填充
  open(unit=10, file='../input_file_sample/input.txt', status='old', action='read', pad='yes')
  print *, 'Reading with PAD=YES:'
  do
      read(10, '(A)', iostat=ierr) line
      if (ierr /= 0) exit
      print *, line, '|'  ! 打印读取的行，trim 去掉多余空格
  end do
  close(10)
  line = ''

end program test_pad
