      SUBROUTINE foo

      INTEGER            EOL
      COMMON   /myblock/  EOL

      DO 100 I = 1,5
      CALL bar (*100,I)
      IF (EOL) 100,10,100
  100 CONTINUE

  10  continue
      print*, "exit"
  
      END

      subroutine bar(*,I)
      if(I.eq.3) return 1
      return 
      end

      program main

      INTEGER            EOL
      COMMON   /myblock/  EOL
      EOL = -1
      call foo
      EOL = 0
      call foo
      EOL = 1
      call foo
      end
