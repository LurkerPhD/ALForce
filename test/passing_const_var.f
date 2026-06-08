      subroutine const_char(a)
        character*10 a
        print*,a
      end

      program main
        character*10 csubnm
        parameter ( csubnm = 'BLKRD' )
        call const_char(csubnm)
        end