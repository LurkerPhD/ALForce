      subroutine print_file(unit_number)
      integer unit_number, count
      character*30 line

    ! 循环读取文件内容
      rewind(unit_number)
      print *
      count = 0
      do while(.true.)
        read(unit_number, '(A)', iostat=ios) line
        if (ios .ne. 0) then
            ! 检测是否为只写文件
            if (count .eq. 0) print *, 
     * 'cannot read content of writeonly file!'
            return
        else
            print *, trim(line)
        end if
        count = count + 1
      end do
      print *

      end subroutine print_file

      program open_action_example
      implicit none

      ! 声明文件单元号和文件名
      integer unit, io_stat
      character*20 filename

      io_stat = 0
      unit = 10

      filename = 'open_action.txt'

      ! 打开文件进行写操作
      open(unit=unit, file=filename, status='replace',
     * action='WRITE')
      print *, 'File opened for writing: ', filename
      write(unit, *) 'This is a test write.'
      call print_file(unit)
      ! 关闭文件
      close(unit=unit)

      ! 打开文件进行读操作
      open(unit=unit, file=filename, status='old', 
     *action='READ', position='asis')
      print *, 'File opened for reading: ', filename
      ! 检测是否为只读文件
      write(unit, *, iostat=io_stat, err=10) 'This is a test read.'
      goto 11
10    print *, 'cannot write content of readonly file!'
11    print *, "write iostat: ", io_stat
      call print_file(unit)
      ! 关闭文件
      close(unit=unit)
  
      ! 打开文件进行读写操作
      open(unit=unit, file=filename, status='old',
     * action='READWRITE', position='append')
      print *, 'File opened for read/write: ', filename
      write(unit, *) 'This is a test read/write.'
      rewind(unit) ! 将文件指针移到文件开头
      ! 读回写入的内容
      call print_file(unit)
      ! 关闭文件
      close(unit=unit)
      
      end program open_action_example
