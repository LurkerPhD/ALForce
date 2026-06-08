      subroutine print_file(unit_number)
      integer unit_number
      character*40 line

    ! 循环读取文件内容
      rewind(unit_number)
      print *
      do while(.true.)
        read(unit_number, '(A)', iostat=ios) line
        if (ios .ne. 0) exit
        print *, trim(line)
      end do
      print *

      end subroutine print_file
      
      program open_action_example
      implicit none
      
      ! 声明文件单元号和文件名
      integer unit
      character*20 filename

      unit = 10

      filename = 'open_append.txt'
      write(*, *) 'should only output line4, line2 and line3:'
  
      ! 第一次写入，新建文件
      open(unit=unit, file=filename, status='replace')
      write(unit, *) 'line1. <-- this should be replaced!'
      call print_file(unit)
      ! 关闭文件
      close(unit=unit)

      ! 第二次写入，不用append，应该会覆盖掉line1
      open(unit=unit, file=filename, status='old',
     * access='sequential', position='asis')
      write(unit, *) 'line2. <-- position="ASIS"(default)'
      call print_file(unit)
      ! 关闭文件
      close(unit=unit)

      ! 第三次写入，用append，应该不会覆盖掉line2
      open(unit=unit, file=filename, status='old', position='append')
      write(unit, *) 'line3. <-- position="append"'
      call print_file(unit)
      ! 关闭文件
      close(unit=unit)

      ! 第四次写入，用rewind，覆盖原来的所有内容
      open(unit=unit, file=filename, status='old', position='rewind')
      write(unit, *) 'line4. <-- position="rewind"'
      call print_file(unit)
      ! 关闭文件
      close(unit=unit)
      
      end program open_action_example
