      subroutine dbgoutl1(arg1,arg2,arg3)
        integer arg1,arg3
        character*(*) arg2
        print *, arg1
        print *, arg2
        print *, arg3
        end
      program tmp
        character*8 bodnum
        integer lbod,numout
        lbod = 2
        bodnum = "abcd"
        call dbgoutl1(numout,'maknet'//'_b'//bodnum(:lbod)//'.debug',0 )
      end program tmp