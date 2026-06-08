      subroutine print_file(unit_number)
      integer unit_number
      character*30 line

    ! 循环读取文件内容
      rewind(unit_number)
      print *
      do while(.true.)
        read(unit_number, '(A)', iostat=ios) line
        if (ios .ne. 0) then
            return
        else
            print *, trim(line)
        end if
      end do
      print *

      end subroutine print_file

      program write_iostat_example
      implicit none

      ! 声明文件单元号和文件名
      integer unit, io_stat
      character*20 filename

      io_stat = 0
      unit = 10

      filename = 'write_iostat.txt'

      ! 打开文件进行写操作
      open(unit=unit, file=filename, status='replace',
     * action='WRITE')
      print *, 'File opened for writing: ', filename
      write(unit, *, iostat=io_stat) 'This is a test write.'
      print *, "write iostat: ", io_stat
      ! 关闭文件
      close(unit=unit)

      ! 打开文件进行读操作
      open(unit=unit, file=filename, status='old', 
     *action='READ', position='asis')
      print *, 'File opened for reading: ', filename
      ! 检测是否为只读文件
      write(unit, *, iostat=io_stat) 'This is a test read.'
      print *, "write2 iostat: ", io_stat
      if (0 .ne. io_stat) print *, 
     * 'cannot write content of readonly file!'
      call print_file(unit)
      ! 关闭文件
      close(unit=unit)
      
      end program
