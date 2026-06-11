      program main

      integer unit, ios, recl_int
      character*20 file_name
      ! 存放write变量
      integer write_int_value, read_int_value

      file_name = 'direct_io1.dat'

      unit=10
      recl_int=8 ! recl=8 bytes per record, fits any integer kind

      write_int_value=101
      
      ! access='direct'时好像必须要有recl=xxx，结构里也符合这个规律
      OPEN(UNIT=unit, FILE=file_name, status='replace',
     *ACCESS='DIRECT', RECL=recl_int)
      WRITE(unit, REC=9) write_int_value

      CLOSE(unit)

      ! 打开文件
      open(unit=unit, file=file_name, access='direct', 
     *recl=recl_int, iostat=ios)
       if (ios /= 0) then
           print *, "Error opening file ", trim(file_name)
           stop
       end if
       
       read(unit,rec=9) read_int_value
       
       print*,write_int_value, ' = ', read_int_value
       
       ! 关闭文件
       close(unit)

      end program main