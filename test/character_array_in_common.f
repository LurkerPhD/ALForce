      subroutine bar
        implicit none
        common /foo/ char_array
        character*5 char_array(6)

        data char_array /'11111',
     *  '22222',
     *  '33333',
     *  '44444',
     *  '55555',
     *  '66666'/
      
      print*, char_array(3)
      end

      program main
        implicit none
        common /foo/ char_array
        character*5 char_array(6)

        call bar

        print*,char_array(4)

        end