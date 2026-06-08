      program main

      recl_int=2
      write_value1=301
      write_value2=302
      write_value3=303
      
      OPEN(UNIT=10, status='replace', FILE='open_replace.txt')
      WRITE(10,*) write_value1
      WRITE(10,*) write_value2
      WRITE(10,*) write_value3

      CLOSE(10)
      
      OPEN(UNIT=10, status='replace', FILE='open_replace.txt')
      WRITE(10,*) write_value1+3
      WRITE(10,*) write_value2+3
      WRITE(10,*) write_value3+3

      CLOSE(10)
      
      OPEN(UNIT=10, status='old', FILE='open_replace.txt')
      READ(10,*) result1
      WRITE(*,*) write_value1+3, ' = ', result1
      READ(10,*) result2
      WRITE(*,*) write_value2+3, ' = ', result2
      READ(10,*) result3
      WRITE(*,*) write_value3+3, ' = ', result3

      CLOSE(10)

      end program main