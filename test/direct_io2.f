      program main

      integer unit, ios, byte, recl_int
      character*1 buffer
      character*2 hex
      character*20 file_name
      ! 存放write变量
      integer write_int_value(3), read_int_value(3)
      real write_real_value(3), read_real_value(3)
      integer recl_bytes

      file_name = 'direct_io2.dat'

      unit=10
      recl_int=12 ! 每个记录12字节

      write_int_value(1)=101
      write_int_value(2)=102
      write_int_value(3)=103

      write_real_value(1)=201
      write_real_value(2)=202
      write_real_value(3)=203

      ! 不声明的话默认是real
      write_default_value1=301
      write_default_value2=302
      write_default_value3=303
      
      ! access='direct'时好像必须要有recl=xxx，结构里也符合这个规律
      OPEN(UNIT=unit, status='replace', FILE=file_name, 
     *ACCESS='DIRECT', RECL=recl_int)
      WRITE(unit, REC=9) write_default_value3
      WRITE(unit, REC=1) write_int_value(1)
      WRITE(unit, REC=4) write_real_value(1)
      WRITE(unit, REC=3) write_int_value(3)
      WRITE(unit, REC=7) write_default_value1
      WRITE(unit, REC=8) write_default_value2
      WRITE(unit, REC=2) write_int_value(2)
      WRITE(unit, REC=6) write_real_value(3)
      WRITE(unit, REC=5) write_real_value(2)

      CLOSE(unit)

      ! 打开文件
      open(unit=unit, file=file_name, access='direct', 
     *form='unformatted', status='old', recl=recl_int, iostat=ios)
       if (ios /= 0) then
           print *, "Error opening file ", trim(file_name)
           stop
       end if
       
       read(unit,rec=1) read_int_value(1)
       read(unit,rec=2) read_int_value(2)
       read(unit,rec=3) read_int_value(3)
       read(unit,rec=4) read_real_value(1)
       read(unit,rec=5) read_real_value(2)
       read(unit,rec=6) read_real_value(3)
       read(unit,rec=7) read_default_value1
       read(unit,rec=8) read_default_value2
       read(unit,rec=9) read_default_value3
       
       print*,write_int_value(1), ' = ', read_int_value(1)
       print*,write_int_value(2), ' = ', read_int_value(2)
       print*,write_int_value(3), ' = ', read_int_value(3)
       print*,write_real_value(1), ' = ', read_real_value(1)
       print*,write_real_value(2), ' = ', read_real_value(2)
       print*,write_real_value(3), ' = ', read_real_value(3)
       print*,write_default_value1, ' = ', read_default_value1
       print*,write_default_value2, ' = ', read_default_value2
       print*,write_default_value3, ' = ', read_default_value3
      
      
       
       ! 关闭文件
       close(unit)

      end program main