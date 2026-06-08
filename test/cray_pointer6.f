      subroutine foo
    !   INTEGER dbcwork
      Double Precision DBCXXX_dz
      Real    DBCXXX_rz
      common / DBCXXX / dbcwork
      
      Integer DBCXXX_iz
      Pointer ( dbcwork, DBCXXX_iz(*) )
      Pointer ( dbcwork, DBCXXX_dz(*) )
      Pointer ( dbcwork, DBCXXX_rz(*) )

      do i = 1, 5
        print*, DBCXXX_iz(i), loc(DBCXXX_dz(i)) - loc(DBCXXX_iz(i))
     +  , loc(DBCXXX_rz(i)) - loc(DBCXXX_iz(i))
      enddo
      print*, 'hello world'

      end

      subroutine bar
        common / DBCXXX / dbcwork
        integer dbcwork
        Integer a
        Pointer ( dbcwork, a(*) )
        dbcwork = malloc(80)
        a(1) = 1
        a(2) = 2
        a(3) = 3
        a(4) = 4
        a(5) = 5
      end


      subroutine baz
        common / DBCXXX / dbcwork
        integer dbcwork
        Integer a
        Pointer ( dbcwork, a(*) )
        call free(dbcwork)
      end

      program main

        call bar
        call foo
        call baz


      end 
